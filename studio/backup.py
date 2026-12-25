"""仅备份工作台状态。SHA-256 检查意外损坏，不证明文件来源。"""
import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

_FIELDS = {"schema", "projects", "docs", "audit", "annotations"}
_FORMAT = "aigc-studio"
_VERSION = 1


def _validate(state):
    if not isinstance(state, dict) or set(state) != _FIELDS:
        raise ValueError("工作台数据缺项或含不支持的字段。")
    if type(state["schema"]) is not int or state["schema"] != 1:
        raise ValueError("工作台数据版本不兼容。")
    if not isinstance(state["audit"], list) or not isinstance(state["annotations"], dict):
        raise ValueError("审计或批注数据格式错误。")
    for key in ("projects", "docs"):
        rows = state[key]
        if not isinstance(rows, list) or not rows:
            raise ValueError("项目和文档必须是非空列表。")
        seen = set()
        for row in rows:
            ident = row.get("id") if isinstance(row, dict) else None
            if not isinstance(ident, str) or not ident.strip() or ident in seen:
                raise ValueError("项目或文档编号缺失、无效或重复。")
            seen.add(ident)
            if key == "projects" and str(row.get("source", "")).strip().lower() == "qijing":
                raise ValueError("备份不能包含奇镜只读快照。")


def _json(data):
    try:
        return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True,
                          separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("备份含无法保存的 JSON 数据。") from exc


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 字段重复。")
    return obj


def encode(state: dict) -> bytes:
    """将本地工作区打包为可直接另存的 UTF-8 JSON。"""
    _validate(state)
    body = _json(state)
    if json.loads(body) != state:
        raise ValueError("工作台数据不能无损转换成 JSON。")
    return _json({"format": _FORMAT, "version": _VERSION,
                  "sha256": hashlib.sha256(body).hexdigest(), "state": state})


def decode(blob: bytes) -> dict:
    """拒绝版本不兼容、缺少字段或校验和不一致的备份。"""
    if not isinstance(blob, bytes):
        raise ValueError("请提供工作台备份文件的原始字节。")
    try:
        bundle = json.loads(blob.decode("utf-8"), object_pairs_hook=_unique_object)
    except (ValueError, RecursionError) as exc:
        raise ValueError("备份不是有效的 UTF-8 JSON，或含重复字段。") from exc
    if (not isinstance(bundle, dict) or set(bundle) != {"format", "version", "sha256", "state"}
            or bundle["format"] != _FORMAT or type(bundle["version"]) is not int
            or bundle["version"] != _VERSION):
        raise ValueError("备份缺项、格式不符或版本不兼容。")
    state = bundle["state"]
    _validate(state)
    if hashlib.sha256(_json(state)).hexdigest() != bundle["sha256"]:
        raise ValueError("备份校验失败，文件可能已损坏或被修改。")
    return state


def restore(blob: bytes, directory: Path) -> Path:
    """从校验通过的状态新建 SQLite 文件，绝不打开已有目标库。"""
    body = _json(decode(blob)).decode("utf-8")
    directory = Path(directory).absolute()
    target = directory / "studio.sqlite3"
    try:
        if directory.is_symlink():
            raise ValueError("请用真实空目录恢复，不能用符号链接。")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if any(directory.iterdir()):
            raise ValueError("恢复目录必须为空，已有文件未改动。")
        with tempfile.TemporaryDirectory(dir=directory, prefix=".restore-") as tmp:
            stage = Path(tmp) / target.name
            stage.touch(mode=0o600, exist_ok=False)
            with closing(sqlite3.connect(stage)) as db:
                with db:
                    db.execute("CREATE TABLE workspace (id INTEGER PRIMARY KEY CHECK(id=1), "
                               "body TEXT NOT NULL)")
                    db.execute("INSERT INTO workspace (id,body) VALUES (1,?)", (body,))
                if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise ValueError("恢复后的数据库校验失败。")
            if any(path != Path(tmp) for path in directory.iterdir()):
                raise ValueError("恢复期间目录已被使用，已有文件未改动。")
            # 同一文件系统内原子发布。若有其他进程先创建目标，link 会直接失败。
            os.link(stage, target)
    except (OSError, sqlite3.Error) as exc:
        raise ValueError("无法恢复，请检查目标目录、磁盘空间和写入权限。") from exc
    return target
