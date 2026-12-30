"""Discover the installed Qijing MCP without starting its production Store.

Standard MCP over stdio runs in a separate, sandboxed, read-only process.
No user-supplied command, path, run, tool, query or network setting is accepted.
The only input to the child is a small projection of numeric and state fields
with temporary row numbers. No project IDs, prompts, comments, URLs or accounts.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys
import threading
import time


_LINK = Path.home() / ".agents/skills/goodcase-qijing"
_PROBE = Path(__file__).with_name("qijing_probe.mjs").absolute()
_SANDBOX = Path("/usr/bin/sandbox-exec")
_PROTOCOL = "2025-11-25"
_LIMIT = 2 ** 21
_TIMEOUT = 4
_lock = threading.Lock()
_cache = {}

# macOS checks actual resolved targets, in addition to Node's own permission
# model. Anonymous descriptors are needed for stdio and the system loader.
_PROFILE = """
(version 1)
(deny default)
(allow process-exec (literal (param "NODE")))
(allow signal (target self))
(allow sysctl-read)
(allow file-read-metadata (literal (param "PLUGIN")) %s)
(allow file-read*
  (literal "/") (require-not (subpath "/"))
  (literal "/dev/null") (literal "/dev/urandom") (literal "/dev/random")
  (literal (param "NODE")) (literal (param "PROBE"))
  (literal (param "ENTRY")) (literal (param "PACKAGE"))
  (subpath (param "LIB")) (subpath (param "DEPS"))
  (subpath "/System/Library") (subpath "/usr/lib"))
(allow file-map-executable
  (literal (param "NODE")) (subpath "/usr/lib")
  (subpath "/System/Library") (require-not (subpath "/")))
