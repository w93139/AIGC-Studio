"""Shot-relative reference windows and local media ordering. All identifiers are inert."""
from __future__ import annotations

from decimal import Decimal
import re
import unicodedata

from . import performance

KINDS = {"image": "图片", "video": "视频", "audio": "音频"}
ROLES = {"video": {"camera": "运镜", "motion": "动作轨迹", "acting": "表演", "rhythm": "剪辑节奏", "source": "源片"},
         "audio": {"voice": "音色", "speech": "对白", "sound": "音效", "rhythm": "节奏"}}
TOKEN = re.compile(r"@(?:图(?:片)?|视频|音频|image|video|audio)[\s_-]*\d+", re.I)


def manual(text):
    return TOKEN.search(unicodedata.normalize("NFKC", text))


def verifiable(item):
    return (item["phase"]=="done" and item.get("artifactKnown") is not False and
            not item.get("needsWriteBack") and item.get("progress","done")=="done")


def timing(ref, still=False):
    terms = []
    if ref.get("owner"):
        terms.append("对应" + ref["owner"])
    if not still:
        a, b = ref.get("start"), ref.get("end")
        if a is not None or b is not None:
            terms.append(f"镜内 {a if a is not None else '待定'}–{b if b is not None else '待定'} 秒")
        if ref.get("offset") is not None:
            terms.append(f"原件从 {ref['offset']} 秒起")
    return terms


def check(row, jobs, issue, source, still):
    """Unavailable references can be kept on a draft, never silently deleted or reassigned."""
    for ref in (*row["refs"], *(() if still else row.get("media", []))):
        kind, role, key = ref.get("kind", "image"), ref["role"], ref["key"]
        item = jobs.get(key)
        if kind != "image":
            if not item or item["kind"] != kind:
                issue(row, "media_missing", f"{key} 没有对应的{KINDS[kind]}版本。")
                continue
            source(key)
            if not item.get("usable") or not item.get("active", True) or not verifiable(item):
                issue(row, "media_wait", f"「{item['label']}」仍待核对，请先检查原件、审核和依赖。")
            if not ref["extract"] or not ref["ignore"]:
                issue(row, "media_usage", f"请说明「{item['label']}」提取什么、忽略什么。没有例外可填“无”。")
            if kind == "audio" and role in ("voice","speech"):
                who = ref["owner"]
                speakers = {performance._source(c["speaker"].strip())[0] for c in row.get("lines") or [row]
                            if c.get("dialogue") and c["speaker"].strip()}
                if not who:
                    issue(row, "voice_owner", "请指明这段声音属于谁，旁白也请单独标明。")
                elif speakers and performance._source(who)[0] not in speakers and not (who == "旁白" and any(c["kind"] == "narration" for c in row.get("lines", []))):
                    issue(row, "voice_check", f"声音对应的「{who}」与本镜已填说话人不一致，请核对。", level="warning")
        if still:
            continue
        a, b = ref.get("start"), ref.get("end")
        if a is not None or b is not None:
            if a is None or b is None or not a < b or (row["seconds"] is not None and b > row["seconds"]):
                issue(row, "ref_window", f"{key} 请按本镜时长核对起止时间，或将两项都留空。")
                continue
            if (role == "start" and a != 0) or (role == "end" and b != row["seconds"]):
                issue(row, "frame_window", f"{key} 首帧应覆盖镜头起点，尾帧应覆盖终点。")
        if ref.get("offset") is not None:
            length = item.get("sourceSeconds") if item else None
            if length is None:
                issue(row, "source_unknown", f"{key} 未登记原件时长，请回看原片或试听核对截取范围。", level="warning")
            else:
                span = Decimal(str(b)) - Decimal(str(a)) if b is not None else Decimal(str(row["seconds"] or 0))
                offset = Decimal(str(ref["offset"]))
                if offset >= Decimal(str(length)):
                    issue(row, "source_duration", f"{key} 原件入点应小于原件时长 {length} 秒，请重新定位。")
                elif role in ("source","speech","sound") and offset + span > Decimal(str(length)):
                    issue(row, "source_duration", f"{key} 按原速截取会超出原件的 {length} 秒，请调整入点或镜内时窗。")
                elif role!="voice" and offset + span > Decimal(str(length)):
                    issue(row, "source_review", f"{key} 原件剩余时长短于本镜参考范围。若要原速截取，请核对入点。", level="warning")
        elif role in ("source","speech") and item.get("sourceSeconds"):
            length=Decimal(str(b))-Decimal(str(a)) if b is not None else Decimal(str(row["seconds"] or 0))
            if length > Decimal(str(item["sourceSeconds"])):
                issue(row, "source_speed", f"{key} 镜内使用时间超过原件时长，请核对变速或重复取用的安排。",level="warning")


