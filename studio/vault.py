"""Client-side encrypted workspace transfer. Never imported by the HTTP service.

Only one known SQLite row and the optional local credential vault are read.
No directory walk, media opening, production snapshot, or system credential lookup.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import base64
import json
import os
import re
import sqlite3
import stat
import sys
import tempfile

from cryptography.fernet import Fernet, InvalidToken

from . import backup
from .db import validate_restore

MAX_PACKAGE = 12 * 1024 * 1024
REMOTE_FILE = "workspace.fernet"
TOKEN_FILE = ".api.fernet"
RECEIPT = ".sync.json"
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
OID = re.compile(r"[0-9a-f]{40,64}")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def plain_path(path: Path):
    """Reject symlinks in user-selected paths. Ignore the OS /var alias on macOS."""
    path = path.absolute()
    check(".." not in path.parts, "请使用不含上级跳转的路径。")
    for item in (path, *path.parents):
        if str(item) in {"/var", "/tmp", "/etc"} and sys.platform == "darwin":
            continue
        check(not item.is_symlink(), "请使用真实目录或文件，不支持符号链接。")
    return path


def read_local(path, limit, private=False):
    path = plain_path(Path(path))
    check(path.is_file(), "本机文件不存在，请核对目录、密钥和操作。")
    with path.open("rb") as file:
        st = os.fstat(file.fileno())
        check(stat.S_ISREG(st.st_mode) and st.st_size <= limit, "文件过大或类型不支持。")
        if private and os.name == "posix":
            check((st.st_mode & 0o077) == 0 and st.st_uid == os.getuid(),
                  "密钥或凭据文件需归当前用户所有，且仅本人可读写。")
        data = file.read(limit + 1)
    check(len(data) <= limit, "文件过大。")
    return data


def write_local(path, data, *, create=False):
    path = plain_path(Path(path))
    path.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".studio-write-") as temp:
        stage = Path(temp) / "new"
        with stage.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if create:
            check(not path.exists(), "目标已存在，不会改写原有密钥或文件。")
            os.link(stage, path)
        else:
            os.replace(stage, path)


def make_key(path):
    write_local(path, Fernet.generate_key() + b"\n", create=True)


def cipher(path):
    if not Path(path).exists():
        raise ValueError("未找到恢复密钥。换机请先从独立保管处取回原密钥，不能用新密钥替代。")
    raw = read_local(path, 128, private=True).strip()
    check(re.fullmatch(rb"[A-Za-z0-9_-]{43}=", raw), "恢复密钥格式不正确。")
    return Fernet(raw)


def compact(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def seal(box, purpose, data):
    return box.encrypt(compact({"kind": purpose, "v": 1, "content": data}))


def unseal(box, purpose, encrypted):
    check(isinstance(encrypted, bytes) and 0 < len(encrypted) <= MAX_PACKAGE, "加密包大小不符合要求。")
    try:
        check(base64.b64encode(base64.b64decode(encrypted, altchars=b"-_", validate=True),
                               altchars=b"-_") == encrypted, "加密包格式不正确。")
        obj = json.loads(box.decrypt(encrypted), object_pairs_hook=backup._unique_object)
    except (ValueError, TypeError, InvalidToken, RecursionError) as exc:
        raise ValueError("无法验证加密包。请核对恢复密钥和文件完整性。") from exc
    check(isinstance(obj, dict) and set(obj) == {"kind", "v", "content"}
          and obj["kind"] == purpose and type(obj["v"]) is int and obj["v"] == 1,
          "加密包用途或版本不符。")
    return obj["content"]


def valid_keys(items):
    check(isinstance(items, dict) and len(items) <= 100
          and all(NAME.fullmatch(k) and isinstance(v, str) and 0 < len(v) <= 16384
                  for k, v in items.items()), "凭据名称或长度不符合要求。")
    return items


def credentials(directory, box):
    path = plain_path(Path(directory) / TOKEN_FILE)
    if not path.exists():
        return {}
    return valid_keys(unseal(box, "studio.api", read_local(path, MAX_PACKAGE, True)))


def edit_key(directory, box, name, value=None):
    check(NAME.fullmatch(name), "名称请使用字母开头的英文标识，如 IMAGE_API_KEY。")
    check(plain_path(Path(directory) / "studio.sqlite3").is_file(), "请先初始化或恢复工作台。")
    items = credentials(directory, box)
    if value is None:
        check(name in items, "未找到此名称。")
        del items[name]
    else:
        items[name] = value
    token = seal(box, "studio.api", valid_keys(items))
    check(len(token) <= MAX_PACKAGE, "凭据过多，未保存。")
    write_local(Path(directory) / TOKEN_FILE, token)


def snapshot(directory, box):
    path = plain_path(Path(directory) / "studio.sqlite3")
    check(path.is_file(), "工作台尚未初始化，请先启动或选择已有工作台。")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=4)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        row = db.execute("SELECT body FROM workspace WHERE id=1").fetchone()
        check(row and len(row[0]) <= MAX_PACKAGE, "记录缺失或超出同步容量。")
        saved = backup.encode(json.loads(row[0], object_pairs_hook=backup._unique_object))
    validate_restore(saved)
    return {"workspace": json.loads(saved), "api": credentials(directory, box)}


def unpack(box, token):
    obj = unseal(box, "studio.personal", token)
    check(isinstance(obj, dict) and set(obj) == {"workspace", "api"}, "加密包内容不完整。")
    validate_restore(compact(obj["workspace"]))
    valid_keys(obj["api"])
    return obj


@dataclass(frozen=True)
class Remote:
    name: str
    repo_id: int
    sha: str | None
    token: bytes | None

    def receipt(self):
        return {"repository": self.name, "id": self.repo_id, "sha": self.sha}


def receipt(directory):
    loc = plain_path(Path(directory) / RECEIPT)
    if not loc.exists():
        return None
    try:
        obj = json.loads(read_local(loc, 1024))
    except ValueError as exc:
        raise ValueError("本机同步记录损坏，请先恢复到新目录核对。") from exc
    check(isinstance(obj, dict) and set(obj) == {"repository", "id", "sha"}
          and type(obj["id"]) is int and isinstance(obj["repository"], str)
          and isinstance(obj["sha"], str) and OID.fullmatch(obj["sha"]),
          "本机同步记录损坏，请先恢复到新目录核对。")
    return obj


def same_repo(here, there):
    check(not here or (here["repository"] == there.name and here["id"] == there.repo_id),
          "当前工作台已绑定其他私库，停止同步。")


def push(remote, directory, box, confirm):
    """Compare the remote object, then use GitHub's expected blob SHA on write."""
    state = snapshot(directory, box)
    here = receipt(directory)
    there = remote.read()
    same_repo(here, there)
    if there.token is not None and unpack(box, there.token) == state:
        # A previous request may have succeeded even if its response was lost.
        if here != there.receipt():
            write_local(directory / RECEIPT, compact(there.receipt()))
        return "远端内容一致，无需重复上传。"
    check((here is None and there.sha is None) or (here and here["sha"] == there.sha),
          "远端已有其他版本或本机缺少同步记录。请先恢复到新目录核对，未覆盖任何版本。")
    token = seal(box, "studio.personal", state)
    check(len(token) <= MAX_PACKAGE, "加密包超过 12 MiB，未上传。请使用受保护的离线备份。")
    check(confirm(there.name, len(token), len(state["api"])), "已取消，未上传。")
    check(snapshot(directory, box) == state and receipt(directory) == here,
          "确认期间本机内容已变更，请重新核对后上传。")
    remote.put(there, token)
    verified = remote.read()
    check(verified.repo_id == there.repo_id and verified.name == there.name and
          verified.token == token and verified.sha and unpack(box, verified.token) == state,
          "远端写入后校验未通过。请先查询状态，不要覆盖远端。")
    write_local(directory / RECEIPT, compact(verified.receipt()))
    if snapshot(directory, box) != state:
        return "上传后回读校验通过。同步期间本机有新修改，请再检查状态。"
    return "已在本机加密，上传后回读与解密校验通过。"


