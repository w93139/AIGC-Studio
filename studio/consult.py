"""Opt-in, local method lookup for a single shot. It never edits the source, plan, or rules."""
from __future__ import annotations

from collections import Counter
import re

from . import directing, methods, techniques
from .directing import need

# The search uses visible words and explicitly declared roles, not arbitrary tool instructions.
_TOPICS = {"timing_short":"表演 时长", "line_timing":"对白 时长", "line_short":"对白 语速",
           "line_overlap":"对白 叠声", "voice_review":"对白 声源", "match_missing":"起幅 落幅 衔接",
           "ref_window":"参考素材 时间", "anchor_change":"角色 连戏", "duplicate_lines":"对白 声音",
           "manual_index":"引用 编号", "media_wait":"素材 版本", "voice_check":"声音 说话人",
           "written_cut":"切镜", "duration_over":"拆镜", "source_duration":"源片 时长",
           "unresolved_feedback":"返修", "not_ready":"参考图 版本"}
_AV = {"source":"源片", "voice":"音色", "speech":"配音", "camera":"运镜", "motion":"动作",
       "rhythm":"节奏", "acting":"表演", "sound":"音效"}
_SKIP = set("人物 画面 镜头 分镜 只有 需要 使用 之前 一个 当前 确认 看到 保留 先看 同一 方向 位置 修改 前后 一致 关系 观众".split())
_CRAFT = set(("原意 返修 连戏 衔接 反应 听者 起幅 落幅 视线 手指 握持 接触 手势 重心 反光 玻璃 阴影 "
              "眼神 景深 遮挡 透视 灯光 发光 反射 局部 过渡 动作 表演 运镜 取景 构图 段落 跳轴 推镜 跟拍 "
              "近景 远景 反打 转身 回头 造型 侧脸 肤色 字幕 节奏 情绪 声源 声音 音效 旁白 环境声 音色 表情 "
              "呼吸 道具 持物 主体 角色 背景 识别 听感 反解 字体 品牌 色调 真实感 机位 口播 配音").split())
_SYNONYMS = ((r"手指|拇指|指尖|手背|指节","手指 手部 接触"),(r"捏住|握住|攥紧|手持|拿着","持物 抓握 接触"),
             (r"转头|回头|抬眼|对视|目光|望向|回望|回眸","视线 眼神 反应 表演"),(r"光束|投影|亮灯|灯塔|光照","光线 灯光"),
             (r"配音|念白|对白|录音","音色 口型 台词"),(r"对白|对话|接话","听者 反应"),
             (r"玻璃|反光","反射 反光 材质"),(r"换装|衣服|穿着","服装 造型"),(r"嘴型|开口|对话|台词","对白 口型"))


def _related(text):
    return " ".join(words for pattern,words in _SYNONYMS if re.search(pattern,text))