"""


def _report(status, message):
    return dict(status=status, message=message, version=None, tools=[], interfaces={}, models=dict(image=[], video=[]),
                protocol=None, progressOnly=False, isolated=False, fingerprint=None,
                limits=dict(minSeconds=None, maxSeconds=None, imageReferences=None, videoReferences=None,
                            ratios=[], imageRatios=[]),
                issueCategories=[],
                checkedAt=datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                history=dict(checked=0, matches=0, jobs=0), costs=dict(checked=0, matches=0, adjusted=0))


def offline():
    return dict(_report("offline", "已关闭本机奇镜读取，未启动接口检查"), checkedAt=None)


def inspect(live=True):
    if not live:
        return offline()
    from . import snapshot
    return snapshot.read()["connector"]


def compare_tools(query, *, live):
    """One-shot comparison, supplied by the calling host. No persistence or dispatch."""
    from .snapshot import SENSITIVE
    names = query.get("tools") if isinstance(query, dict) else None
    if (not isinstance(names, list) or set(query) != {"tools"} or len(names) > 400
            or any(not isinstance(n, str) or len(n) > 64 or SENSITIVE.search(n)
                   or not re.fullmatch(r"[a-z][a-z0-9_]*(?:[.-][a-z0-9_]+)*", n) for n in names)
            or len(set(names)) != len(names)):
        raise ValueError("请只传入当前会话的奇镜工具短名列表，去除前缀和重复项。")
    report = inspect(live)
    available = bool(report["version"] and report["tools"])
    installed, supplied = set(report["tools"]), set(names)
    return dict(status=report["status"], version=report["version"], comparable=available,
                both=sorted(supplied & installed) if available else None,
                installedOnly=sorted(installed - supplied) if available else None,
                sessionOnly=sorted(supplied - installed) if available else None,
                notice="只比较本机声明和本次提供的会话工具名，未验证在线权限、登录或参数兼容性。"
                       if available else "未取得本机声明，无法判断会话差异。")


def _require(cond):
    if not cond:
        raise ValueError("接口校验未通过")


def _trusted(info, *, directory=False):
    _require(info.st_uid in (0, os.getuid()) and not info.st_mode & 0o022)
    _require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
    if not directory:
        _require(info.st_nlink == 1 and info.st_size < 2 ** 20)


def _source(path):
    """Check the actual open file. Reject aliases, swaps and growing files."""
    before = path.lstat()
    _trusted(before)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW_ANY", os.O_NOFOLLOW) | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        actual = os.fstat(fd)
        _trusted(actual)
        _require(os.path.samestat(before, actual))
        data = f.read(2 ** 20)
        _require(len(data) == actual.st_size and os.fstat(fd).st_ctime_ns == actual.st_ctime_ns)
        return data


def _installed():
    # register.mjs installs a fixed local Skill link next to server.mjs.
    # Do not run the registration CLI, parse a shell command or read secrets.
    if sys.platform != "darwin" or not _SANDBOX.is_file() or not _LINK.is_symlink():
        return None
    _require(_LINK.lstat().st_uid == os.getuid())
    skill = _LINK.resolve(strict=True)
    _require(skill.parts[-2:] == ("skills", "goodcase-qijing"))
    root = skill.parents[1]
    deps = root / "node_modules"
    for path in (root, root / "skills", skill, root / "lib", deps,
                 deps / "@modelcontextprotocol", deps / "@modelcontextprotocol/sdk", deps / "zod"):
        _trusted(path.lstat(), directory=True)
    runtime = next((p.resolve() for p in (Path.home() / ".local/bin/node", Path("/opt/homebrew/bin/node"),
                                           Path("/usr/local/bin/node")) if p.is_file()), None)
    if runtime is None:
        return None
    info = runtime.stat()
    _require(runtime.name == "node" and stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.getuid()) and
             not info.st_mode & 0o022 and os.access(runtime, os.X_OK))
    sources = [root / "package.json", root / "server.mjs", _PROBE,
               root / "node_modules/@modelcontextprotocol/sdk/package.json",
               root / "node_modules/zod/package.json", *sorted((root / "lib").glob("*.mjs"))]
    _require(len(sources) <= 128)
    stamp = hashlib.sha256(str((info.st_dev, info.st_ino, info.st_ctime_ns)).encode())
    head = {}
    for path in sources:
        data = _source(path)
        if path.parent == root:
            head[path.name] = data
        stamp.update(path.name.encode())
        stamp.update(hashlib.sha256(data).digest())
    package = json.loads(head["package.json"])
    version = package.get("version")
    _require(package.get("name") == "qijing-personal" and re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", version))
    # Reject a new bootstrap convention before it could instantiate a real Store.
    entry = head["server.mjs"].decode("utf8")
    _require(re.search(r"""import\s*\{\s*Store\s*\}\s*from\s*['"]\./lib/store\.mjs['"]""", entry))
    _require(re.search(r"""import\s*\{\s*Bridge\s*\}\s*from\s*['"]\./lib/bridge\.mjs['"]""", entry))
    return root, runtime, version, stamp.hexdigest()


def _argv(root, runtime):
    params = dict(NODE=runtime, PLUGIN=root, PROBE=_PROBE, ENTRY=root / "server.mjs",
                  LIB=root / "lib", DEPS=root / "node_modules", PACKAGE=root / "package.json")
    parents = sorted(set(root.parents) | set(runtime.parents) | set(_PROBE.parents))
    ancestors = {f"P{i}": path for i, path in enumerate(parents)}
    profile = _PROFILE % " ".join(f'(literal (param "{k}"))' for k in ancestors)
    args = [str(_SANDBOX)]
    for key, path in {**params, **ancestors}.items():
        _require(path.is_absolute() and not re.search(r"[\x00-\x1f*,]", str(path)))
        args.extend(["-D", f"{key}={path}"])
    return [*args, "-p", profile, str(runtime), "--permission", "--max-old-space-size=128",
            *(f"--allow-fs-read={params[k]}" for k in ("LIB", "DEPS", "ENTRY", "PACKAGE")),
            str(_PROBE), str(root)]


