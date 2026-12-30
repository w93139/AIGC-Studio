"""Conservative, text-only shot proposals. The caller owns review and persistence."""
from __future__ import annotations

import csv
from decimal import Decimal
import re

from . import performance

_COLUMNS = ('id', 'scale', 'action', 'sound', 'camera', 'seconds')
_ALIASES = {
    'id': '镜号 镜头 镜头号 镜头编号 镜头id 分镜号 分镜编号 编号 shot shotid id',
    'scale': '景别 景别角度 景别机位 景别与角度 景别及角度 景别与机位 scale',
    'action': '画面 画面描述 画面内容 画面动作 画面及动作 动作 action visual',
    'sound': '声音 声音设计 声音台词 声音对白 音效 声音音效 音效台词 音效对白 音频 sound audio',
    'camera': '运镜 运镜方式 机位运镜 摄影机运动 镜头运动 camera movement',
    'seconds': '时长 时长秒 时长s 秒数 时间 镜头时长 seconds duration',
    'scene': '场次 场景 场次名称 scene',
    'dialogue': '对白 台词 dialogue',
    'speaker': '说话人 说话者 speaker',
    'listener': '听者 听者反应 listener',
    'entry': '起幅 entry',
    'exit': '落幅 exit',
    'title': '镜名 镜头标题 标题 title',
}
_LABELS = {alias: field for field, labels in _ALIASES.items() for alias in labels.split()}
_NUM = r'[0-9０-９零一二三四五六七八九十百千两〇]+'
_SCENE = re.compile(rf'^(?:(?:第\s*{_NUM}\s*场|(?:场景|场次|场|scene)\s*{_NUM})(?=$|[\s:：·.、—-]|[|｜】\]（(])|'
                    r'(?:场景|场次|scene)\s*[:：]|(?:INT|EXT|INT/EXT)\.\s)', re.I)
_MARKER = re.compile(
    rf'^(?:[-*+]\s+)?(?:\*\*)?[\[【]?(?P<id>(?:S|Shot\s*|分镜\s*|镜头\s*|镜\s*){_NUM}'
    rf'(?:[-_.]{_NUM})?[a-z]?|第\s*{_NUM}\s*镜|\d+-\d+(?!-\d)|\d{{1,3}}(?=[.．:：](?!\d)|[、)）|｜]))'
    r'(?:[\]】](?:\*\*)?|(?:\*\*)?(?=$|[\s:：|｜.．、)）—-]))\s*[:：|｜.．、)）—-]?\s*', re.I)
_DURATION = re.compile(r'(\d{1,8}(?:\.\d{1,6})?|\.\d{1,6})\s*(?:s|秒|秒钟|sec)?', re.I)
_VOICE = re.compile(
    r'([\w·（）(). -]{1,60}?)\s*[:：]\s*(?:“([^“”]+)”|「([^「」]+)」|『([^『』]+)』|"([^"]+)")'
    r'(?:\s*[+＋;；]\s*(?=\S)(.+))?')


def _cells(raw):
    """Keep empty TSV cells and Markdown cells. Decode escaped pipes only."""
    if '\t' in raw:
        return [v.strip() for v in raw.split('\t')]
    if '|' not in raw and '｜' not in raw:
        return []
    raw = raw.strip()
    values = re.split(r'(?<!\\)[|｜]', raw)
    if not values[0]:
        values.pop(0)
    if values and not values[-1]:
        values.pop()
    return [re.sub(r'\\([|｜])', r'\1', x.strip()) for x in values]


def _header(values):
    keys = [_LABELS.get(re.sub(r'[\s/*（）()·_-]', '', x).casefold()) for x in values]
    count = len(set(keys) - {None})
    if count >= 3 and ('id' in keys or count >= 5):
        return keys
    return []


def _scene(text):
    heading = re.sub(r'^#{1,6}\s*', '', text).strip('*').strip()
    return heading if _SCENE.match(heading.lstrip('[【')) else ''


def _voice(text):
    """Extract only one clearly attributed quotation. Never combine speakers."""
    m = _VOICE.fullmatch(text)
    if not m:
        return None
    who, cjk, corner, double_corner, ascii_quote, rest = m.groups()
    words = cjk or corner or double_corner or ascii_quote
    if (not words.strip() or words != words.strip() or performance.stage_label(who)
            or who.endswith(('说', '问', '喊', '道', '答'))
            or rest and (performance.QUOTES.search(rest) or re.search('[:：]', rest))):
        return None
    return dict(speaker=who, dialogue=words, sound=(rest or '').strip())


def _duration(text):
    """Accept an explicit duration or two unambiguous timecodes. No estimated ranges."""
    literal = _DURATION.fullmatch(text)
    if literal:
        seconds = Decimal(literal[1])
    else:
        codes = [s.strip() for s in re.split(r'[-–—~至]', text)]
        if len(codes) != 2 or not all(re.fullmatch(r'\d{1,4}:[0-5]\d(?:\.\d{1,3})?', c) for c in codes):
            return None
        a, b = (int(c.split(':')[0]) * 60 + Decimal(c.split(':')[1]) for c in codes)
        seconds = b - a
    if Decimal('0.01') <= seconds <= 86400:
        return int(seconds) if int(seconds) == seconds else float(seconds)
    return None


