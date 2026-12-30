"""Local rehearsal questions. Read the normalized sheet without changing approval evidence."""
from __future__ import annotations

from decimal import Decimal
import re

from . import performance


def _window(item, duration):
    start, end = item.get("start"), item.get("end")
    if (start is not None and end is not None and 0 <= start < end
            and (duration is None or end <= duration)):
        return Decimal(str(start)), Decimal(str(end))
    return None


def _span(start, end):
    return f"{start.normalize():f}–{end.normalize():f} 秒"


def _speech(row):
    """Only a dialogue take has to coincide with a line. Timbre samples do not."""
    duration = row.get("seconds")
    lines = row.get("lines", [])
    for ref in row.get("media", []):
        if ref["kind"] != "audio" or ref["role"] != "speech":
            continue
        owner, channel = performance._source(ref.get("owner", "").strip())
        take = _window(ref, duration)
        if not owner or not take:
            continue
        matching = []
        for number, line in enumerate(lines, 1):
            name, label = performance._source(line["speaker"].strip())
            kind = line.get("kind", "on")
            if not name and kind != "narration":
                break
            if not (name == owner or (owner == "旁白" and kind == "narration")):
                continue
            if channel and channel != kind:
                continue
            cue = _window(line, duration)
            if (not cue or not line["dialogue"].strip() or (label and label != kind)
                    or (take[0] < cue[1] and cue[0] < take[1])):
                break
            matching.append((number, cue))
        else:
            if matching:
                n, cue = min(matching, key=lambda x: max(take[0] - x[1][1], x[1][0] - take[1]))
                yield "speech_window", (f"「{owner}」的对白音频 {ref['key']} 排在 {_span(*take)}，"
                                        f"最近的第 {n} 句在 {_span(*cue)}。请核对说话人和声音落点。")


def _sources(row):
    for ref in row.get("media", []):
        if ref["kind"] != "video" or ref["role"] != "source" or ref.get("offset") is None:
            continue
        duration = row.get("seconds")
        use = _window(ref, duration)
        if ref.get("start") is None and ref.get("end") is None and duration:
            use = Decimal(0), Decimal(str(duration))
        if use:
            start = Decimal(str(ref["offset"]))
            yield ref["key"], (start, start + (use[1] - use[0]))


def _cuts(previous, row):
    before = dict(_sources(previous))
    for key, (start, end) in _sources(row):
        if key not in before:
            continue
        a, b = before[key]
        if start == b:
            continue
        if start < a:
            code, change = "source_jump", "入点回跳"
        elif start < b:
            code, change = "source_overlap", "重复取用 " + _span(start, min(b, end))
        else:
            code, change = "source_gap", "跳过 " + _span(b, start)
        yield code, (f"源片「{key}」按原速估算，{previous['id']} 取 {_span(a, b)}，"
                     f"本镜取 {_span(start, end)}。{change}，请核对是否有意。")


_ROLES = {"subject": "角色", "look": "造型", "prop": "道具"}


def _anchors(row):
    anchors = {}
    for ref in row.get("refs", []):
        owner = ref.get("owner", "")
        if ref["role"] in _ROLES and len(owner) >= 2:
            anchors.setdefault((owner, ref["role"]), set()).add(ref["key"])
    return anchors


def _omissions(previous, row, following):
    # A name in the dialogue, soundtrack or intention alone does not place it in frame.
    picture = "\n".join(row.get(k, "") for k in ("entry", "action", "exit"))
    picture = re.sub(r'「[^」]*」|“[^”]*”|"[^"]*"|『[^』]*』', "", picture)
    anchors = _anchors(following)
    for (owner, role), keys in _anchors(previous).items():
        if len(keys) != 1 or keys != anchors.get((owner, role)):
            continue
        key = next(iter(keys))
        if any(r["key"] == key or r.get("owner") == owner for r in row.get("refs", [])):
            continue
        if re.search(r"(?<![A-Za-z0-9_])" + re.escape(owner) + r"(?![A-Za-z0-9_])", picture):
            yield "anchor_gap", (f"{previous['id']} 和 {following['id']} 都用 {key} 作「{owner}」的"
                                 f"{_ROLES[role]}参考。本镜画面提到「{owner}」，请核对是否也需引用。")


def _same_scene(left, right):
    return (left and right and right.get("join") != "separate"
            and left.get("scene") and left["scene"] == right.get("scene"))


def notes(plan, sid):
    """Return advisory notes for this shot only. No scoring, rewrites or new blockers."""
    sheet = plan["sheet"]
    rows = sheet["rows"]
    pos = next((i for i, row in enumerate(rows) if row["id"] == sid), None)
    if pos is None or sheet.get("goal", plan.get("workflow")) == "image":
        return []
    row = rows[pos]
    previous = rows[pos - 1] if pos else None
    following = rows[pos + 1] if pos + 1 < len(rows) else None
    checks = list(_speech(row))
    sources = []
    for ref in row.get("media", []):
        if ref["role"] not in ("source","speech"):
            continue
        span = _window(ref,row["seconds"])
        if ref.get("start") is None and ref.get("end") is None and row.get("seconds"):
            span = (Decimal(0),Decimal(str(row["seconds"])))
        if span:
            sources.append((ref["role"],span))
    if any(role=="source" and any(other=="speech" and c<b and a<d for other,(c,d) in sources)
           for role,(a,b) in sources):
        checks.append(("mixed_speech","源片与已录对白的取用时间重叠。如果源片也带人声，请核对需要保留哪一轨。"))
    if previous:
        checks.extend(_cuts(previous, row))
        # Cross-cutting can return to the previous state of this location.
        # Do not assert continuity across a scene break or an unnamed place.
        if row.get("scene") and row.get("scene") != previous.get("scene"):
            prior=next((r for r in reversed(rows[:pos-1]) if r.get("scene")==row["scene"]),None)
            if prior and prior.get("exit") and prior["exit"]!=row.get("entry"):
                checks.append(("return_scene", f"回到「{row['scene']}」。上次在 {prior['id']} 落幅为「{prior['exit']}」。"
                               "若是平行剪辑，请对照本镜起幅，核对人物位置、持物和动作进度。"))
    if _same_scene(previous, row):
        if _same_scene(row, following):
            checks.extend(_omissions(previous, row, following))
        fields = ("action", "scale", "camera", "intent", "entry", "exit", "sound", "lines", "speaker",
                  "dialogue", "listener", "refs", "media")
        if (all(row.get(k) for k in ("action", "scale", "camera"))
                and all(row.get(k) == previous.get(k) for k in fields)):
            checks.append(("same_beat", f"本镜和 {previous['id']} 的画面、机位与声音描述相同。"
                           "若省去一镜，观众会错过什么？请核对停顿、线索或并镜的可能。"))
    return [dict(code=code, shot=sid, field="frame" if code in ("same_beat","return_scene") else "refs", message=message)
            for code, message in checks]