# Map everyday descriptions to searchable craft terms. A match only suggests
# what to inspect. It says nothing about the media or the outcome of a review.
_CUES = (
    # Acting and dialogue
    (r"转过?身|扭头|回过头|转过头|抬起?头", "视线 反应"),
    (r"点头|摇头|愣住|回过神|吓一跳|慢半拍|抢先|没等.{0,6}就", "反应 表演"),
    (r"盯着|看向|[没不]看[他她对]|对方.{0,5}眼|看错方向|往哪看|眼睛|眼珠", "视线 眼神"),
    (r"看对方|面对面|各看各|眼神.{0,4}对不上|对视", "反打 视线 轴线"),
    (r"面瘫|假笑|没演|忍着|生气|克制|看不出.{0,5}情绪|演得|(?:脸|表情|眼神).{0,4}(?:僵|假|不自然)", "微表情 表演"),
    (r"哭|流泪|抽泣|眼泪", "哭戏 表情 情绪"),
    (r"听完|听见|说完|接话|听的人|说话的人|先开口", "听者 反应 对白"),
    (r"嘴唇|张嘴|对嘴|嘴形|嘴巴|唇形|唇动|嘴.{0,2}动|动嘴", "口型"),
    (r"声画|音画|(?:声音|配音|人声|台词).{0,6}(?:不同步|对不上|错位)", "同步 口型 声音"),
    (r"说不完|念不完|来不及说|语速|[说读念]得?(?:太|很)[快慢]", "台词 时长 语速"),
    (r"同(?:时|一时刻).{0,5}(?:开口|说话)|抢话|(?:人声|对白|台词).{0,6}叠", "对白 叠声"),
    (r"(?:话|说|讲|嘴).{0,6}停|停嘴|停手", "口型 停顿 动作"),
    # Voice and mix
    (r"人声|原声|说话声", "人声 音轨"),
    (r"样音|声线|声音样本|借(?:声音|音色|原声)|模仿.{0,5}声", "音色参考 录音 角色声音"),
    (r"轻声|尾音|吞字|吃字|低声|静音段|静默|剪.{0,4}停顿|话.{0,5}空隙", "停顿 尾音 低声"),
    (r"两[道遍层个].{0,3}(?:人声|声音)|重声|回声|叠.{0,5}(?:说|唱|念)|听.{0,4}两遍", "重声 两层人声 音轨"),
    (r"风声|底噪|杂音|背景声|忽大忽小|环境音|噪音", "环境声 背景声 底噪"),
    (r"脚步|关门声|碰撞声|拍手|声音.{0,6}(?:早|晚|慢|快)", "动作音效 同步"),
    (r"说话|讲话|念的|开口|台词", "说话人 对白"),
    (r"说了两遍|叠声|(?:人声|配音|录音).{0,8}(?:重了|变成两个|像两个人|一起说)", "两层人声 重声"),
    (r"(?:听|接|打)电话|电话.{0,3}(?:里|中|声|那头|对面)|画外|镜头外|画面外.{0,5}(?:声|电话|说)|不在画面|没出镜|内心.{0,2}(?:话|声)", "画外音 口型 声源"),
    (r"听不[清到]|盖住.{0,3}声|(?:声|音乐|配乐).{0,4}盖住|太响|音量", "对白 人声 试听"),
    (r"音乐|背景乐|节拍|卡点|鼓点", "配乐 节拍 剪点"),
    # Cutting, blocking and continuity
    (r"最后一[帧幅]|末帧|结尾那一帧", "尾帧 落幅"),
    (r"第一[帧幅]|开头那一帧", "首帧 起幅"),
    (r"接上(?:一段|一镜|段|镜|来)|接着上|接最后一帧|接着拍|接着演|往下拍|续上|补拍|续一段", "续拍 衔接"),
    (r"手持.{0,2}(?:拍|镜|机位|摄影)|晃动|抖动|太晃|镜头.{0,4}(?:动了|没跟)", "运镜 机位"),
    (r"绕着|围着|环拍|旋转.{0,3}(?:相机|机位|镜头)|相机.{0,4}(?:转|绕)", "环绕 运镜 自转"),
    (r"重演|又(?![听说看]).{0,6}了一遍|又[走做演放拍]一遍|重复.{0,4}(?:播|动作)|又来一次", "重放 续拍 动作阶段"),
    (r"切回来|切回去|一切镜|换个角度|瞬移|位置.{0,3}(?:跳|变|不对|对不上)", "走位 人物位置 站位"),
    (r"横版|竖版|横转竖|竖转横|画面.{0,4}裁|出画|跑出画面", "画幅 裁切 运动范围"),
    (r"偏[黄蓝红绿紫色]|发[黄青蓝绿]|一冷一暖|色温|白平衡|色差", "偏色 白平衡 曝光"),
    # Prop, costume and actor continuity
    (r"(?:人|演员|群演|路人).{0,5}(?:多了|少了|多出|不见|消失|去掉)|(?:多了|少了|去掉).{0,5}(?:人|演员)", "人数 群像 登场"),
    (r"两只手|空出手|腾出手|第三只手|双手", "双手 抓握"),
    (r"手[里中]|拿着|拿的|握着|[左右]手拿|捧着|提着|端着", "持物 道具"),
    (r"换(?:了|到|另)?[左右只]?手|左手.{0,12}右手|右手.{0,12}左手", "换手 双手 持物"),
    (r"拿起|伸手|捏|(?<![把掌])握|抓住|碰到|穿模|摸到|手掌", "手指 接触"),
    (r"重量|太重|很重|这么重|吃力|费劲|费力|搬不动|轻飘飘", "受力 重量 吃力"),
    (r"悬在|漂着|浮空|飘着|掉下|往下掉|松开|松手", "悬空 重力 支撑"),
    (r"递给|递过|递出|接过|接住|交到", "递物 持物 递交"),
    (r"不翼而飞|突然.{0,3}(?:没了|不见|消失)", "道具 连戏 物件"),
    (r"凭空|多出|少了[一两]|变成两|莫名多|又满了|又空了", "数量 物品 凭空"),
    (r"左边|右边|左右.{0,3}(?:反|换)|[往朝向][左右]|方向.{0,3}(?:错|反)|越轴|走反|反方向|跑反", "走位 轴线 方位"),
    (r"换人|变了个人|不像同一|脸变|脸不|长相|发型|衣服|衣领|换衣|发色|保持.{0,4}(?:人物|主角|长相)", "造型 身份"),
    (r"忽远忽近|大小不|变大|变小|尺寸不|比例不", "大小 参照物 尺度"),
    (r"脚[底下]|鞋底|贴上去|白边|像抠|抠图|不着地", "换景 贴合 地面 轮廓"),
    (r"穿帮|接不上|接不起来|上一镜.{0,16}(?:变了|不见|没了)|前后.{0,6}(?:对不上|不一致)", "连戏 衔接"),
    # Product and graphic details
    (r"金额|售价|优惠|原价|价格|折扣|到手价|划线价|打折", "原价 到手价 优惠 条件"),
    (r"充电口|插孔|插槽|转.{0,3}一圈|转到背面|接口.{0,4}(?:位置|变形)", "接口 部件 结构 自转"),
    (r"牌子|商标|包装|瓶身|标签|条码|小字|标志|标识", "包装 标识 小字"),
    (r"好处|功效|宣传|卖点|看不出.{0,4}效果", "卖点 功能 证据"),
    (r"按钮|按下|操作完|进度条|按键", "操作 反馈 功能"),
    (r"看不清.{0,6}字|看不完|来不及看|字太[小快]|路牌|字改掉|字糊", "文字 阅读 字幕"),
    (r"挡脸|[压挡遮]住.{0,3}脸|字幕.{0,5}(?:挤|遮|跳|挡|压)", "挡脸 字幕 避让"),
    (r"字.{0,8}(?:闪过|太快)", "文字 读完 阅读"),
    (r"(?:张图|参考图|张照片).{0,8}(?:只|别|不要)|只[借用要].{0,5}(?:构图|姿势|颜色|姿态|配色|画风)", "参考图 提取 忽略 多图参考"),
    # Finish and revisions
    (r"色偏|肤色.{0,5}(?:假|白|黄|暗|脏)|脸色|过曝", "肤色 校正 曝光"),
    (r"皮肤|磨皮|毛孔|蜡像脸|脸.{0,5}(?:太假|很假|像蜡)", "肤质"),
    (r"灯光|灯亮|亮灯|灯灭|灯暗|灯.{0,2}亮起", "灯光 光线"),
    (r"影子|投下的影|光源", "阴影 灯光"),
    (r"水滴|水珠|雨滴|泪珠|滴落", "液滴"),
    (r"只改一句|换一句|改一句|换台词|改台词", "局部修改 原句 台词"),
    (r"返修范围|局部修改|(?:其他|其余|别的).{0,4}[不别]动|只改.{0,14}(?:错字|别动)", "局部返修 局部修改"),
    (r"没过审|审不通|审核.{0,3}(?:失败|被拒)|被退回", "审核 返工 修正"),
    (r"助手|智能体|派给|交给谁|谁负责|接手", "智能体 交接 负责人"),
    (r"过期.{0,3}(?:回复|回报)|上一轮|前一轮|旧回复|上一版.{0,5}回", "轮次 旧回复 交接"),
    (r"选稿|挑稿|选哪一?[版稿]|选.{0,5}(?:稿|版本)|哪一?[版稿].{0,4}更好", "多稿 择优 候选 比较"),
)


