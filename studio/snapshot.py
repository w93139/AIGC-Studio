"""Read a local Qijing v2 snapshot. Never create a Store, writable handle or lock DB."""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import stat
from collections import Counter
from contextlib import closing
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path


DEFAULT_DB = Path.home() / "Library/Application Support/QijingPersonal/v2/canvas.sqlite"
MODELS = {
    "GPT-Image-2.5 Flare", "GPT-Image-2.5 Sunburst",
    "GPT-Image-2.6 Flare", "GPT-Image-2.6 Sunburst",
    "HappyWan", "Seedance 2.5", "Seedance 2.5 超分1080p", "Seedance 2.0", "Seedance 2.0 fast",
}
BASE = {"face", "character", "turnaround", "scene", "prop", "effect"}
TYPES = BASE | {"storyboard", "expression", "scene_view"}
PHASES = {
    "planned": "已计划，尚未提交", "submitting": "提交回执待核对",
    "pending": "等待原任务结果", "saving": "结果待保存", "failed": "失败，待核对预留",
    "retired": "已停用", "unknown": "结果未知，需核对原任务", "done": "",
}
SENSITIVE = re.compile(
    r"(?:[a-z]+://|www\.|/Users/|/home/|[\w.+-]+@[\w.-]+|\bBearer\b|"
    r"(?:api[_-]?key|token|cookie|authorization|password|密钥|口令|账号)\s*[:=：]|"
    r"sk-[\w-]{10,}|[A-Za-z0-9_-]{36,}|(?<!\d)1[3-9]\d{9}(?!\d))", re.I
)


def _digest(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]


def _label(value, default):
    if not isinstance(value, str) or not value.strip():
        return default
    if SENSITIVE.search(value) or not value.isprintable():
        return "已隐藏"
    return value.strip()[:100]


def _key(value):
    if not isinstance(value, str) or not value:
        raise ValueError("缺少编号")
    if not re.fullmatch(r"[\w-]{1,80}", value) or SENSITIVE.search(value):
        return "id-" + _digest(value)
    return value


def _amount(value):
    if type(value) in (int, float) and math.isfinite(value) and value >= 0:
        return value
    return None


def _sum(values):
    # Sequential addition agrees with v2's JS reduce, including floating point rounding.
    total = 0.0
    for value in values:
        if value is None:
            return None
        total += value
    return _amount(total)


