"""Pure, episode-local planning. Clip IDs are positions in this plan, never job IDs.

No model limits, production status or authorizations are inferred. Timing and
continuity hints help a director check the cut. They cannot verify the image.
"""
from __future__ import annotations

from collections import deque
from decimal import Decimal
from math import ceil, isfinite
import re


def _seconds(value, label, *, allow_zero=False):
    if value is None or value == '':
        return None
    if (type(value) not in (int, float) or value < 0 or value > 1e9 or
            not isfinite(value) or (not value and not allow_zero)):
        raise ValueError(f'请检查{label}，秒数应为' + ('非负数' if allow_zero else '正数'))
    # Use decimal sums so a 0.1 + 0.2 edit fits a 0.3 second budget.
    return Decimal(str(value))


def _number(v):
    if v is None:
        return None
    return int(v) if v == int(v) else float(v)


def _text(row, field):
    v = row.get(field)
    if v is None:
        return ''
    if not isinstance(v, str) or '\0' in v:
        raise ValueError(f'请检查文本字段 {field}')
    return v.strip()


def _issue(issues, row, code, message, level='warning'):
    issues.append(dict(shot=row['id'], level=level, code=code, message=message))


RATES = {"normal": "3.5", "slow": "2.8", "quick": "4.2"}
PACES = {"normal": "自然", "slow": "迟缓", "quick": "急促"}


def pace(row):
    rate = row.get("pace", "normal")
    if not isinstance(rate, str) or rate not in RATES:
        raise ValueError("请核对对白语速。")
    return rate


def _timing(row, duration, issues):
    """Estimate only supplied beats. Blank inputs stay unknown, not a zero-length take."""
    line = _text(row, 'dialogue')
    speaker = _text(row, 'speaker')
    chars = sum(ch.isalnum() for ch in line)
    # Count one breath per punctuation run, even for combinations such as “？！”.
    pause = 0
    for mark in re.findall(r'[，,、。.!！?？；;：:…\n]+', line):
        if '…' in mark or '...' in mark:
            pause += 80
        elif re.search(r'[。.!！?？\n]', mark):
            pause += 45
        else:
            pause += 25
    if line and not speaker:
        _issue(issues, row, 'speaker_missing', '有台词但未标说话人，请注明角色、旁白或心声。')
    elif line and speaker == _text(row, 'listener'):
        _issue(issues, row, 'speaker_listener', '说话人和听者相同，请核对是否为独白或角色标错。')
    if line and not chars:
        _issue(issues, row, 'dialogue_unclear', '台词中没有可计时的文字，请核对停顿或留白时长。')
    speech = Decimal(chars) / Decimal(RATES[pace(row)]) + Decimal(pause) / 100 if chars else None
    together, after, reaction = (
        _seconds(row.get(k), f"{row['id']} 的{label}时长", allow_zero=True)
        for k, label in (('actionSeconds', '同步动作'), ('afterSeconds', '串行动作'),
                         ('reactionSeconds', '反应')))
    beats = max(speech or 0, together or 0) + (after or 0) + (reaction or 0)
    minimum = ceil(beats) if beats else None
    if duration is not None and beats > duration:
        _issue(issues, row, 'timing_short',
               f'已填的表演内容估计需约 {minimum} 秒，当前 {_number(duration)} 秒。'
               '请试读或试演，再调时长或在停顿处拆镜。')
    return dict(shot=row['id'], seconds=_number(duration), speechChars=chars if line else None,
                pauseSeconds=pause / 100 if chars else None,
                speechSeconds=_number(round(speech, 2)) if chars else None,
                actionSeconds=_number(together), afterSeconds=_number(after),
                reactionSeconds=_number(reaction), minimumSeconds=minimum)


_CUES = (
    (r'([左右])手(?![边侧])', '{}手', '请核对持物人，确认换手动作是否可见。'),
    (r'(?:望向|看向|面向|朝向|视线向|朝)\s*(?:画面)?([左右])(?![左右手])', '向{}',
     '请核对视线方向和转头时机。'),
    (r'画面([左右])(?![左右])', '画面{}', '请核对站位、移动路线和机位变化。'),
)


def _match_note(previous_id, end, start):
    # Report one concrete contrast only when each side has an unambiguous cue.
    # The free text may describe different people, so this is always a question of intent.
    for pattern, label, check in _CUES:
        a, b = set(re.findall(pattern, end)), set(re.findall(pattern, start))
        if len(a) == len(b) == 1 and a != b:
            before, after = label.format(a.pop()), label.format(b.pop())
            return f'{previous_id} 落幅写的是{before}，本镜起幅是{after}。{check}'
    return f'{previous_id} 的落幅和本镜起幅描述不同，请对照站位、视线和道具。'


