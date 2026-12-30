"""Each mutation and its audit entry are one local transaction."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import threading
import time
from . import model, snapshot, backup, directing, handoff, selection


_NAME = 'studio.sqlite3'
_SCHEMA = 'CREATE TABLE workspace (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL)'
_FOREIGN = '此文件不是兼容的工作台数据库，已停止，未初始化或改写。'
_CHANGED = '工作台数据路径或文件发生变化，请核对后重新打开。'
_OPENING = threading.Condition()
_ACTIVE = {}


def _directory(path):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        if not part.is_symlink():
            continue
        if (sys.platform == 'darwin' and str(part) in {'/tmp', '/var', '/etc'}
                and part.resolve() == Path('/private') / part.name):
            continue
        raise ValueError('数据路径不能包含符号链接。')
    return path.resolve()


def _identity(path, *, missing=False):
    """Check fixed names only. A rollback journal may briefly exist on a normal commit."""
    folder = path.parent
    model.require(path.name == _NAME and _directory(folder) == folder, _CHANGED)
    parent = folder.stat()
    if os.name == 'posix':
        model.require(parent.st_uid == os.getuid() and not parent.st_mode & 0o022,
                      '工作台目录须归本人所有，且其他用户不可写入。')
    start = time.monotonic()
    while True:
        journal = False
        for suffix in ('-wal', '-shm', '-journal'):
            try:
                side = (folder / (_NAME + suffix)).lstat()
            except FileNotFoundError:
                continue
            model.require(suffix == '-journal' and stat.S_ISREG(side.st_mode)
                          and side.st_nlink == 1 and time.monotonic() - start < 0.5,
                          '工作台存在数据库日志，请等保存完成再重试。不要删除日志。')
            journal = True
        if journal:
            time.sleep(0.01)
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            model.require(missing, _CHANGED)
            return None
        # A concurrent initializer removes the temporary name immediately
        # after linking. Never open either name while both still exist.
        if info.st_nlink != 2 or time.monotonic() - start >= 0.05:
            break
        time.sleep(0.01)
    model.require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                  '工作台数据库必须是普通文件，不支持符号链接或硬链接。')
    if os.name == 'posix':
        model.require(info.st_uid == os.getuid() and not info.st_mode & 0o077,
                      '工作台数据库须归本人所有且仅本人可访问。')
    return ((parent.st_dev, parent.st_ino, info.st_dev, info.st_ino),
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _header(path, identity):
    # Even mode=ro creates -wal and -shm on closed WAL databases. Studio has
    # always used the rollback journal. Do not ask SQLite to open a WAL file.
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        model.require((info.st_dev, info.st_ino) == identity[2:] and info.st_nlink == 1, _CHANGED)
        if sys.platform == 'darwin':
            import fcntl
            actual = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b'\0', 1)[0]
            model.require(os.path.basename(actual) == os.fsencode(_NAME),
                          '数据库文件的大小写与预期不一致，请先核对。')
        header = os.read(fd, 20)
        model.require(header.startswith(b'SQLite format 3\0') and header[18:20] == b'\x01\x01', _FOREIGN)
    finally:
        os.close(fd)


@contextmanager
def _access(path, expected=None):
    # On POSIX, closing a separate descriptor can drop the process's SQLite
    # locks. Probe only before the first connection, sharing ordinary sessions.
    with _OPENING:
        stamp = _identity(path)
        identity = stamp[0]
        key = identity[2:]
        if expected is None:
            model.require(_OPENING.wait_for(lambda: key not in _ACTIVE, timeout=4), _CHANGED)
            stamp = _identity(path)
            model.require(stamp[0] == identity, _CHANGED)
            _header(path, identity)
            yield stamp
            return
        model.require(identity == expected, _CHANGED)
        if key not in _ACTIVE:
            _header(path, identity)
        _ACTIVE[key] = _ACTIVE.get(key, 0) + 1
    try:
        yield stamp
    finally:
        with _OPENING:
            _ACTIVE[key] -= 1
            if not _ACTIVE[key]:
                del _ACTIVE[key]
                _OPENING.notify_all()


def _schema(db):
    # Both the original initializer and backup.restore create precisely this table.
    model.require(db.execute('SELECT type,name,sql FROM sqlite_master LIMIT 2').fetchall()
                  == [('table', 'workspace', _SCHEMA)], _FOREIGN)


def inspect_workspace(path):
    """Read an existing Studio file without allowing SQLite to create sidecars."""
    path = _directory(path.parent) / path.name
    with _access(path) as before:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True, timeout=0)) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            _schema(db)
            rows = db.execute('SELECT id,body FROM workspace LIMIT 2').fetchall()
            model.require(len(rows) == 1 and rows[0][0] == 1 and isinstance(rows[0][1], str), _FOREIGN)
        model.require(before == _identity(path), _CHANGED)
    return before[0], rows[0][1]


class Workspace:
    def __init__(self, directory, live=True, *, create=True):
        directory=_directory(directory)
        self.path=directory/_NAME
        self.live=live
        if create:
            directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        else:
            model.require(self.path.exists(), '找不到工作台数据，请核对本机目录。')
        if create and _identity(self.path, missing=True) is None:
            # Never open an unrecognized file for initialization. Publish a
            # complete database with no replacement, even on concurrent starts.
            with tempfile.TemporaryDirectory(dir=directory, prefix='.studio-init-') as tmp:
                stage = backup.restore(backup.encode(model.initial()), Path(tmp))
                if _identity(self.path, missing=True) is None:
                    try:
                        os.link(stage, self.path)
                    except FileExistsError:
                        pass
                    else:
                        stage.unlink()
        self._identity, body = inspect_workspace(self.path)
        backup._validate(json.loads(body, object_pairs_hook=backup._unique_object))

    @contextmanager
    def connect(self,write=True):
        uri = self.path.as_uri() + ('?mode=rw' if write else '?mode=ro')
        with _access(self.path, self._identity), closing(sqlite3.connect(uri, uri=True, timeout=4)) as db, db:
            model.require(_identity(self.path)[0] == self._identity, _CHANGED)
            db.execute('PRAGMA trusted_schema=OFF')
            if not write:
                db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            _schema(db)
            yield db

    def external(self):
        if self.live:
            return snapshot.read()
        return dict(status='已关闭本机快照读取',projects=[])

    def raw(self,db):
        state=json.loads(db.execute('SELECT body FROM workspace WHERE id=1').fetchone()[0])
        model.require(state.get('schema')==1,'数据版本不兼容')
        return state

    def view(self, local_only=False):
        with self.connect(False) as db:
            state=self.raw(db)
        return model.present(state,dict(status='仅本机编排',projects=[]) if local_only else self.external())

    def editing_view(self, query):
        # Never re-read a completely unrelated production database on every keystroke.
        model.require(isinstance(query,dict))
        return self.view(local_only=not str(query.get('project','')).startswith('qj-'))

    def change(self,action,payload,actor='导演'):
        snap=self.external() if isinstance(payload,dict) and (action=='prefs' or str(payload.get('project','')).startswith('qj-')) else {}
        with self.connect() as db:
            data=self.raw(db)
            result=model.mutate(data,snap,action,payload,actor)
            db.execute('UPDATE workspace SET body=? WHERE id=1',(json.dumps(data,ensure_ascii=False,allow_nan=False),))
            if action=='export':
                return backup.encode(data)
            return result

def validate_restore(blob):
    raw=backup.decode(blob)
    try:
        for p in raw['projects']:
            assert_local=p['source'] in ('demo','local') and p['mode'] in ('explore','production')
            model.require(assert_local and not p['id'].startswith('qj-') and p['episodes'])
            model.summarize(p)
            directing.validate(p.get('plans',{}))
            handoff.validate(p.get('handoffs',[]),p['id'],p)
            selection.validate(p.get('selections',{}),p.get('plans',{}),p['id'])
            for j in p['jobs']:
                model.require(j.get('assetType') in model.TYPES and j.get('kind')==model.asset_kind(j['assetType']))
                if 'sourceSeconds' in j:
                    model.require(j.get('kind') in ('video','audio') and type(j['sourceSeconds']) in (int,float)
                                  and 0 < j['sourceSeconds'] <= 86400)
            model.require(set(p.get('plans',{})) <= {e['id'] for e in p['episodes']})
            for k in model.details():
                model.require(type(p[k])==type(model.details()[k]))
            for c in p['candidates']:
                model.find(p['feedback'],c['feedback'])
                model.require(c['scope'] in ('episode','project') and c['state'] in ('pending','approved','revoked','rejected'))
        for ident,meta in raw['annotations'].items():
            model.require(ident.startswith('qj-') and set(meta)-{'plans','handoffs','selections'}==set(model.details()))
            directing.validate(meta.get('plans',{}))
            handoff.validate(meta.get('handoffs',[]),ident)
            selection.validate(meta.get('selections',{}),meta.get('plans',{}),ident)
        for doc in raw['docs']:
            model.require(doc['versions'] and doc['kind'] in ('skill','knowledge'))
            for n,v in enumerate(doc['versions'],1):
                model.require(v['n']==n and isinstance(v['body'],str))
    except (KeyError, TypeError, AttributeError, IndexError, ValueError) as exc:
        raise ValueError('备份的工作台内容不完整') from exc