class _Wire:
    """A deadline covers input, all pages of discovery and the single allowed call."""
    def __init__(self, proc):
        self.proc, self.buffer = proc, bytearray()
        self.deadline, self.left = time.monotonic() + _TIMEOUT, _LIMIT
        for stream in (proc.stdin, proc.stdout):
            os.set_blocking(stream.fileno(), False)

    def _wait(self, incoming):
        delay = self.deadline - time.monotonic()
        if delay <= 0 or not any(select.select([self.proc.stdout] if incoming else [],
                                               [] if incoming else [self.proc.stdin], [], delay)[:2]):
            raise TimeoutError

    def send(self, payload):
        data = memoryview(payload)
        while data:
            self._wait(False)
            try:
                n = os.write(self.proc.stdin.fileno(), data)
            except BlockingIOError:
                continue
            _require(n > 0)
            data = data[n:]

    def read(self):
        while b"\n" not in self.buffer:
            self._wait(True)
            try:
                part = os.read(self.proc.stdout.fileno(), min(self.left + 1, 32768))
            except BlockingIOError:
                continue
            self.left -= len(part)
            _require(part and self.left >= 0)
            self.buffer.extend(part)
        line, _, self.buffer = self.buffer.partition(b"\n")
        value = json.loads(line)
        _require(isinstance(value, dict))
        return value