def _check_join(prev, row, issues, last_scene):
    """Return whether to break the clip. Only an explicit tail creates a dependency."""
    join = _text(row, 'join')
    if join not in ('', 'cut', 'continue', 'tail', 'separate'):
        raise ValueError('衔接方式无效，请重新选择')
    if prev is None:
        if join == 'tail':
            _issue(issues, row, 'tail_missing', '本集第一镜没有上一段尾帧，请更换衔接方式。', 'block')
        elif join == 'continue':
            _issue(issues, row, 'continue_first', '本集第一镜没有前镜，请确认是否从这里开始。')
        return True
    if join == 'separate':
        return True
    a, b = last_scene, _text(row, 'scene')
    if a and b and a != b:
        if join not in ('continue', 'tail'):
            return True
        message = ('场次变化但要求连续，请交代从上一场过渡到本场的动作或运镜。'
                   if _text(prev, 'scene') else '前镜场次未填，本镜与之前标注的场次不同，请核对连续动作或转场。')
        _issue(issues, row, 'scene_change', message)
    end, start = _text(prev, 'exit'), _text(row, 'entry')
    if end and start:
        # Different descriptions are a cue for a human check, not a semantic verdict.
        if end.rstrip('。.!！') != start.rstrip('。.!！'):
            _issue(issues, row, 'match_check', _match_note(prev['id'], end, start))
    elif join in ('tail', 'continue'):
        missing = [name for name, text in ((prev['id'] + ' 的落幅', end), ('本镜起幅', start)) if not text]
        _issue(issues, row, 'match_missing', '请补充' + '与'.join(missing) + '，核对接点。')
    if join == 'continue':
        scales = [_text(x, 'scale') for x in (prev, row)]
        fixed = all(_text(x, 'camera') in ('固定', '固定机位', '固定镜头') for x in (prev, row))
        if fixed and all(scales) and scales[0] != scales[1]:
            _issue(issues, row, 'scale_change',
                   f'两镜都写固定机位，景别从{scales[0]}变为{scales[1]}。请核对走位、变焦或切镜点。')
    return join == 'tail'


def _pack(rows, times, first, stop, limit):
    """Partition a known-length run in timeline order.

    Minimize cuts through continuous actions first, then the number of clips.
    Candidate starts keep a sliding minimum cost. Equally good plans can
    leave an orphan at the start. Balance neighbors at equivalent cuts only.
    """
    starts = deque()
    cost = (0, 0)
    back = {}
    elapsed = {first: Decimal(0)}
    for i in range(first, stop):
        split = i != first and _text(rows[i], 'join') == 'continue'
        score = (cost[0] + split, cost[1] + 1)
        while starts and starts[-1][0] > score:
            starts.pop()
        starts.append((score, i))
        elapsed[i + 1] = elapsed[i] + times[i]
        while elapsed[starts[0][1]] < elapsed[i + 1] - limit:
            starts.popleft()
        cost, back[i + 1] = starts[0]
    cuts = [stop]
    while cuts[-1] > first:
        cuts.append(back[cuts[-1]])
    cuts.reverse()
    for i in range(1, len(cuts) - 1):
        left, split, right = cuts[i - 1:i + 2]
        center = (elapsed[left] + elapsed[right]) / 2
        continuous = _text(rows[split], 'join') == 'continue'
        # Moving nearer the midpoint can only shorten the longer clip.
        for j in range(left + 1, right):
            if ((_text(rows[j], 'join') == 'continue') == continuous
                    and abs(elapsed[j] - center) < abs(elapsed[cuts[i]] - center)):
                cuts[i] = j
    return zip(cuts, cuts[1:])


def _groups(rows, times, boundaries, limit):
    """Missing or oversized shots get an explicit unresolved segment, never a trim."""
    first = 0
    for i, duration in enumerate(times):
        isolated = duration is None or duration > limit
        if boundaries[i] or isolated:
            yield from _pack(rows, times, first, i, limit)
            first = i
        if isolated:
            yield i, i + 1
            first = i + 1
    yield from _pack(rows, times, first, len(rows), limit)