_QUESTION_TERMS = set((
    "气口 口型 读时 录音 声轨 试听 重音 配乐 光源 曝光 材质 轮廓 发丝 纹理 时长 肤质 缩放 "
    "尾帧 首帧 续拍 跨镜 节拍 换景 音轨 换手 参考图 提取 忽略 轴线 余量 走位 转场 返工 "
    "漏帧 丢帧 掉帧 空镜 裁切 特写 分段 时窗 交接 回报 回执 审核 验收 依赖 上游 底稿 选稿"
).split())
_WEAK = _SKIP | {"手机", "电脑", "时间", "地点", "日期", "问题", "方法", "信息", "电话"}
_VIDEO_CUES = {"对白", "表演", "视线", "运镜", "动作", "剪辑", "尾帧", "持物", "局部返修",
               "液滴", "阴影", "口型", "走位", "重力", "功能", "说话人", "接触", "连戏", "微表情"}


def _question(focus, dictionary):
    """Expand explicit questions only. The automatic shot pass keeps its own evidence."""
    # Preserve a requested keyword, but ignore incidental nouns inside a sentence.
    words = {w for w in re.findall(r"\w+(?:-\w+)*", focus) if len(w) > 1 or w == focus}
    # A change of phone or watch is not a prop changing hands.
    focus = re.sub(r"换(了|到)?(?=手[机表套])", " ", focus)
    direct = {term for term in dictionary | _QUESTION_TERMS if term in focus}
    cues = {word for pattern, terms in _CUES if re.search(pattern, focus) for word in terms.split()}
    primary = (direct - _WEAK) | words | cues
    if "连戏" in primary and re.search("雨|雪|干了|湿|天气|积水", focus):
        primary.update(("天气", "湿面"))

    if re.search("读不完|没读完|来不及读|字.{0,10}没看完", focus):
        if re.search("字|片头|片尾|海报|标题|卡片", focus):
            primary.update(("文字", "读完", "阅读"))
        else:
            primary.update(("台词", "时长", "语速"))
    # Hand-held camera work does not imply an actor holding a prop.
    objects = re.sub(r"手持(?=.{0,2}(?:拍|镜|机位|摄影))", "", focus)
    secondary = set(_related(objects).split())
    if re.search("只改|只修|只换", focus):
        secondary.update(("返修", "局部"))
    if "重量" in cues:
        # Prioritize how much effort is visible over prop inventory.
        primary.difference_update(("持物", "道具"))
        secondary.update(cues & {"持物", "道具"})
    # Do not mistake room tone for the visual background, or a skin
    # texture question for a request about arbitrary materials.
    if "背景声" in primary or re.search("背景(?:音乐|乐|音|噪)", focus):
        primary.discard("背景")
    if "肤质" in primary:
        primary.discard("质感")
    return primary, secondary - primary