@contextmanager
def _open(root, runtime):
    # No inherited access tokens, NODE_OPTIONS, user home, login or shell.
    with subprocess.Popen(_argv(root, runtime), shell=False, cwd="/", close_fds=True,
                          env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"},
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            yield _Wire(proc)
        finally:
            if proc.poll() is None:
                proc.kill()


def _message(wire, sequence, method, **params):
    request = dict(jsonrpc="2.0", method=method, params=params)
    if sequence:
        request["id"] = sequence
    wire.send(json.dumps(request, separators=(",", ":")).encode() + b"\n")
    if not sequence:
        return
    reply = wire.read()
    _require(reply.get("jsonrpc") == "2.0" and type(reply.get("id")) is int and reply["id"] == sequence)
    _require("error" not in reply and isinstance(reply.get("result"), dict))
    return reply["result"]


def _models(schema):
    from .snapshot import SENSITIVE
    values = schema.get("properties", {}).get("model", {}).get("enum", [])
    _require(isinstance(values, list) and len(values) <= 100)
    return list(dict.fromkeys(name for name in values if isinstance(name, str)
                              and re.fullmatch(r"[\w][\w .+()\-]{0,59}", name) and not SENSITIVE.search(name)))


def _limits(image, video):
    def cap(field, key):
        value = field.get(key)
        return value if type(value) is int and 0 < value <= 10000 else None
    seconds = video.get("seconds", {})
    low, high = cap(seconds, "minimum"), cap(seconds, "maximum")
    if low and high and low > high:
        low = high = None
    def ratios(source):
        values = source.get("ratio", {}).get("enum", [])
        return [v for v in values[:40] if isinstance(v, str) and re.fullmatch(r"\d{1,3}:\d{1,3}", v)]
    return dict(minSeconds=low, maxSeconds=high, imageReferences=cap(image.get("references", {}), "maxItems"),
                videoReferences=cap(video.get("referenceImages", {}), "maxItems"),
                ratios=ratios(video), imageRatios=ratios(image))


def _interface(schema):
    """Project parameter names only. Never reflect example values, defaults or instructions."""
    from .snapshot import SENSITIVE
    _require(isinstance(schema, dict))
    fields, required = [], []
    def collect(current, prefix=""):
        keys = current.get("properties", {})
        mandatory = current.get("required", [])
        _require(isinstance(keys, dict) and len(keys) <= 128 and isinstance(mandatory, list) and len(mandatory) <= 128)
        for key, spec in sorted(keys.items()):
            if (not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,39}", key) or SENSITIVE.search(key)
                    or re.search(r"secret|passw|api_?key|authorization|cookie|token|credential|private_?key", key, re.I)):
                continue
            fields.append(prefix + key)
            if key in mandatory:
                required.append(prefix + key)
            if not prefix and key == "items" and isinstance(spec, dict) and isinstance(spec.get("items"), dict):
                collect(spec["items"], "items[].")
    collect(schema)
    # A changed enum, default or nested type also matters when names are the same.
    raw = json.dumps(schema, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return dict(fields=fields, required=required, signature=hashlib.sha256(raw).hexdigest()[:16])


def _discover(wire, version, report):
    from .snapshot import SENSITIVE
    init = _message(wire, 1, "initialize", protocolVersion=_PROTOCOL, capabilities={},
                    clientInfo={"name": "AIGC-Studio", "version": "1.0.0"})
    server = init["serverInfo"]
    _require(server["name"] == "qijing-personal" and server["version"] == version)
    _require(init["protocolVersion"] in (_PROTOCOL, "2025-06-18", "2025-03-26", "2024-11-05"))
    _require(isinstance(init["capabilities"].get("tools"), dict))
    _message(wire, None, "notifications/initialized")
    tools, params, hints = {}, {}, {}
    for sequence in range(2, 6):
        page = _message(wire, sequence, "tools/list", **params)
        _require(isinstance(page["tools"], list) and len(page["tools"]) <= 100)
        for tool in page["tools"]:
            name = tool.get("name")
            # Catalog names are for display only. Never normalize similar
            # spellings to an existing tool or derive the call from this list.
            if (not isinstance(name, str) or len(name) > 64 or SENSITIVE.search(name)
                    or not re.fullmatch(r"[a-z][a-z0-9_]*(?:[.-][a-z0-9_]+)*", name)):
                continue
            _require(name not in tools)
            tools[name] = tool["inputSchema"]
            if name == "canvas_status":
                hints = tool.get("annotations", {})
        if not page.get("nextCursor"):
            break
        cursor = page["nextCursor"]
        _require(isinstance(cursor, str) and len(cursor) <= 512)
        params = dict(cursor=cursor)
    else:
        raise ValueError
    images = tools.get("generate_images", {}).get("properties", {}).get("items", {}).get("items", {})
    videos = tools.get("generate_video", {})
    issues = tools.get("badcases", {}).get("properties", {}).get("category", {}).get("enum", [])
    status = tools.get("canvas_status", {})
    fields = status.get("properties", {})
    report.update(version=version, protocol=init["protocolVersion"], isolated=True, tools=list(tools),
                  interfaces={name: _interface(schema) for name,schema in tools.items()},
                  models=dict(image=_models(images), video=_models(videos)),
                  limits=_limits(images.get("properties", {}), videos.get("properties", {})),
                  issueCategories=[v for v in issues[:100] if isinstance(v, str) and re.fullmatch(r"[a-z_]{1,32}", v)],
                  progressOnly=fields.get("progressOnly", {}).get("type") == "boolean")
    # Tool discovery is not operational permission, including for readOnlyHint.
    # No unknown option may turn {} into a login, network check or write.
    if (not isinstance(hints, dict) or hints.get("readOnlyHint", True) is not True
            or hints.get("destructiveHint", False) is not False or hints.get("openWorldHint", False) is not False):
        report.update(status="limited", message="本机历史接口的只读或联网声明有变，未调用该工具，仅读取快照")
        return False
    flags = {"verify", "previews", "reopen", "resumeLogin", "progressOnly"}
    common = {"title", "description", "type"}
    if (status.get("type") != "object" or status.get("required", []) != []
            or status.get("additionalProperties", False) is not False
            or status.keys() - (common | {"$schema", "required", "properties", "additionalProperties"})
            or not {"run", "query"} <= fields.keys()
            or fields.keys() - (flags | {"run", "query"})
            or any(fields[k].get("type") != "string"
                   or fields[k].keys() - (common | {"pattern", "minLength", "maxLength"}) for k in ("run", "query"))
            or any(fields[k].get("type") != "boolean" or fields[k].get("default") is not False
                   or fields[k].keys() - (common | {"default"}) for k in flags & fields.keys())):
        report.update(status="limited", message="未找到兼容的本机历史查询参数，未调用该工具，仅读取快照")
        return False
    result = _message(wire, 6, "tools/call", name="canvas_status", arguments={})
    _require(not result.get("isError") and len(result["content"]) == 1 and result["content"][0]["type"] == "text")
    return json.loads(result["content"][0]["text"])["recent"]


def _matches(run, reply):
    if reply.get("source") != "local" or reply.get("run") != run["id"] or reply.get("workflowMode") != run["workflowMode"]:
        return False
    if not isinstance(reply.get("jobs"), list) or len(reply["jobs"]) != len(run["jobs"]):
        return False
    for a, b in zip(run["jobs"], reply["jobs"]):
        terminal = a.get("settlement", {}).get("phase")
        waiting = bool(terminal and a["phase"] not in {"done", "failed"})
        if (a["key"] != b.get("key") or (terminal or a["phase"]) != b.get("phase")
                or b.get("needsWriteBack", False) is not waiting or waiting and b.get("localPhase") != a["phase"]):
            return False
    return True


def _probe(install, data, rows):
    root, runtime, version, stamp = install
    report = _report("limited", "仅发现接口，历史查询或费用规则尚未通过隔离校验")
    with _open(root, runtime) as wire:
        # The bootstrap is private to the adapter. Subsequent frames are pure MCP.
        wire.send(len(data).to_bytes(4, "big") + data)
        charges = wire.read()["charges"]
        recent = _discover(wire, version, report)
    _require(_installed() == install)
    report["fingerprint"] = stamp[:12]
    if not isinstance(recent, list) or len(recent) != min(10, len(rows)):
        return report, []
    history = report["history"]
    history.update(checked=len(recent), matches=sum(_matches(a, b) for a, b in zip(rows, recent)),
                   jobs=sum(len(row["jobs"]) for row in rows[:10]))
    if history["matches"] != history["checked"] or not isinstance(charges, list) or len(charges) != len(rows):
        return report, []
    for charge in charges:
        _require(isinstance(charge, list) and len(charge) == 2 and
                 all(type(n) in (int, float) and math.isfinite(n) and 0 <= n < 1e12 for n in charge))
    report.update(status="ready", message="已在隔离环境核对本机 MCP 和费用规则，未登录或查询云端")
    return report, charges


def discover(rows):
    """Cache only counts, metadata and numeric results, never the source database."""
    try:
        with _lock:
            install = _installed()
            if install is None:
                return _report("unavailable", "未找到可隔离运行的本机奇镜 MCP，仅读取快照"), []
            data = json.dumps(rows, separators=(",", ":"), allow_nan=False).encode()
            if len(data) > _LIMIT:
                return _report("unavailable", "本机记录超出隔离检查上限，仅读取快照"), []
            key = (install, hashlib.sha256(data).digest())
            if key == _cache.get("key") and time.monotonic() < _cache["expires"]:
                return deepcopy(_cache["value"])
            try:
                value = _probe(install, data, rows)
            except (OSError, ValueError, KeyError, IndexError, OverflowError, TypeError, AttributeError, RuntimeError,
                    subprocess.SubprocessError):
                # Debounce a hung or incompatible release. Never use stale costs from a previous build.
                value = _report("unavailable", "隔离检查未完成，已保留本机快照，未调用生产服务"), []
            ttl = 60 if value[0]["status"] == "ready" else 5
            _cache.update(key=key, expires=time.monotonic() + ttl, value=deepcopy(value))
            return value
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
        return _report("unavailable", "本机安装路径或版本无法核实，仅读取快照"), []
