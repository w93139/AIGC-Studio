"""Shot-local dialogue windows. Estimates never edit text, move cues or assert lip sync."""
from __future__ import annotations

from fractions import Fraction
from math import ceil, isfinite
import re

from . import sequence


MAX_LINES = 64
KINDS = {"on": "画内对白", "off": "画外音", "thought": "心声", "narration": "旁白"}
_TEXT = {"speaker": (100, "说话人"), "dialogue": (1200, "台词"), "listener": (300, "听者反应")}
_KEYS = {*_TEXT, "kind", "start", "end", "pace"}
_SOURCES = {"画内": "on", "画内音": "on", "画内对白": "on", "画外": "off", "画外音": "off",
            "心声": "thought", "内心独白": "thought", "旁白": "narration"}
_RESERVED = {"画面", "动作", "台词", "对白", "说话人", "角色", "人物", "音效", "声音", "声效",
             "环境声", "背景音", "背景音乐", "音乐", "配乐", "歌词", "字幕", "字幕卡", "屏幕文字",
             "镜头", "提示", "注", "VO", "OS", "V.O.", "O.S.", "BGM", "SFX", "MUSIC", "SUBTITLE"}
_QUOTE = {"“": "”", "「": "」", "『": "』", '"': '"'}
_OPENERS = re.escape("".join(_QUOTE))
_MARKS = _OPENERS + re.escape("".join(_QUOTE.values()))
QUOTES = re.compile(f'[{_MARKS}]')
VOICE_START = re.compile(rf'[:：]\s*[{_OPENERS}]')
_TURN = re.compile(rf'([^:：\r\n{_MARKS}]{{1,100}})[:：]\s*([{_OPENERS}])')
_BETWEEN = re.compile(r"\s*[；;，,、+＋]?\s*")


def _seconds(value, *, duration=False):
    if value is None or value == "":
        return None
    if (type(value) not in (int, float) or not 0 <= value <= 86400 or not isfinite(value)
            or (duration and not value)):
        raise ValueError("请检查镜头和对白的秒数，时长须大于零，时点和动作秒数不能为负。")
    return value


def normalize(lines):
    """Accept unfinished drafts. Contradictory or incomplete cues are flagged in assess."""
    if not isinstance(lines, list) or len(lines) > MAX_LINES:
        raise ValueError(f"请按顺序提供本镜对白，每镜最多 {MAX_LINES} 句。")
    result = []
    for i, raw in enumerate(lines, 1):
        if not isinstance(raw, dict) or set(raw) - _KEYS:
            raise ValueError(f"第 {i} 句对白含未知字段，请核对数据版本。")
        kind = raw.get("kind", "on")
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError(f"请核对第 {i} 句的声音类型。")
        item = {}
        for key, (limit, label) in _TEXT.items():
            value = raw.get(key, "")
            if (not isinstance(value, str) or len(value) > limit
                    or any((ord(c) < 32 and (key == "speaker" or c not in "\r\n\t"))
                           or 0xd800 <= ord(c) <= 0xdfff for c in value)):
                raise ValueError(f"请核对第 {i} 句的{label}，最多 {limit} 字。")
            item[key] = value
        if sequence.pace(raw) != "normal":
            item["pace"] = raw["pace"]
        result.append(dict(**item, kind=kind, start=_seconds(raw.get("start")), end=_seconds(raw.get("end"))))
    return result


def _source(label):
    """Only explicit role labels carry a sound-source classification."""
    if label in _SOURCES:
        return label, _SOURCES[label]
    prefix, sep, name = label.partition("·")
    if sep and prefix in _SOURCES:
        return name.strip(), _SOURCES[prefix]
    marked = re.fullmatch(r"(.+?)(?:（([^()（）]+)）|\(([^()（）]+)\))", label)
    if marked and (tag := marked[2] or marked[3]) in _SOURCES:
        return marked[1].strip(), _SOURCES[tag]
    return label, None


def stage_label(label):
    """A caption or sound effect is not a character, even when followed by quoted text."""
    return re.split(r"[·（(]", label, maxsplit=1)[0].strip().upper() in _RESERVED


def _close(text, opener, start):
    stack = [_QUOTE[opener]]
    for pos in range(start, len(text)):
        c = text[pos]
        if c == stack[-1]:
            stack.pop()
            if not stack:
                return pos
        elif c in _QUOTE:
            stack.append(_QUOTE[c])
        elif c in _QUOTE.values():
            break
    return None


def propose(text):
    """Recognize a whole exchange, never a partial match that might discard other sounds."""
    if not isinstance(text, str) or len(text) > 40000:
        return []
    text = text.strip()
    pos, result = 0, []
    while pos < len(text):
        if result:
            pos = _BETWEEN.match(text, pos).end()
        match = _TURN.match(text, pos)
        if not match or len(result) >= MAX_LINES:
            return []
        name, kind = _source(match[1].strip())
        if (not re.fullmatch(r"[^\W\d_][\w·.-]{0,39}|[A-Z][a-z'-]+(?: [A-Z][a-z'-]+){1,2}", name)
                or stage_label(name) or (name in _SOURCES and name != "旁白")
                or name.endswith(("说", "问", "答", "道", "喊", "回应", "低语", "心想"))):
            return []
        end = _close(text, match[2], match.end())
        if end is None or not text[match.end():end].strip():
            return []
        result.append(dict(speaker=name, kind=kind or "on", dialogue=text[match.end():end]))
        pos = end + 1
    try:
        return normalize(result) if len(result) >= 2 else []
    except ValueError:
        return []


def _time(value):
    return None if value is None else Fraction(str(value))


def _display(seconds):
    return sequence._number(round(seconds, 2))


