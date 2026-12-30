"""Non-executable, local checklists. Project records only keep chosen IDs and evidence."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re
import unicodedata

from . import local_index
from .local_index import text as _valid

LOCAL = Path(__file__).resolve().parents[1] / "local" / "checks.json"
FIELDS = ("id", "type", "title", "topic", "check", "boundary", "source")
TYPES = ("image", "video", "motion")
# These small, independently written examples keep a source-only checkout useful.
_EXAMPLES = [
    ("video", "光束与视线", "表演", "灯塔 光线 视线 回头 动机",
     "停在光束第一次扫到水面的那一帧。再进两帧，检查人物是否才开始转头。", "人物先听见声音时，改用声音起点核对反应。"),
    ("video", "对白的听者", "对白", "对白 口型 反应 视线",
     "按台词逐句对照嘴型。切到听者时，检查呼吸、眨眼和接话前的停顿。", "旁白与心声不需要角色对口型。"),
    ("video", "跟拍的方向", "运镜", "跟拍 走位 位移 轴线",
     "看人物从哪边入画，标出经过的两个地标，再检查切镜后行进方向。", "跨轴先交代空间，主观迷失感可另行设计。"),
    ("video", "手指与信封", "动作", "接触 动作 手 道具 特写 信封",
     "逐帧看拇指压紧、纸面凹陷、信封被提起的先后，检查手指是否穿过纸面。", "远景看不清接触时，以道具开始移动的位置为准。"),
    ("video", "对白声场", "声音", "配音 口播 声音 空间",
     "听一次不看画面的回放，标注台词被环境声遮住的字，再对照切点。", "无声片只核对字幕节奏，不据画面判断混音。"),
    ("image", "人物造型对照", "角色", "服装 造型 人物 发型 肤色",
     "并排查看两张图，依次核对发际、领口、扣子和惯用手。", "换装镜头以本场造型表为准。"),
    ("image", "场景方位", "构图", "场景 构图 背景 灯塔 海面",
     "对齐地平线后，核对栏杆消失点和地标的左右关系。", "换机位需先换算观察方向。"),
    ("image", "局部补绘边界", "返修", "修图 局部 光影 蒙版",
     "放大修改边缘，对照原图检查纹理接缝、投影和未指定区域。", "整体重打光时，先标出允许联动的部位。"),
    ("motion", "字幕留读时间", "文字", "字幕 标题 文字 停留",
     "从最后一个字完全出现开始计时，确认能自然读完整句后再退场。", "纯装饰字不承担叙事时可缩短。"),
    ("motion", "动势收束", "节奏", "动效 节奏 转场 运动",
     "标出主体停稳与下一元素启动两帧，确认视线来得及转移。", "有意重叠时，依靠明暗和层级区分主次。"),
]
EXAMPLES = [dict(id=f"example-{i:03}", type=kind, title=title, topic=topic, tags=tags.split(),
                 check=check, boundary=boundary, source="工作台 · 示例")
            for i, (kind, title, topic, tags, check, boundary) in enumerate(_EXAMPLES, 1)]


@lru_cache(maxsize=2)
def _parsed(raw):
    return validate(local_index.parse(raw))


def validate(rows):
    """Check in-memory records without consulting a library or loading examples."""
    if not isinstance(rows, list) or not 0 < len(rows) <= 2000:
        raise ValueError()
    seen, result = set(), []
    for x in rows:
        if (not isinstance(x, dict) or set(x) != {*FIELDS, "tags"}
                or not all(_valid(x[k], 450) for k in FIELDS)):
            raise ValueError()
        if (x["type"] not in TYPES or x["id"] in seen or
            not re.fullmatch(r"(image|video|motion)-[0-9]{3,5}", x["id"]) or
            not x["id"].startswith(x["type"]+"-") or
            not isinstance(x.get("tags"), list) or len(x["tags"]) > 30 or
            not all(_valid(t, 60) for t in x["tags"])):
            raise ValueError()
        result.append({k: x[k] for k in (*FIELDS, "tags")})
        seen.add(x["id"])
    return result


def get():
    try:
        rows = _parsed(local_index.read(LOCAL, 2 * 1024 * 1024))
        return [dict(x, tags=list(x["tags"])) for x in rows], "本机专项库"
    except FileNotFoundError:
        return EXAMPLES, "示例检查项"
    except (OSError, ValueError, RecursionError, OverflowError, AttributeError):
        return EXAMPLES, "本机专项库异常，暂用示例"


def index():
    rows, _ = get()
    return {x["id"]: x for x in [*EXAMPLES, *rows]}


def search(query):
    if not isinstance(query, dict) or set(query) - {"type", "query"}:
        raise ValueError("请核对专项类别或关键词")
    kind = query.get("type", "")
    text = query.get("query", "")
    if kind not in ("", *TYPES) or not isinstance(text, str) or len(text) > 150 or (text and not _valid(text, 150) and not text.isspace()):
        raise ValueError("请核对专项类别或关键词")
    rows, label = get()
    def clean(s):
        return unicodedata.normalize("NFKC", s).casefold()
    words = clean(text).split()
    def matches(item):
        if kind and item["type"] != kind:
            return False
        hay = clean(" ".join([*(item[k] for k in FIELDS), *item["tags"]]))
        return all(word in hay for word in words)
    return dict(label=label, total=len(rows), counts={k:sum(x["type"] == k for x in rows) for k in TYPES},
                items=[x for x in rows if matches(x)])
