"""Optional, strictly offline transfer of two local reference indexes."""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import unicodedata

from . import backup, methods, techniques, vault
from .snapshot import SENSITIVE
from .vault import check

ROOT = Path(__file__).resolve().parents[1]
PURPOSE = "studio.library.v1"
FILES = ("checks.json", "methods.json")
MAX_FILE = 2 * 1024 * 1024
MAX_TOKEN = 6 * 1024 * 1024
_PRIVATE = re.compile(
    r"data:(?:image/|[^\s,]*;base64,)|-----BEGIN [A-Z ]*(?:PRIVATE KEY|CERTIFICATE)-----|"
    r"(?:gh[pousr]_|github_pat_|sk-)[a-z0-9_-]{6,}|"
    r"""(?:secret|passwd|password|access[_ -]?key|api[_ -]?key|token|authorization|cookie|密码|密钥|令牌|口令)["'”’]?\s*[:=：]""",
    re.I)


def _stamp(path, limit=None):
    try:
        info = vault.plain_path(path).lstat()
    except OSError:
        raise ValueError("未找到或无法读取所需文件，请检查两份资料、离线包或恢复密钥的路径及权限。") from None
    check(info.st_uid == os.getuid() and not info.st_mode & 0o077, "资料目录和文件需归当前用户所有且仅本人可访问。")
    if limit is None:
        check(stat.S_ISDIR(info.st_mode), "请指定真实目录。")
    else:
        check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= limit,
              "文件为空、过大、有硬链接或类型不受支持。")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read(path, limit):
    before = _stamp(path, limit)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        check((info.st_dev, info.st_ino) == before[:2], "读取前文件发生变化。")
        data = stream.read(limit + 1)
    check(len(data) == before[2] and before == _stamp(path, limit), "读取期间文件发生变化。")
    return data


def _paths(directory, package, key):
    directory, package, key = (vault.plain_path(Path(p).expanduser()) for p in (directory, package, key))
    check(os.name == "posix", "离线资料包需支持文件权限和原子目录重命名的系统。")
    check(package.suffix == ".fernet" and package.name.casefold() not in {vault.REMOTE_FILE, vault.TOKEN_FILE},
          "请为离线资料包另取一个 .fernet 文件名。")
    for path in (package, key):
        check(not any(path.resolve().is_relative_to(root.resolve()) for root in (ROOT, directory)),
              "请把恢复密钥和离线资料包放在代码仓库及资料目录以外。")
    check(package.resolve() != key.resolve(), "资料包和恢复密钥不能使用同一路径。")
    before = _stamp(key, 128)
    box = vault.cipher(key)
    check(before == _stamp(key, 128), "读取期间恢复密钥发生变化。")
    return directory, package, box


def _text(value, limit):
    check(methods._text(value, limit), "资料含过长或异常文本。")
    text = unicodedata.normalize("NFKC", value)
    check(not SENSITIVE.search(text) and not _PRIVATE.search(text), "资料疑似包含凭据、地址或嵌入内容，已停止。")


def _source(value):
    # methods.validate has already checked the relative path and line range.
    # Scan ordinary lower-case, hyphenated document titles as separate words.
    # A token prefix, mixed case, digits or opaque long segments stay intact.
    parts = value.split("/")
    for i, part in enumerate(parts):
        if (re.fullmatch(r"[a-z]{2,12}(?:-[a-z]{2,12}){2,9}(?:\.md:[0-9]+(?:-[0-9]+)?)?", part)
                and not re.search(r"(?:^|-)sk-", part)):
            parts[i] = part.replace("-", " ")
    _text("/".join(parts), 400)


def _validate(data):
    check(isinstance(data, dict) and set(data) == set(FILES), "资料包缺项或含未允许的文件。")
    try:
        rows = techniques.validate(data["checks.json"])
        label, items = methods.validate(data["methods.json"])
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise ValueError("专项或方法索引的格式、版本或编号无效。") from None
    # Never silently include or drop an unrecognized field.
    check(rows == data["checks.json"], "专项库含未允许的字段。")
    ids = {row["id"] for row in rows}
    for row in rows:
        for field in techniques.FIELDS:
            _text(row[field], 450)
        for tag in row["tags"]:
            _text(tag, 60)
    _text(label, 80)
    for item in items:
        check(ids.issuperset(item["checks"]), "方法引用了本包缺少的专项编号，请核对两份资料是否配套。")
        for field, limit in methods.FIELDS.items():
            _text(item[field], limit)
        for source in item["sources"]:
            _source(source)
    check(all(len(vault.compact(data[name])) <= MAX_FILE for name in FILES), "单份索引不能超过 2 MiB。")
    return data


def _load(directory):
    # Only these two fixed names are opened. Index source strings are inert.
    folder = _stamp(directory)
    files = {name: _stamp(directory / name, MAX_FILE) for name in FILES}
    try:
        data = {name: json.loads(_read(directory / name, MAX_FILE).decode("utf-8"),
                                 object_pairs_hook=backup._unique_object) for name in FILES}
    except (ValueError, RecursionError):
        raise ValueError("资料发生变化、含重复字段或不是有效的 UTF-8 JSON。") from None
    check(folder == _stamp(directory) and all(_stamp(directory / k, MAX_FILE) == v for k, v in files.items()),
          "读取期间资料发生变化，请重新核对。")
    return _validate(data)


def export_library(directory, package, key):
    directory, package, box = _paths(directory, package, key)
    check(not package.exists(), "资料包已经存在，请另取文件名。")
    data = _load(directory)
    token = vault.seal(box, PURPOSE, data)
    check(len(token) <= MAX_TOKEN and vault.unseal(box, PURPOSE, token) == data, "资料包超限或加密校验失败。")
    vault.write_local(package, token, create=True)
    return "已在本机加密并核对两份资料索引，未上传。"


def restore_library(directory, package, key):
    directory, package, box = _paths(directory, package, key)
    target = _stamp(directory) if directory.exists() else None
    data = _validate(vault.unseal(box, PURPOSE, _read(package, MAX_TOKEN)))
    directory.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory.parent, prefix=".studio-library-") as tmp:
        stage = Path(tmp) / "ready"
        stage.mkdir(mode=0o700)
        for name in FILES:
            vault.write_local(stage / name, vault.compact(data[name]), create=True)
        check(_load(stage) == data, "恢复回读不一致，未发布资料。")
        check(target == (_stamp(directory) if directory.exists() else None), "恢复期间目标已变化，未覆盖原有资料。")
        # POSIX publishes both files in one rename and refuses a nonempty
        # destination, including hidden entries or files created concurrently.
        try:
            os.rename(stage, directory)
        except OSError as exc:
            if exc.errno in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOTDIR, errno.EISDIR):
                raise ValueError("恢复目标必须为空或不存在，未覆盖原有资料。") from None
            raise
    return "已离线恢复两份资料索引并核对专项关联，未联网。"
