"""Read-only comparison of saved shot sheets, in chronological order.

Only the authored sheet is historical. Segment layout is recomputed with today's
local planner, without fetching current assets, specialty packs or review notes.
"""
from __future__ import annotations

from . import bindings, directing, performance, sequence


_SETTINGS = {"goal": "交付物", "brief": "创作要求", "ratio": "画幅",
             "limit": "片段上限", "targetSeconds": "目标全长"}
_CHOICES = {
    "goal": directing.GOALS,
    "join": {"cut": "切镜 · 可合段", "continue": "延续动作", "tail": "接上一段尾帧", "separate": "独立起段"},
    "priority": {"normal": "主要问题", "must": "硬性要求", "minor": "细节优化"},
    "decision": {"none": "待决定", "adopt": "采纳返修", "skip": "不采纳"},
}
_RESULTS = {"pending": "待检查", "pass": "符合", "revise": "需调整", "skip": "不适用"}
_LISTS = {"lines", "checks", "refs", "media"}
_ABSENT = "该版无此镜"
_NOTICE = ("只比较本地保存的分镜。片段和时窗按当前规则重算。单变量按整集原始字段判断，"
           "不证明因果。实际素材、表演与交付结果仍需核验。")


def _time(value):
    if value is None:
        return "未定"
    return str(int(value)) if value == int(value) else str(value)


def _window(item):
    if item["start"] is None and item["end"] is None:
        return "时窗未定"
    return f'{_time(item["start"])}–{_time(item["end"])} 秒'


def _text(value, empty="未填写"):
    # Keep a literal "未填写" distinguishable from an absent value.
    return f"原文　{value}" if value == empty else (value or empty)


def _render(key, value):
    if value is None or value == "" or value == []:
        return "未填写"
    if key in _CHOICES:
        return _CHOICES[key][value]
    if key in (*directing.TIMES, "limit", "targetSeconds"):
        return _time(value) + " 秒"
    if key == "pace":
        return sequence.PACES[value]
    if key in ("refs","media"):
        # This is the shot's authored order. @ numbers belong to the whole clip.
        return "\n\n".join(
            f'{n}　{r["key"]} · {bindings.ROLES.get(r.get("kind"),directing.ROLES)[r["role"]]}\n'
            + (" · ".join(bindings.timing(r))+"\n" if bindings.timing(r) else "")
            + f'提取　{_text(r["extract"])}\n忽略　{_text(r["ignore"])}'
            for n, r in enumerate(value, 1))
    if key == "lines":
        return "\n\n".join(
            f'第 {n} 句 · {performance.KINDS[r["kind"]]} · {_text(r["speaker"], "未署名")}'
            + (" · "+sequence.PACES[r["pace"]] if r.get("pace") else "") + "\n"
            f'镜内 {_window(r)}\n台词　「{r["dialogue"]}」\n听者反应　{_text(r["listener"])}'
            for n, r in enumerate(value, 1))
    if key == "checks":
        return "\n\n".join(f'{r["id"]} · {_RESULTS[r["result"]]}\n依据　{_text(r["note"])}'
                          for r in value)
    return _text(value)


def _single(key, a, b):
    """A replacement, reorder, addition or removal is never a one-field edit."""
    if key not in _LISTS:
        return True
    if not a or not b or len(a) != len(b):
        return False
    identity = {"refs": "key", "media": "key", "checks": "id"}.get(key)
    if identity and any(x[identity] != y[identity] for x, y in zip(a, b)):
        return False
    return sum(x.get(k) != y.get(k) for x, y in zip(a, b) for k in x.keys() | y.keys()) == 1


def _fields(a, b, labels):
    changes = []
    single = True
    for key, label in labels.items():
        default = [] if key in _LISTS else "normal" if key == "pace" else None
        old = a.get(key, default)
        new = b.get(key, default)
        if old == new or (old in (None, "") and new in (None, "")):
            continue
        single = single and _single(key, old, new)
        before = _render(key, old) if a else _ABSENT
        after = _render(key, new) if b else _ABSENT
        changes.append(dict(key=key, label=label, before=before, after=after))
    return changes, single


def _layout(sheet, shot):
    """Keep segment-local numbers separate from each shot's own time windows."""
    still = sheet["goal"] == "image"
    rows = {r["id"]: r for r in sheet["rows"]}
    planner = directing._image_plan if still else sequence.plan
    arrangement = planner(sheet["rows"], sheet["limit"])
    clips = {c["id"]: c for c in arrangement["clips"]}
    result = {}
    for cid, clip in clips.items():
        if shot is not None and shot not in clip["shots"]:
            continue
        members = "、".join(clip["shots"])
        source = clip["dependsOn"]
        tail = f'接 {source[0]} 的 {clips[source[0]]["shots"][-1]} 尾帧' if source else "未接尾帧"
        bindings.arrange(clip, rows, still)
        order = " → ".join([*(f'@图片{r["index"]} {r["key"]}' for r in clip["refs"]),
                            *(f'@{bindings.KINDS[kind]}{i} {key}' for kind, keys in clip.get("mediaOrder",{}).items()
                              for i,key in enumerate(keys,1))])
        for span in clip["spans"]:
            sid = span["shot"]
            if shot is not None and sid != shot:
                continue
            # Avoid duplicating a very long full-clip manifest for every shot.
            full = shot is not None or sid == clip["shots"][0]
            roster = members if full or len(members) <= 500 else f'共 {len(clip["shots"])} 镜'
            parts = [f'{cid} · {roster}']
            if not still:
                parts.append("段内 " + _window(span) + " · " + tail)
            if full or len(order) <= 1000:
                parts.append("参考顺序　" + (order or "未引用"))
            else:
                parts.append(f'参考顺序　共 {len(clip["refs"])} 张，详见段首 {clip["shots"][0]}')
            if clip["refs"] and len(clip["shots"]) > 1:
                local = " → ".join(f'@图片{r["index"]} {r["key"]}' for r in span["refs"])
                parts.append("本镜引用　" + (local or "未引用"))
            if not still and rows[sid].get("lines"):
                parts.append("镜内对白　" + "、".join(
                    f'第 {n} 句 {_window(r)}' for n, r in enumerate(rows[sid]["lines"], 1)))
            result[sid] = "\n".join(parts)
    return result