def arrange(clip, rows, still=False):
    """Number audio/video independently in order of first use. Source IDs stay stable."""
    positions = {"video": {}, "audio": {}}
    for span in clip["spans"]:
        row = rows[span["shot"]]
        details = {ref["key"]:ref for ref in row["refs"]}
        for image in span["refs"]:
            for key in (("owner",) if still else ("owner","start","end")):
                if key in details.get(image["key"], {}):
                    image[key] = details[image["key"]][key]
        for ref in (() if still else row.get("media", [])):
            mapping = positions[ref["kind"]]
            index = mapping.setdefault(ref["key"],len(mapping) + 1)
            span.setdefault("media", []).append(dict(ref,index=index))
    if any(positions.values()):
        clip["mediaOrder"] = {k:list(mapping) for k,mapping in positions.items()}


def continuity(clips, issues):
    """Different roles may have different anchors. Only compare named anchors in the same role."""
    previous = {}
    for clip in clips:
        for span in clip["spans"]:
            for ref in (*span["refs"], *span.get("media", [])):
                who = ref.get("owner")
                if not who or ref["role"] not in ("voice", "subject", "look", "prop", "place"):
                    continue
                identity = (who, ref["role"])
                sid = span["shot"]
                last = previous.get(identity)
                if last and last[0] != ref["key"]:
                    issues.append(dict(shot=sid, field="refs", code="anchor_change", level="warning",
                                       message=f"{who} 的同类参考由 {last[1]} 的 {last[0]} 换为 {ref['key']}，请核对是否有意变化。"))
                previous[identity] = (ref["key"], sid)


def _number(value):
    return int(value) if value == int(value) else float(value)


def _coverage(intervals, duration):
    ranges, gaps = [], []
    for a, b in sorted(intervals):
        if ranges and a <= ranges[-1][1]:
            ranges[-1][1] = max(ranges[-1][1],b)
        else:
            ranges.append([a,b])
    last, total = Decimal(0), Decimal(0)
    for a,b in ranges:
        if a>last:
            gaps.append([_number(last),_number(a)])
        total += b-a
        last = b
    if last<duration:
        gaps.append([_number(last),_number(duration)])
    return dict(seconds=_number(total),gaps=gaps)


def track_map(clip, jobs):
    """Local alignment only. A style or timbre sample does not fill a footage or speech gap."""
    if not clip.get("mediaOrder"):
        return None
    rows, missing = [], []
    total = Decimal(str(clip["seconds"])) if clip["seconds"] is not None else None
    intervals = {"speech":[], "source":[]}
    for span in clip["spans"]:
        sid=span["shot"]
        for ref in span.get("media",[]):
            key, kind, role = ref["key"],ref["kind"],ref["role"]
            detail = dict(shot=sid,kind=kind,key=key,index=ref["index"],role=role,label=ROLES[kind][role],
                          owner=ref["owner"],sourceIn=ref["offset"],sourceOut=None,
                          draftOnly=role not in intervals,valid=False)
            rows.append(detail)
            a,b=ref.get("start"),ref.get("end")
            if span["start"] is None or span["end"] is None or (a is None)!=(b is None):
                missing.append(sid)
                continue
            origin=Decimal(str(span["start"]))
            length=Decimal(str(span["end"]))-origin
            lo,hi=(Decimal(0),length) if a is None else (Decimal(str(a)),Decimal(str(b)))
            if not 0<=lo<hi<=length:
                missing.append(sid)
                continue
            start,end=origin+lo,origin+hi
            detail.update(start=_number(lo),end=_number(hi),clipIn=_number(start),clipOut=_number(end),valid=True)
            if role in intervals:
                intervals[role].append((start,end))
            if role in ("source","speech","sound") and ref["offset"] is not None:
                out=Decimal(str(ref["offset"]))+(hi-lo)
                detail["sourceOut"]=_number(out)
                original=jobs.get(key,{}).get("sourceSeconds")
                detail["fits"]=None if original is None else out<=Decimal(str(original))
    coverage={} if total is None or missing else {k:_coverage(v,total) for k,v in intervals.items() if v}
    return dict(rows=rows, coverage=coverage, unresolved=list(dict.fromkeys(missing)),
                notice="只统计标为源片或对白的取用时间。同类重叠只计一次，空白可以留给新画面、停顿或环境声。音色和动作参考不计入时长。")