def pull(remote, directory, box):
    """Restore into an empty folder. Publish the database last, without replacement."""
    directory = plain_path(Path(directory))
    check(not directory.exists() or (directory.is_dir() and not any(directory.iterdir())),
          "恢复目标须为空或不存在。现有工作台未改动。")
    there = remote.read()
    check(there.token is not None and there.sha, "私库尚未收到工作台加密包。")
    state = unpack(box, there.token)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    check(not any(directory.iterdir()), "恢复期间目录已被占用。")
    if os.name == "posix":
        check((directory.stat().st_mode & 0o077) == 0, "恢复目录需仅本人可访问，请选择一个新的目录。")
    with tempfile.TemporaryDirectory(dir=directory, prefix=".studio-restore-") as tmp:
        stage = Path(tmp) / "local"
        backup.restore(compact(state["workspace"]), stage)
        files = [RECEIPT]
        write_local(stage / RECEIPT, compact(there.receipt()), create=True)
        if state["api"]:
            write_local(stage / TOKEN_FILE, seal(box, "studio.api", state["api"]), create=True)
            files.append(TOKEN_FILE)
        check(snapshot(stage, box) == state, "恢复后回读不一致。")
        check(not any(x != Path(tmp) for x in directory.iterdir()), "恢复期间目录已被占用。")
        made = []
        try:
            for filename in [*files, "studio.sqlite3"]:
                src, dst = stage / filename, directory / filename
                os.link(src, dst)
                made.append((src, dst))
        except OSError:
            for src, dst in reversed(made):
                if dst.exists() and not dst.is_symlink() and src.samefile(dst):
                    dst.unlink()
            raise
    return "已恢复到独立目录并核对工作台与凭据。"


def status(remote, directory, box):
    there = remote.read()
    here = receipt(directory)
    same_repo(here, there)
    if not there.sha:
        return "远端为空。" if not here else "远端记录消失，已阻止直接上传。"
    state = unpack(box, there.token)
    if not (directory / "studio.sqlite3").exists():
        return "密钥校验成功，可恢复到空目录。"
    if snapshot(directory, box) == state:
        if here != there.receipt():
            return "本机与远端内容一致。请执行一次上传以修复同步记录，不会重复上传。"
        return "本机与远端加密包内容一致。"
    if not here or here["sha"] != there.sha:
        return "远端版本不同，先恢复到另一个空目录核对。"
    return "本机有尚未同步的修改。"