def _finish(anchor, windows):
    """A short slot cannot force speech to overlap a later, non-overlapping slot.

    Bound the finish time by every earlier disjoint cue. Overlapping windows can
    run together. Sort only for estimation, never reorder the original text.
    """
    ends = []
    for start, end, voice in sorted(windows):
        previous = max((time for limit, time in ends if limit <= start), default=anchor)
        ends.append((end, max(start, previous) + voice))
    return max((max(limit, time) for limit, time in ends), default=anchor)


def assess(row):
    """Check shot-relative windows without scheduling or reordering anyone's performance.

    speechSeconds sums spoken material, including simultaneous voices. minimumSeconds
    follows the latest scheduled finish. Untimed takes use script order for estimates
    only. Subsequent actions and reactions run after the longer of speech and movement.
    """
    if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].strip():
        raise ValueError("请先指定镜号。")
    lines = normalize(row.get("lines", []))
    issues, estimates, windows, timed = [], [], [], []
    if not lines:
        return dict(issues=[], lines=[], minimumSeconds=None, speechSeconds=None)
    duration = _time(_seconds(row.get("seconds"), duration=True))
    together, after, reaction = (_time(_seconds(row.get(k))) or 0
                                 for k in ("actionSeconds", "afterSeconds", "reactionSeconds"))
    voices = {t["speaker"].strip() for t in lines if t["kind"] in ("on", "off") and t["speaker"].strip()}
    spoken = anchor = Fraction(0)

    def issue(code, message, level="warning", *, at=None, control=None):
        item = dict(shot=row["id"], code=code, field="frame", level=level, message=message)
        if at is not None:
            item.update(line=at, input=control)
        issues.append(item)

    for i, cue in enumerate(lines, 1):
        name, words, listener = (cue[k].strip() for k in ("speaker", "dialogue", "listener"))
        kind = cue["kind"]
        title = f"第 {i} 句{KINDS[kind]}"
        if not name and kind != "narration":
            issue("line_speaker", title + "缺少说话人，请注明声音来自谁。", "block", at=i, control="speaker")
        if not words:
            issue("line_dialogue", title + "缺少台词，请填写原文或移除这句。", "block", at=i, control="dialogue")
        _, source = _source(name)
        if source and source != kind:
            issue("line_source", title + f"与署名的{KINDS[source]}不一致。请核对声源，避免对错口型。",
                  at=i, control="kind")
        if kind in ("on", "off") and name:
            if name == listener:
                issue("line_listener", title + "的说话人和听者相同，请核对独白或听者反应。", at=i, control="listener")
            elif not listener and len(voices) > 1:
                issue("line_listener", title + "未写听者反应，请核对接话前的表情和停顿。", at=i, control="listener")
        pace = sequence.pace(cue)
        timing = sequence._timing(dict(id=row["id"], dialogue=words, speaker=name, pace=pace), None, [])
        estimates.append(dict(**cue, speechSeconds=timing["speechSeconds"], minimumSeconds=timing["minimumSeconds"]))
        # Use the sequence estimator's exact character and pause counts. Adding the
        # two-decimal displays would turn seven one-character lines into 2.03 seconds.
        voice = Fraction(timing["speechChars"] or 0, 1) / Fraction(sequence.RATES[pace]) + _time(timing["pauseSeconds"] or 0)
        spoken += voice
        if words and not voice:
            issue("line_unclear", title + "仅含符号，无法估算语速。请核对停顿。", at=i, control="dialogue")
        start, end = (_time(cue[k]) for k in ("start", "end"))
        if duration is not None and any(t is not None and t > duration for t in (start, end)):
            issue("line_outside", title + f"超出本镜 {row['seconds']} 秒，请核对镜内时间。", "block",
                  at=i, control="start" if start is not None and start > duration else "end")
        if start is None or end is None or start >= end:
            if start is None and end is None:
                if words:
                    hint = "口型与声音" if kind == "on" else "声音"
                    issue("line_untimed", title + f"没有指定起止时间，暂按先后估时。请核对{hint}的落点。",
                          at=i, control="start")
            else:
                issue("line_window", title + "需要完整时窗，结束时间须晚于开始。", "block",
                      at=i, control="start" if start is None else "end")
            # Only explicit windows can express an intentional interruption.
            anchor = max(max(_finish(anchor, timed), start or 0) + voice, end or 0)
            timed.clear()
        else:
            windows.append((start, end, i))
            timed.append((start, end, voice))
            if _display(voice) > _display(end - start):
                hint = "试读并核对口型" if kind == "on" else "试读并核对声音落点"
                issue("line_short", title + f"估计需 {_display(voice)} 秒，已排 {_display(end-start)} 秒。请{hint}。",
                      at=i, control="end")

    # Compare against the furthest ending window, not merely its immediate neighbor.
    furthest, prior = 0, None
    for start, end, number in sorted(windows, key=lambda w: w[0]):
        if start < furthest:
            first, second = sorted((prior, number))
            issue("line_overlap", f"第 {first} 句和第 {second} 句时窗重叠。若有意抢话或叠声，请分别核对声源。",
                  at=second, control="start")
        if end > furthest:
            furthest, prior = end, number
    required = max(_finish(anchor, timed), together) + after + reaction
    if duration is not None and _display(required) > _display(duration):
        issue("line_timing", f"计入同步动作、后续动作和反应后，估计需 {_display(required)} 秒，"
              f"本镜为 {row['seconds']} 秒。请试读并留足动作和接话时间。")
    return dict(issues=issues, lines=estimates, minimumSeconds=ceil(required) if required else None,
                speechSeconds=_display(spoken) if spoken else None)