def _display(value):
    # Number(n.toFixed(4)) rounds exact ties away from zero.
    if value is None:
        return None
    try:
        return float(Decimal(value).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return None


def _credits(run, jobs):
    """Mirror generate.mjs budgetUsage and keep actual receipts distinct from estimates."""
    budget = _amount(run.get("budget"))
    total = _amount((run.get("usage") or {}).get("totalCredits"))
    initial = _amount(run.get("initial"))
    delta = None if None in (total, initial) else total - initial
    estimated = _sum(j["estimated"] for j in jobs if j["phase"] == "done")
    reserved = _sum(j["reserve"] for j in jobs if j["phase"] not in ("done", "retired"))
    spent = None if None in (delta, estimated) else max(0, delta, estimated)
    available = None if None in (budget, spent, reserved) else budget - spent - reserved
    amounts = dict(budget=budget, total=total, sinceOpen=delta, settled=estimated,
                   spent=spent, reserved=reserved, available=available)
    return {k: _display(v) for k, v in amounts.items()}


def _jobs(raw, plan, mode):
    # Node IDs, media URLs, prompts, receipts and reviewer text stay behind this boundary.
    nodes, keys = {}, {}
    for src in raw:
        key = _key(src["key"])
        node = src.get("nodeId")
        if key in keys or (node and node in nodes):
            raise ValueError("重复编号")
        keys[key] = src
        if node:
            nodes[node] = key
    parents = {_key(j["revisionOf"]) for j in raw
               if j.get("revisionOf") and j.get("phase") not in ("failed", "retired")}
    by_key = {}
    for key, src in keys.items():
        phase = src.get("phase")
        phase = phase if phase in PHASES else "unknown"
        kind = src.get("kind")
        asset = src.get("assetType")
        model = (src.get("spec") or {}).get("model")
        review = src.get("review") or {}
        choice = src.get("userDecision") or {}
        verdict, decision = review.get("decision"), choice.get("decision")
        reasons = [PHASES[phase]] if phase != "done" else []
        if kind not in ("image", "video") or (asset and asset not in TYPES):
            reasons.append("素材类型未知")
        if phase == "done":
            if not src.get("outputHash"):
                reasons.append("缺少产物校验记录")
            if verdict != "pass":
                reasons.append("需返修" if verdict == "revise" else "待画面审核")
        requires_choice = plan and (asset in BASE or (
            kind == "video" and plan.get("pilotShot") and src.get("shotId") == plan["pilotShot"]))
        if decision in ("reject", "superseded"):
            reasons.append("用户已否决" if decision == "reject" else "已被其他版本替代")
        elif decision == "approve" and not (
            choice.get("outputHash") and choice.get("outputHash") == src.get("outputHash")
            and review.get("reviewId") and choice.get("reviewId") == review.get("reviewId")
            and verdict == "pass"
        ):
            reasons.append("选版与当前审核或产物不匹配")
        elif requires_choice and phase == "done" and decision != "approve":
            reasons.append("等待用户选版")
        if mode == "unknown" or (mode == "production" and not (plan.get("shots") and plan.get("assets"))):
            reasons.append("模式或制作计划信息不完整")
        if key in parents:
            reasons.append("已有返工版本")
        original = _key(src["revisionOf"]) if src.get("revisionOf") else None
        if original:
            parent = keys.get(original)
            if not parent or original == key or any(parent.get(k) != src.get(k)
                                                    for k in ("assetId", "assetType", "shotId", "kind")):
                reasons.append("原版缺失或返工归属不符")
        refs = [nodes.get(node, "（未匹配引用）") for node in src.get("refs", [])]
        by_key[key] = {
            "key": key, "kind": kind if kind in ("image", "video") else "unknown",
            "label": _label(src.get("label"), key), "phase": phase,
            "model": model if model in MODELS else None,
            "assetType": asset if asset in TYPES else None,
            "assetId": _key(src["assetId"]) if src.get("assetId") else None,
            "shotId": _key(src["shotId"]) if src.get("shotId") else None,
            "review": verdict if verdict in ("pass", "revise") else None,
            "decision": decision if decision in ("approve", "reject", "superseded") else None,
            "revisionOf": original, "refs": refs, "reasons": reasons,
            "active": key not in parents and phase != "retired" and decision != "superseded",
            "estimated": _amount(src.get("estimated")), "reserve": _amount(src.get("reserve")),
        }
    return by_key


def _requirements(plan):
    assets = {_key(a["id"]): a for a in plan.get("assets", [])}
    shots = {_key(s["id"]): [_key(i) for i in s["needs"]] for s in plan.get("shots", [])}
    # Across shots, a shared face can appear in several costumes.
    frequency = Counter(face for ids in shots.values() for face in {
        assets[i].get("faceId") for i in ids if i in assets and assets[i].get("faceId")})
    def role(i):
        asset = assets.get(i, {})
        t = asset.get("type")
        if t == "character" and (asset.get("multiAngle") or frequency[asset.get("faceId")] > 1):
            return "turnaround"
        return t if t in BASE else None
    return {s: [(i, role(i)) for i in ids] for s, ids in shots.items()}


def _matches(job, need):
    asset_id, role = need
    variants = {"character": {"character", "turnaround"}, "scene": {"scene", "scene_view"}}
    return role and job.get("assetId") == asset_id and job.get("assetType") in variants.get(role, {role})


def _dependencies(by_key, shots, plan):
    # Resolve exact versions, not same-label alternatives. Cycles or broken links fail closed.
    assets = {_key(a["id"]): a for a in plan.get("assets", [])}
    visiting = set()
    def check(key):
        job = by_key[key]
        if "usable" in job:
            return job["usable"]
        if key in visiting:
            return False
        visiting.add(key)
        reasons = job["reasons"]
        refs = [by_key.get(ref, {}) for ref in job["refs"]]
        for ref in job["refs"]:
            if ref not in by_key:
                reasons.append("引用未能匹配本机版本")
            elif not check(ref):
                reasons.append(f"上游 {ref} 未就绪")
        if plan:
            shot = job["shotId"]
            asset_id = job["assetId"]
            if any(ref.get("kind") != "image" or not ref.get("assetType") for ref in refs):
                reasons.append("正式引用中有未分类或非图片素材")
            if job["kind"] == "video":
                if shot not in shots or not refs or refs[0].get("assetType") != "storyboard" or refs[0].get("shotId") != shot:
                    reasons.append("首张引用缺少本镜分镜")
            elif job["assetType"] == "storyboard":
                if shot not in shots:
                    reasons.append("分镜未匹配计划镜号")
                for need in shots.get(shot, []):
                    if not any(_matches(r, need) for r in refs):
                        reasons.append(f"分镜未绑定所需版本 {need[0]}")
            elif job["assetType"] == "face":
                if refs or not any(a.get("faceId") and _key(a["faceId"]) == asset_id for a in assets.values()):
                    reasons.append("定脸与计划不匹配")
            else:
                role = job["assetType"]
                family = {"turnaround": "character", "expression": "character", "scene_view": "scene"}.get(role, role)
                asset = assets.get(asset_id, {})
                if not role or asset.get("type") != family:
                    reasons.append("资产与计划不匹配")
                base = {"character": {"face"}, "turnaround": {"character"},
                        "expression": {"character", "turnaround"}, "scene_view": {"scene"}}.get(role)
                if base:
                    need = asset.get("faceId") if role == "character" else asset_id
                    if not need or len(refs) != 1 or refs[0].get("assetType") not in base or refs[0].get("assetId") != _key(need):
                        reasons.append("缺少对应的基准参考图")
                elif refs:
                    reasons.append("基准资产引用关系不符")
        visiting.remove(key)
        job["usable"] = not reasons
        return job["usable"]
    for key in by_key:
        check(key)


def _episode(by_key, shots, pilot):
    groups, grouped = [], set()
    for shot, needs in shots.items():
        # Include planned alternatives plus the actual transitive references.
        related = {key for key, j in by_key.items()
                   if j["shotId"] == shot or any(_matches(j, n) for n in needs)}
        todo = list(related)
        while todo:
            for ref in by_key[todo.pop()]["refs"]:
                if ref in by_key and ref not in related:
                    related.add(ref)
                    todo.append(ref)
        selected = [j for k, j in by_key.items() if k in related]
        grouped.update(related)
        reasons = [f"缺少可用资产 {n[0]}" for n in needs
                   if not any(j["usable"] and _matches(j, n) for j in selected)]
        if pilot and pilot != shot and not any(j["shotId"] == pilot and j["kind"] == "video" and j["usable"]
                                               for j in by_key.values()):
            reasons.append(f"样片 {pilot} 待审核或选版")
        if not any(j["shotId"] == shot and j["assetType"] == "storyboard" and j["usable"] for j in selected):
            reasons.append("本镜分镜尚未就绪")
        if not any(j["shotId"] == shot and j["kind"] == "video" and j["usable"] for j in selected):
            reasons.append("本镜视频尚未就绪")
        groups.append(dict(id=shot, title=shot, needs=[n[0] for n in needs], reasons=reasons,
                           jobs=[j["key"] for j in selected]))
    rest = [key for key in by_key if key not in grouped]
    if rest or not groups:
        groups.append(dict(id="@unassigned", title="未标镜号", needs=[], reasons=["无对应镜号，保留原始版本关系"], jobs=rest))
    return {"id": "unassigned", "title": "未标剧集", "shots": groups}


def _project(identity, raw):
    if not isinstance(identity, str) or not identity or raw.get("id") != identity or not isinstance(raw.get("jobs"), list):
        raise ValueError("记录格式不匹配")
    mode = raw.get("workflowMode", "legacy")
    if mode not in ("legacy", "production", "explore"):
        mode = "unknown"
    plan = (raw.get("plan") or {}) if mode == "production" else {}
    shots = _requirements(plan)
    pilot = _key(plan["pilotShot"]) if plan.get("pilotShot") else None
    by_key = _jobs(raw["jobs"], plan, mode)
    _dependencies(by_key, shots, plan)
    jobs = list(by_key.values())
    updated = raw.get("updated")
    state = raw.get("state")
    return {
        "id": "qj-" + _digest(identity), "title": _label(raw.get("title"), "未命名任务"),
        "mode": mode, "source": "qijing", "pilotShot": pilot,
        "updated": updated if isinstance(updated, str) and re.fullmatch(r"[0-9TZ:.+-]{10,35}", updated) else None,
        "state": state if state in ("creating", "opening", "open") else "unknown",
        "jobs": jobs, "episodes": [_episode(by_key, shots, pilot)], **_credits(raw, jobs),
    }


def _stamp(path):
    # immutable=1 cannot follow in-flight WAL commits or recover a hot journal.
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise BlockingIOError
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def read(path=None):
    """Return allowlisted presentation data only. Errors never expose paths or raw rows."""
    path = Path(path or DEFAULT_DB).absolute()
    projects, skipped = [], 0
    try:
        before = _stamp(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA temp_store=MEMORY")
            if db.execute("SELECT type FROM sqlite_master WHERE name='runs'").fetchone() != ("table",):
                raise sqlite3.DatabaseError
            if db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                raise sqlite3.DatabaseError
            for identity, data in db.execute("SELECT id, data FROM runs ORDER BY seq DESC"):
                try:
                    projects.append(_project(identity, json.loads(data)))
                except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
                    skipped += 1
        if before != _stamp(path):
            raise BlockingIOError
    except FileNotFoundError:
        return {"status": "未找到本机奇镜记录", "projects": []}
    except BlockingIOError:
        return {"status": "检测到日志或快照变化，暂不读取，请稍后刷新", "projects": []}
    except (sqlite3.Error, OSError):
        return {"status": "奇镜快照不可读或格式不兼容", "projects": []}
    message = f"本机只读快照 · {len(projects)} 个任务 · 未查询云端"
    if skipped:
        message += f" · 跳过 {skipped} 条异常记录"
    return {"status": message, "projects": projects}