def _parts(lines):
    for n, raw in enumerate(lines, 1):
        value = raw.rstrip('\r\n')
        if n == 1:
            value = value.removeprefix('\ufeff')
        stripped = value.strip()
        cells = _cells(value)
        header = _header(cells)
        scene = '' if header else _scene(stripped)
        yield n, stripped, scene, cells, header, _MARKER.match(stripped)


def _mode(parts):
    if any(header or ((len(cells) >= 4 or (len(cells) == 3 and '\t"' in text)) and not scene and
                      (cells[0].isdigit() or _MARKER.fullmatch(cells[0]) or
                       (len(cells) == 6 and _DURATION.fullmatch(cells[-1]))))
           for _, text, scene, cells, header, _ in parts):
        return 'table'
    return 'lines' if any(marker for _, _, _, _, _, marker in parts) else 'script'


def _table(parts, original, issue):
    columns, scene, pending = _COLUMNS, '', None
    consumed = 0
    for n, text, heading, cells, header, _ in parts:
        if n <= consumed or not text:
            continue
        end = n
        if '\t' in original[n - 1] and re.search(r'(^|\t)"', original[n - 1]):
            # Spreadsheets quote cells containing tabs, line breaks or double quotes.
            stream = (original[i] for i in range(n - 1, len(original)))
            reader = csv.reader(stream, delimiter='\t', strict=True)
            try:
                cells = [s.strip() for s in next(reader)]
            except csv.Error:
                issue(n, 'quote', '表格中有未闭合或错位的双引号，请检查原表格。')
                return
            end = consumed = n + reader.line_num - 1
            header = _header(cells)
        if heading and not (columns and columns[0] == 'scene' and len(columns) == len(cells)):
            if pending:
                issue(pending, 'empty_scene', '这个场次没有镜头，请补写内容。')
            scene, pending = heading, n
        elif header:
            if (None in header or len(header) != len(set(header)) or not {'id', 'action'} <= set(header)):
                issue(n, 'header', '表头存在未知、重复或缺少的列，请核对镜号和画面等列名。')
                columns = None
            else:
                columns = header
                if set(header) == set(_COLUMNS) - {'camera'}:
                    issue(n, 'embedded_camera', '已按五列表头读取，时长独立保留。若运镜写在画面里，请核对后再拆出。', 'warning')
        elif cells and all(re.fullmatch(r':?-+:?', v) for v in cells):
            continue
        elif text.startswith('#') and not cells:
            issue(n, 'heading', '此行是标题，未作为镜头导入。', 'warning')
        elif columns:
            if len(cells) != len(columns):
                issue(n, 'column_count', f'本行应有 {len(columns)} 列，实际 {len(cells)} 列。'
                      '请检查分隔符，正文里的竖线可在前面加反斜杠。')
                continue
            row = dict(zip(columns, cells))
            row['scene'] = row.get('scene') or scene
            sid = row.pop('id')
            # Markdown styling must not turn a duplicate into a different ID.
            if '\t' not in original[n - 1]:
                styled = re.fullmatch(r'(\*\*|\x60)(.+)\1', sid)
                if styled:
                    sid = styled[2].strip()
            if row.get('sound') and not row.get('speaker') and not row.get('dialogue'):
                spoken = _voice(row['sound'])
                if spoken:
                    row.update(spoken)
                elif performance.QUOTES.search(row['sound']):
                    issue(n, 'voice_review', '声音含未拆分的引语，已保留原文，请分别核对说话人和台词。', 'warning')
            pending = None
            yield n, end, sid, row
    if pending:
        issue(pending, 'empty_scene', '这个场次没有镜头，请补写内容。')


def _prose(parts, original, mode, issue):
    start, last, sid, scene, pending = None, None, None, '', None
    for n, text, heading, _, _, marker in parts + [(len(parts)+1, '', '', [], [], None)]:
        if start and (marker or heading or (mode == 'script' and not text) or n > len(parts)):
            content = ''.join(original[start - 1:last]).removeprefix('\ufeff').strip()
            if sid:
                content = content[parts[start - 1][5].end():].strip()
            row = dict(scene=scene, action=content)
            if sid and (camera := re.match(r'镜头\s*[:：]\s*(?=\S)([^|｜\n]+)[|｜](.+)', content, re.S)):
                lens = re.split('[，,]', camera[1].strip(), maxsplit=1)
                if len(lens) == 2 and lens[0].strip().endswith(('景', '特写')):
                    row['scale'], row['camera'] = (v.strip() for v in lens)
                else:
                    row['camera'] = camera[1].strip()
                row['action'] = camera[2].strip()
            body = row['action'].splitlines(keepends=True)
            if body and performance.QUOTES.search(row['action']):
                voice = _voice(body[-1].strip())
                if voice and not performance.QUOTES.search(''.join(body[:-1])):
                    row.update(voice)
                    row['action'] = ''.join(body[:-1]).strip()
                else:
                    issue(start, 'voice_review', '引语保留在画面原文中，请手动核对对白、说话人和听者。', 'warning')
            yield start, last, sid, row
            start = None
        if heading:
            if pending:
                issue(pending, 'empty_scene', '这个场次没有镜头，请补写内容。')
            scene, pending = heading, n
        elif text:
            if start is None:
                if mode == 'lines' and not marker:
                    if text.startswith('#'):
                        issue(n, 'heading', '此行是标题，未作为镜头导入。', 'warning')
                    else:
                        issue(n, 'unassigned', '本行位于首个镜号之前，请补充镜号或场次。')
                    continue
                start, sid, pending = n, marker['id'] if marker else None, None
            last = n
    if pending:
        issue(pending, 'empty_scene', '这个场次没有镜头，请补写内容。')