def _terms(row, plan):
    still=plan["workflow"]=="image"
    refs=row["refs"]+([] if still else row.get("media",[]))
    content=[row[key] for key in ("intent","action","entry")]
    background=[row["scene"],row["scale"],*(i.get("extract","") for i in refs)]
    topics=[_TOPICS[i["code"]] for i in plan["issues"] if i["shot"]==row["id"] and i["code"] in _TOPICS]
    topics.extend(directing.ROLES.get(r["role"],_AV.get(r["role"],"")) for r in refs)
    if not still:
        content.extend([row["exit"],row["sound"],row["listener"]])
        background.append(row["camera"])
        content.extend(line["listener"] for line in row.get("lines",[]))
        if row.get("lines") or row["dialogue"]:
            topics.extend(["对白","听者","口型"])
        if row["join"]=="tail":
            topics.extend(["尾帧","衔接"])
    if row["decision"]!="skip" and row["fix"]:
        topics.append("返修")
        content.extend([row["fix"],row["evidence"]])
    return methods._norm(" ".join(content)),methods._norm(" ".join(topics)),methods._norm(" ".join(background))


def _rank(entries, primary, secondary, explicit, tags):
    """Prefer direct matches in tags and titles. Do not score fragments of filler text."""
    words=primary|secondary
    catalogue=[]
    common=Counter()
    for item in entries:
        if explicit and methods._norm(item["id"]) == explicit:
            return [(1000, item, [item["id"]])]
        title=methods._norm(item["title"])
        fields=methods._norm(item.get("check",item.get("usage","")))
        labels={methods._norm(t) for t in tags(item)}
        weights={}
        for word in words:
            strength=4 if word in labels else 3 if word in title else 1 if word in fields else 0
            if strength:
                weights[word]=strength
        common.update(weights.keys())
        if weights:
            catalogue.append((item,weights))
    result=[]
    for item,weights in catalogue:
        matches=[]
        for t,v in weights.items():
            weight=v*(4 if t in primary else 2 if explicit else 1)*min(5,len(t))*(1 if common[t]>20 else 2)
            matches.append((weight,t))
        selected=[]
        for weight,t in sorted(matches,key=lambda a:(-a[0],-len(a[1]),a[1])):
            if not any(t in word or word in t for _,word in selected):
                selected.append((weight,t))
                if len(selected)>=3:
                    break
        if selected:
            result.append((sum(v for v,_ in selected),item,[t for _,t in selected]))
    return sorted(result,key=lambda r:-r[0])


