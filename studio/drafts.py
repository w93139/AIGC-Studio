"""One explicit local recovery point per project and episode, outside SQLite.

Only 'read' returns the sheet. A stale sheet is for manual inspection only.
Neither saving a revision nor changing a director decision is supported here.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import sys

from . import backup, directing, model


MAX_BYTES = 2 * 1024 * 1024
_ARGS = {"status": set(), "read": {"etag"}, "keep": {"base", "sheet", "etag"}, "remove": {"etag"}}
_RECORD = {"schema", "scope", "base", "version", "savedAt", "nonce", "sheet"}
_CHANGED = "暂存已被其他窗口改动。请重新查看暂存，再决定是否覆盖或删除。"
_BROKEN = "本机暂存损坏或版本不兼容，未覆盖原文件。"
_UNSAFE = "暂存目录或文件不安全。请核对所有者、权限和链接。"
_TOO_LARGE = "本机暂存上限为 2 MiB，请缩短内容或按剧集拆分。"


def _bytes(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                          separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise ValueError("分镜数据无法保存，请核对文字和数字。") from None


def _digest(value):
    return hashlib.sha256(_bytes(value)).hexdigest()


def _file(info):
    directing.need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
                   and stat.S_IMODE(info.st_mode) == 0o600, _UNSAFE)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def _root(app):
    """Walk real directories without following a user-controlled ancestor link."""
    path = Path(app.path).absolute()
    directing.need(os.name == "posix" and path.name == "studio.sqlite3" and ".." not in path.parts, _UNSAFE)
    parts = path.parent.parts[1:]
    if sys.platform == "darwin" and parts and parts[0] in ("var", "tmp", "etc"):
        # macOS exposes these OS-managed aliases under /private.
        parts = ("private", *parts)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root = os.open("/", flags)
    try:
        for part in parts:
            child = os.open(part, flags, dir_fd=root)
            os.close(root)
            root = child
        info = os.fstat(root)
        directing.need(info.st_uid == os.getuid() and not info.st_mode & 0o022, _UNSAFE)
        db = os.stat(path.name, dir_fd=root, follow_symlinks=False)
        directing.need((info.st_dev, info.st_ino, *_file(db)[:2]) == app._identity, _UNSAFE)
        yield root
    finally:
        os.close(root)


@contextmanager
def _directory(root, create):
    if create:
        try:
            os.mkdir("drafts", 0o700, dir_fd=root)
            os.fsync(root)
        except FileExistsError:
            pass
    try:
        folder = os.open("drafts", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
    except FileNotFoundError:
        if create:
            raise
        yield None
        return
    try:
        info = os.fstat(folder)
        directing.need(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700, _UNSAFE)
        yield folder
    finally:
        os.close(folder)


def _stamp(folder, name):
    if folder is None:
        return None
    try:
        return _file(os.stat(name, dir_fd=folder, follow_symlinks=False))
    except FileNotFoundError:
        return None


def _load(folder, name, scope, stamp):
    if stamp is None:
        return None
    directing.need(0 < stamp[2] <= MAX_BYTES, _BROKEN)
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    with os.fdopen(fd, "rb") as stream:
        directing.need(_file(os.fstat(fd)) == stamp, _CHANGED)
        data = stream.read(MAX_BYTES + 1)
    directing.need(len(data) == stamp[2] and _stamp(folder, name) == stamp, _CHANGED)
    try:
        item = json.loads(data.decode("utf-8"), object_pairs_hook=backup._unique_object)
        tag = item.pop("etag")
        directing.need(set(item) == _RECORD and item["scope"] == scope and tag == _digest(item)
                       and type(item["schema"]) is int and item["schema"] == 1
                       and type(item["version"]) is int and item["version"] >= 0
                       and directing.DIGEST.fullmatch(item["base"]) and directing.DIGEST.fullmatch(item["nonce"])
                       and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", item["savedAt"]), _BROKEN)
        # Restore the editor's field order, not the sorted keys of the checksum
        # representation. The editor compares saved check items by serialized value.
        clean = directing.sheet_clean(item["sheet"])
        directing.need(clean == item["sheet"] and clean["rows"], _BROKEN)
        item["sheet"] = clean
        return {**item, "etag":tag}
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        raise ValueError(_BROKEN) from None


def _write(root, folder, name, data, prior):
    stage = "." + secrets.token_hex(16) + ".tmp"
    fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    original = os.fstat(fd)
    published = False
    try:
        with os.fdopen(fd, "wb") as stream:
            _file(original)
            stream.write(data)
            stream.flush()
            os.fsync(fd)
            written = _file(os.fstat(fd))
        directing.need(_stamp(folder, stage) == written and written[2] == len(data), _CHANGED)
        _verify(root, folder, name, prior)
        os.replace(stage, name, src_dir_fd=folder, dst_dir_fd=folder)
        published = True
        os.fsync(folder)
    finally:
        if not published:
            try:
                if os.path.samestat(original, os.stat(stage, dir_fd=folder, follow_symlinks=False)):
                    os.unlink(stage, dir_fd=folder)
            except FileNotFoundError:
                pass


def _verify(root, folder, name, prior):
    actual = os.stat("drafts", dir_fd=root, follow_symlinks=False)
    directing.need(os.path.samestat(actual, os.fstat(folder)) and stat.S_IMODE(actual.st_mode) == 0o700
                   and _stamp(folder, name) == prior, _CHANGED)


def _sheet(project, ep, history, value):
    saved = history[-1] if history else None
    directing.need(not directing.missing_shots(project, ep, saved),
                   "快照暂缺已保存的镜号，请先核对来源，暂存未变。")
    return directing._reconcile(project, ep, {"sheet":value}, saved, len(history))[0]


def _describe(item, project, ep, history, base, read=False):
    if item is None:
        return dict(exists=False, etag=None, base=None, currentBase=base, version=None,
                    savedAt=None, shots=0, stale=False, canRestore=False)
    stale = item["base"] != base or item["version"] != len(history)
    if not stale:
        try:
            # A newly referenced source image may have disappeared since keep.
            _sheet(project, ep, history, item["sheet"])
        except ValueError:
            stale = True
    reply = {k:item[k] for k in ("etag", "base", "version", "savedAt")}
    reply.update(exists=True, currentBase=base, shots=len(item["sheet"]["rows"]),
                 stale=stale, canRestore=not stale)
    if read:
        reply["sheet"] = item["sheet"]
    return reply


def _manage(root, project, query):
    ep = directing._episode(project, query)
    history = directing._history(project, ep)
    base = directing._basis(project, ep, history)
    scope = _digest([project["id"], ep["id"]])
    name = scope + ".json"
    op, expected = query["op"], query.get("etag")
    directing.need(expected is None or isinstance(expected, str) and re.fullmatch("[a-f0-9]{64}", expected),
                   _CHANGED)
    if op == "keep":
        directing.need(query.get("base") == base, "当前底稿已变化。请先核对最新分镜，未覆盖暂存。")
        directing.need(len(_bytes(query.get("sheet"))) <= MAX_BYTES, _TOO_LARGE)
        sheet = _sheet(project, ep, history, query.get("sheet"))
        item = dict(schema=1, scope=scope, base=base, version=len(history), savedAt=model.now(),
                    nonce=secrets.token_hex(16), sheet=sheet)
        item["etag"] = _digest(item)
        data = _bytes(item)
        directing.need(len(data) <= MAX_BYTES, _TOO_LARGE)
    with _directory(root, op == "keep" and expected is None) as folder:
        stamp = _stamp(folder, name)
        current = _load(folder, name, scope, stamp)
        if op in ("keep", "remove") or expected is not None:
            directing.need(expected == (current["etag"] if current else None), _CHANGED)
        if op in ("read", "remove"):
            directing.need(current, "本集没有可用的暂存。")
        if op == "keep":
            directing.need(not directing.missing_shots(project, ep, current),
                           "快照暂缺原暂存中的镜号，未覆盖。请先复制留存并核对来源。")
            _write(root, folder, name, data, stamp)
            current = item
        elif op == "remove":
            _verify(root, folder, name, stamp)
            os.unlink(name, dir_fd=folder)
            os.fsync(folder)
            current = None
        return _describe(current, project, ep, history, base, read=op == "read")


def manage(app, query):
    """Handle status, keep, read or remove. No project identifiers become paths."""
    directing.need(isinstance(query, dict) and isinstance(query.get("op"), str) and query["op"] in _ARGS
                   and set(query) <= {"op", "project", "episode"} | _ARGS[query["op"]]
                   and all(isinstance(query.get(k), str) and 0 < len(query[k]) <= 100 for k in ("project", "episode")),
                   "请指定暂存操作、项目和剧集。")
    pid = query["project"]
    try:
        with _root(app) as root:
            external = app.external() if pid.startswith("qj-") else None
            # BEGIN IMMEDIATE serializes filesystem mutations with other windows,
            # other Studio processes and plan saves. No SQLite row is modified.
            with app.connect(write=query["op"] in ("keep", "remove")) as db:
                db.execute("PRAGMA query_only=ON")
                state = app.raw(db)
                if external is None:
                    project = model.find(state["projects"], pid)
                else:
                    snapshot = model.find(external["projects"], pid)
                    project = {**snapshot, **state["annotations"].get(pid, {})}
                return _manage(root, project, query)
    except (OSError, sqlite3.Error):
        raise ValueError("无法访问本机暂存。请核对目录权限、链接和可用空间，再重新查看。") from None