def _clip(rows, times, start, stop, number, issues):
    first = rows[start]
    join = _text(first, 'join')
    depends = [f'C{number-1:02}'] if number > 1 and join == 'tail' else []
    if start and join == 'continue':
        _issue(issues, first, 'continue_split',
               '现有时长无法把连续动作放在同一段。请核对分段处，必要时改用上一段尾帧。')
    refs, spans = {}, []
    elapsed = Decimal(0)
    for i in range(start, stop):
        row = rows[i]
        sid = row['id']
        end = elapsed + times[i] if times[i] is not None else None
        bindings = []
        inputs = row.get('refs')
        if inputs is not None and not isinstance(inputs, list):
            raise ValueError('请按使用顺序提供参考清单')
        for ref in inputs or []:
            if not isinstance(ref, dict):
                raise ValueError('参考项格式不正确')
            key = _text(ref, 'key')
            if not key:
                _issue(issues, row, 'reference_missing', '参考项缺少版本编号，请重新选取。', 'block')
                continue
            if key not in refs:
                refs[key] = dict(key=key, index=len(refs) + 1, shots=[])
            record = refs[key]
            if record['shots'] and record['shots'][-1] == sid:
                _issue(issues, row, 'reference_duplicate',
                       f'{key} 在本镜重复引用，请将用途合并到同一项。', 'block')
                continue
            record['shots'].append(sid)
            bindings.append(dict(key=key, index=record['index'], role=_text(ref, 'role'),
                                 extract=_text(ref, 'extract'), ignore=_text(ref, 'ignore')))
        spans.append(dict(shot=sid, start=_number(elapsed), end=_number(end), refs=bindings))
        elapsed = end
    return dict(id=f'C{number:02}', shots=[s['shot'] for s in spans], seconds=_number(elapsed),
                dependsOn=depends, spans=spans, refs=list(refs.values()))


def _impact(clips):
    """A tail link can only point to the immediate predecessor in the same episode."""
    affected = {}
    downstream, later_shots = [], []
    for clip in reversed(clips):
        shots = clip['shots'] + later_shots
        for sid in clip['shots']:
            affected[sid] = dict(direct=[clip['id']], downstream=downstream, shots=shots)
        if clip['dependsOn']:
            downstream, later_shots = [clip['id']] + downstream, shots
        else:
            downstream, later_shots = [], []
    return affected


def plan(rows, limit=12):
    """Plan one ordered episode, without mutating rows or touching external data.

    Every shot needs a unique string id. The optional join refers to the
    previous shot (cut, continue, tail or separate). Durations are seconds.
    actionSeconds overlaps speech. afterSeconds and reactionSeconds follow.
    A missing duration never receives an automatic estimate in the timeline.
    impact.shots includes the selected shot, its clip and all linked tail clips.
    References are local numbers in first-use order, not platform bindings.
    """
    cap = _seconds(limit, '片段上限')
    if cap is None or not isinstance(rows, list):
        raise ValueError('请提供本集镜头列表和片段时长上限')
    indexes, issues, times, timing, boundaries = {}, [], [], [], []
    last_scene = ''
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not _text(row, 'id') or row['id'] != row['id'].strip():
            raise ValueError('镜号必须为非空文字，首尾不能有空格')
        sid = row['id']
        if sid in indexes:
            raise ValueError('本集镜号重复，请检查镜头顺序')
        indexes[sid] = i
        duration = _seconds(row.get('seconds'), sid + ' 的镜头时长')
        if duration is None:
            _issue(issues, row, 'duration_missing', '请填写镜头时长，当前暂时单列。', 'block')
        elif duration > cap:
            _issue(issues, row, 'duration_over',
                   f'单镜超出 {_number(cap)} 秒的片段上限，请在动作落点拆镜或调整上限。', 'block')
        times.append(duration)
        timing.append(_timing(row, duration, issues))
        boundaries.append(_check_join(rows[i-1] if i else None, row, issues, last_scene))
        # A blank scene is not permission to merge two different named scenes.
        # Keep a boundary hint only. Never fill in a missing scene on the sheet.
        scene = _text(row, 'scene')
        if scene or _text(row, 'join') == 'separate':
            last_scene = scene
    clips = [_clip(rows, times, start, stop, n, issues)
             for n, (start, stop) in enumerate(_groups(rows, times, boundaries, cap), 1)]
    issues.sort(key=lambda x: (indexes[x['shot']], x['level'] != 'block'))
    known = _number(sum(t for t in times if t is not None))
    return dict(clips=clips, issues=issues, impact=_impact(clips), timing=timing,
                totalSeconds=known if None not in times else None, knownSeconds=known,
                limit=_number(cap), timingBasis='普通中文对白按每秒 3.5 字估算，可逐句改为迟缓 2.8 或急促 4.2 字。短停 0.25 秒、句末 0.45 秒、'
                '省略 0.8 秒。同步动作与对白取较长者，再加串行动作和反应，建议时长向上取整。'
                '数字、外语及情绪停顿请试读核对。')