def _medium(workflow, words):
    # A visual term can refer to an actor, a poster or an animated logo.
    # Prefer the declared format and the director's wording, without excluding
    # a useful still reference in a live-action shot.
    if workflow == "image":
        return "image"
    if re.search("动效|动图|动画标识|标志动画|片头包装|动态图形|转场特效|logo", words):
        return "motion"
    if re.search("海报|平面|修图|排版|封面|头像|人像精修|插画|图片|静帧|美工", words):
        return "image"
    return "video"


def _scope(view, x, options):
    """Share shot identity, still-frame filtering and opt-in decisions across both lookups."""
    required = {"project", "episode", "shot"}
    need(isinstance(x, dict) and set(x) <= required | options
         and all(isinstance(x.get(k), str) and x[k].strip() for k in required),
         "请选择项目、剧集和镜号，再查找本镜方法。")
    # A supplied version is a guard on the current plan, never a request for history.
    plan = directing.preview(view, {k: x[k] for k in ("project", "episode", "sheet") if k in x})
    row = next((r for r in plan["sheet"]["rows"] if r["id"] == x["shot"]), None)
    need(row, "请确认当前镜号。")
    version = x.get("version", plan["version"])
    need(type(version) is int and version == plan["version"] and x.get("base", plan["base"]) == plan["base"],
         "本镜底稿已变化，请重新核对并复制提问。")
    checks, source = techniques.get()
    rows = methods.search({})
    pool = [item for item in rows["items"] if item["action"] in ("参考", "检查", "验收")]
    if plan["workflow"] == "image":
        checks = [c for c in checks if c["type"] == "image"]
        still_ids = {c["id"] for c in checks}
        pool = [item for item in pool if not item["checks"] or still_ids.intersection(item["checks"])]
    return plan, row, checks, source, pool, rows["status"]