def preview(text, existing=()):
    """Return draft proposals with raw source slices and 1-based inclusive line numbers.

    Explicit IDs are preserved. Only unnumbered prose gets proposed S-numbers.
    Persist only after review and re-checking canImport against today's episode.
    """
    from .directing import sheet_clean

    if not isinstance(text, str) or not 0 < len(text) <= 40000 or not text.strip():
        raise ValueError('请粘贴分镜表或剧本，每次最多 40,000 字')
    if any((ord(ch) < 32 and ch not in '\r\n\t') or 0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        raise ValueError('原稿含无效控制字符，请检查后重试')
    if not isinstance(existing, (list, tuple)) or not all(isinstance(x, str) for x in existing):
        raise ValueError('请核对本集已有镜号')
    lines = text.splitlines(keepends=True)
    parts = list(_parts(lines))
    mode = _mode(parts)
    shots, issues = [], []
    additional = 0
    used = set(existing)
    next_number = 1 + max((int(x[1:]) for x in used if re.fullmatch(r'S\d{1,10}', x)), default=0)

    def issue(line, code, message, level='block'):
        nonlocal additional
        # A short malformed paste can contain thousands of single-character rows.
        # Keep the first diagnostics useful, retaining the most severe later result.
        if len(issues) < 100:
            issues.append(dict(line=line, code=code, message=message, level=level))
            return
        additional += 1
        if additional == 1:
            issues.append(dict(line=line, code='additional', level=level))
        if level == 'block':
            issues[-1]['level'] = level
        issues[-1]['message'] = f'另有 {additional} 处提示未展开，请先核对以上内容再预览。'

    source = _table(parts, lines, issue) if mode == 'table' else _prose(parts, lines, mode, issue)
    for index, (n, end, sid, row) in enumerate(source, 1):
        if len(existing) + index > 500:
            issue(n, 'too_many', '添加后本集将超过 500 镜，请分集整理。')
            break
        if sid is None:
            sid = f'S{next_number:02}'
            next_number += 1
        if not sid or len(sid) > 40 or sid == '@unassigned' or any(c in sid for c in '\t\r\n'):
            issue(n, 'invalid_id', '请填写有效的单行镜号，最多 40 字。')
            continue
        if sid in used:
            issue(n, 'conflict', f'镜号 {sid} 已存在或在原稿中重复，请修改原稿后重新预览。')
        used.add(sid)
        raw_time = row.pop('seconds', '')
        seconds = _duration(raw_time) if raw_time else None
        if seconds is None and raw_time not in ('', '-', '—', '待定', '未定', '?', '？'):
            issue(n, 'invalid_duration', '请写明秒数或起止时间码（如 00:03–00:07），未定可留空。')
        title = row.pop('title', '')
        if len(title) > 80:
            issue(n, 'title_length', '原稿标题超过 80 字，请调整后重试。')
            continue
        try:
            row = sheet_clean(dict(rows=[dict(row, id=sid, seconds=seconds)]))['rows'][0]
        except ValueError as exc:
            issue(n, 'invalid_field', str(exc))
            continue
        brief = row['action'] or row['dialogue']
        if not brief:
            issue(n, 'empty_shot', '镜号下没有画面或对白，请补写镜头内容。')
            continue
        if not title:
            first = brief.splitlines()[0]
            title = first if len(first) <= 28 else first[:27] + '…'
        missing = [key for key in _COLUMNS[1:]
                   if not row[key] and not (key == 'sound' and row['dialogue'])]
        if mode == 'table' and missing:
            issue(n, 'incomplete', '此镜有空列，未自动补写。导入草稿后请补齐分镜。', 'warning')
        shots.append(dict(id=sid, title=title, brief=brief, row=row, line=n, endLine=end, missing=missing,
                          source=''.join(lines[n - 1:end]).rstrip('\r\n')))
    if not shots and not any(x['level'] == 'block' for x in issues):
        issue(1, 'empty', '没有可导入的镜头，请检查表头与正文。')
    notice = {'table': '按表格列名与行序读取。', 'lines': '按显式镜号拆分，后续文字归入前一镜。',
              'script': '按场次和空行提议镜头，未按句号切镜。'}[mode]
    return dict(mode=mode, shots=shots, issues=issues,
                canImport=bool(shots) and not any(x['level'] == 'block' for x in issues),
                notice=notice + '请核对原文、镜号和台词。仅追加本地草稿，不提交生成。')