def _report(older, newer, shot, base):
    before, after = (directing.sheet_clean(v["sheet"]) for v in (older, newer))
    a, b = ({r["id"]:r for r in s["rows"]} for s in (before, after))
    order = list(dict.fromkeys([*b, *a]))
    if shot is not None:
        directing.need(isinstance(shot, str) and shot in order and shot.isprintable(), "版本中找不到指定镜号")
    settings, simple = _fields(before, after, _SETTINGS)
    count = len(settings)
    old_pos, new_pos = ({sid: i for i, sid in enumerate(rows, 1)} for rows in (a, b))
    reordered = [k for k in a if k in b] != [k for k in b if k in a]
    simple = simple and list(a) == list(b)
    left, right = _layout(before, shot), _layout(after, shot)
    rows, effects = [], []
    for sid in order:
        fields, plain = _fields(a.get(sid, {}), b.get(sid, {}), directing.LABELS)
        simple = simple and plain
        if sid not in a or sid not in b or (reordered and old_pos[sid] != new_pos[sid]):
            fields.insert(0, dict(key="position", label="镜序",
                before=f'第 {old_pos[sid]} 镜' if sid in a else _ABSENT,
                after=f'第 {new_pos[sid]} 镜' if sid in b else _ABSENT))
        count += len(fields)
        if shot is not None and sid != shot:
            continue
        if fields:
            rows.append(dict(shot=sid, fields=fields))
        if left.get(sid) != right.get(sid):
            effects.append(dict(shot=sid, before=left.get(sid, _ABSENT), after=right.get(sid, _ABSENT)))
    return dict(fromVersion=older["n"], toVersion=newer["n"], shot=shot, settings=settings,
                rows=rows, effects=effects, singleVariable=simple and count == 1, notice=_NOTICE, base=base)


def _saved(plan):
    directing.need(isinstance(plan, dict) and type(plan.get("version")) is int and plan["version"] > 0
                   and plan.get("state") in ("draft", "confirmed", "stale", "revoked")
                   and isinstance(plan.get("savedAt"), str) and plan["savedAt"]
                   and isinstance(plan.get("revisions"), list) and isinstance(plan.get("sheet"), dict)
                   and all(isinstance(plan.get(k), str) and plan[k] for k in ("project", "episode", "base")),
                   "请先保存分镜，再对比两个不同的版本")
    version = plan["version"]
    saved = next((r for r in plan["revisions"] if isinstance(r, dict) and r.get("n") == version), None)
    sheet = plan["sheet"]
    directing.need(saved and saved.get("at") == plan["savedAt"] and type(saved.get("shots")) is int
                   and isinstance(sheet.get("rows"), list) and 0 < saved["shots"] <= len(sheet["rows"]),
                   "历史镜头清单不完整，请从本集历史重新读取")
    # Local adds append to the roster. A restore preview may carry subsequent
    # additions along with it. They did not belong to the saved revision.
    return dict(n=version, sheet={**sheet, "rows":sheet["rows"][:saved["shots"]]})


def compare(current, target, shot=None):
    """Compare two saved directing.build results. Before is the older target."""
    newer, older = _saved(current), _saved(target)
    directing.need(all(current[k] == target[k] for k in ("project", "episode")), "只能对比同项目、同剧集的版本")
    directing.need(older["n"] < newer["n"], "请选择早于当前底稿的版本")
    return _report(older, newer, shot, current["base"])


def preview(view, query):
    """Server/CLI entry. Resolve both immutable sheets from one projected workspace."""
    directing.need(isinstance(query, dict) and set(query) <= {"project", "episode", "version", "shot"}
                   and all(isinstance(query.get(k), str) and query[k] for k in ("project", "episode"))
                   and type(query.get("version")) is int, "请提供项目、剧集和历史版本号")
    pid, number = query["project"], query["version"]
    p = next((item for item in view["projects"] if item["id"] == pid), None)
    directing.need(p is not None, "找不到对应项目")
    episode = directing._episode(p, query)
    history = directing._history(p, episode)
    directing.need(0 < number < len(history), "请选择早于最新已保存底稿的版本")
    older, newer = history[number-1], history[-1]
    directing.need(older["n"] == number and newer["n"] == len(history), "分镜历史不完整，请核对版本")
    return _report(older, newer, query.get("shot"), directing._basis(p, episode, history))