def index(view, x):
    """CLI only. Browse by group, then title, then a single exact, in-scope ID."""
    plan, _, checks, source, pool, status = _scope(view, x, {"group", "id", "version", "base"})
    kinds = {"image": "图片", "video": "视频", "motion": "动效"}
    groups = {}
    for c in checks:
        groups.setdefault(kinds[c["type"]] + "/" + c["topic"], []).append(c)
    for m in pool:
        groups.setdefault("方法/" + m["category"], []).append(m)
    result = {k: plan[k] for k in ("project", "episode", "base", "version", "workflow")}
    result.update(shot=x["shot"], checkSource=source, methodStatus=status)
    if "group" not in x:
        need("id" not in x, "请先指定本镜目录中的分类。")
        return dict(result, groups={name: len(items) for name, items in groups.items()})
    group = x["group"]
    need(isinstance(group, str) and group in groups, "请核对本镜目录中的分类。")
    if "id" not in x:
        return dict(result, group=group, titles={i["id"]: i["title"] for i in groups[group]})
    item = next((i for i in groups[group] if i["id"] == x["id"]), None)
    need(item, "请核对当前分类中的完整编号。")
    keys = ("action", "usage", "reason") if "action" in item else ("check", "boundary")
    return dict(result, group=group, item={k: item[k] for k in ("id", "title", *keys)})


def preview(view, x):
    plan, row, checks, source, pool, status = _scope(view, x, {"sheet", "focus"})
    focus=x.get("focus","")
    need(isinstance(focus,str) and len(focus)<=120 and (not focus.strip() or methods._text(focus,120)),
         "本镜问题请限制在 120 字内。")
    focus=methods._norm(focus.strip())
    content,topics,background=_terms(row,plan)
    chosen={i["id"] for i in row["checks"]}
    dictionary=_CRAFT|{methods._norm(t) for c in checks for t in c["tags"] if len(t)>1}
    if focus:
        primary, secondary = _question(focus, dictionary)
    else:
        primary={w for w in dictionary if w in content}-_SKIP
        secondary=(set((topics+" "+_related(content)).split())|{t for t in dictionary if t in background})-primary-_SKIP
    medium=_medium(plan["workflow"],focus or content)
    if medium == "video" and "读完" in primary and re.search("大字|字卡|片头|片尾", focus):
        medium = "motion"
    best=_rank(checks,primary,secondary,focus,lambda c:c["tags"])
    if medium=="video" and (not focus or _related(focus) or primary & _VIDEO_CUES):
        best.sort(key=lambda r:-r[0]*{"video":4,"image":2,"motion":1}[r[1]["type"]])
    elif medium!="video":
        best.sort(key=lambda r:-r[0]*(3 if r[1]["type"]==medium else 1))
    found=[dict(id=c["id"],type=c["type"],title=c["title"],matched=why,selected=c["id"] in chosen)
           for _,c,why in best[:5]]
    related={c["id"]:c["matched"] for c in found}
    suggested=_rank(pool,primary,secondary,focus,lambda item:[])
    # A link is useful evidence, but broad directories must not outrank a specific title.
    links=[]
    def score(hit):
        points,item,why=hit
        if methods._norm(item["id"]) == focus:
            return points
        affinity=_medium(plan["workflow"],item["title"])
        bonus=sum(9-n for n,k in enumerate(related) if k in item["checks"])
        penalty = 4 if affinity=="motion" and medium!="motion" else 2 if affinity=="image" and medium=="video" else 1
        return (points+min(16,bonus))/penalty
    for _,item,why in sorted(suggested,key=score,reverse=True)[:4]:
        links.append((item,why,"方法文字"))
    if len(links)<4:
        seen={item["id"] for item,_,_ in links}
        for item in pool:
            if item["id"] in seen:
                continue
            hit=next((k for k in related if k in item["checks"]),None)
            if hit:
                links.append((item,related[hit],"关联专项"))
                if len(links)==4:
                    break
    notice = ("根据关键词和常用说法匹配，请核对适用范围后手动加入。"
              if focus else "根据本镜文字、素材用途和检查提示匹配。打开条目核对适用范围后再决定，不自动加到分镜或全局。")
    return dict(project=x["project"],episode=x["episode"],shot=x["shot"],base=plan["base"],
                methods=[dict(id=i["id"],title=i["title"],category=i["category"],action=i["action"],
                              matched=why,via=via) for i,why,via in links],
                checks=found,checkSource=source,methodStatus=status,
                notice=notice)
