"""Each mutation and its audit entry are one local transaction."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
from . import model, snapshot, backup

class Workspace:
    def __init__(self, directory, live=True):
        directory=Path(directory)
        self.path=directory/'studio.sqlite3'
        self.live=live
        if directory.is_symlink() or self.path.is_symlink():
            raise ValueError('数据路径不能是符号链接')
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS workspace (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL)')
            if db.execute('SELECT 1 FROM workspace WHERE id=1').fetchone() is None:
                db.execute('INSERT INTO workspace VALUES(1,?)',(json.dumps(model.initial(),ensure_ascii=False),))
        self.path.chmod(0o600)

    @contextmanager
    def connect(self,write=True):
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db

    def external(self):
        if self.live:
            return snapshot.read()
        return dict(status='已关闭本机快照读取',projects=[])

    def raw(self,db):
        state=json.loads(db.execute('SELECT body FROM workspace WHERE id=1').fetchone()[0])
        model.require(state.get('schema')==1,'数据版本不兼容')
        return state

    def view(self):
        with self.connect(False) as db:
            state=self.raw(db)
        return model.present(state,self.external())

    def change(self,action,payload,actor='导演'):
        snap=self.external() if isinstance(payload,dict) and str(payload.get('project','')).startswith('qj-') else {}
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
            for k in model.details():
                model.require(type(p[k])==type(model.details()[k]))
            for c in p['candidates']:
                model.find(p['feedback'],c['feedback'])
                model.require(c['scope'] in ('episode','project') and c['state'] in ('pending','approved','revoked','rejected'))
        for ident,meta in raw['annotations'].items():
            model.require(ident.startswith('qj-') and set(meta)==set(model.details()))
        for doc in raw['docs']:
            model.require(doc['versions'] and doc['kind'] in ('skill','knowledge'))
            for n,v in enumerate(doc['versions'],1):
                model.require(v['n']==n and isinstance(v['body'],str))
    except (KeyError, TypeError, AttributeError, IndexError, ValueError) as exc:
        raise ValueError('备份的工作台内容不完整') from exc
