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


def preview(view, x):
    need(isinstance(x,dict) and set(x)<={"project","episode","shot","sheet","focus"}
         and all(isinstance(x.get(k),str) and x[k].strip() for k in ("project","episode","shot")),
         "请选择项目、剧集和镜号，再查找本镜方法。")
    focus=x.get("focus","")
    need(isinstance(focus,str) and len(focus)<=120 and (not focus.strip() or methods._text(focus,120)),
         "本镜问题请限制在 120 字内。")
    focus=methods._norm(focus.strip())
    plan=directing.preview(view,x)
    row=next((r for r in plan["sheet"]["rows"] if r["id"]==x["shot"]),None)
    need(row,"请确认当前镜号。")
    content,topics,background=_terms(row,plan)
    checks,source=techniques.get()
    if plan["workflow"]=="image":
        checks=[c for c in checks if c["type"]=="image"]
    rows=methods.search({})
    chosen={i["id"] for i in row["checks"]}
    dictionary=_CRAFT|{methods._norm(t) for c in checks for t in c["tags"] if len(t)>1}
    if focus:
        primary={w for w in dictionary if w in focus}|set(focus.split())
        secondary=set(_related(focus).split())-primary
    else:
        primary={w for w in dictionary if w in content}-_SKIP
        secondary=(set((topics+" "+_related(content)).split())|{t for t in dictionary if t in background})-primary-_SKIP
    medium=_medium(plan["workflow"],focus or content)
    best=_rank(checks,primary,secondary,focus,lambda c:c["tags"])
    if medium=="video" and (not focus or _related(focus) or re.search("对白|表演|视线|运镜|动作|剪辑",focus)):
        best.sort(key=lambda r:-r[0]*{"video":4,"image":2,"motion":1}[r[1]["type"]])
    elif medium!="video":
        best.sort(key=lambda r:-r[0]*(3 if r[1]["type"]==medium else 1))
    found=[dict(id=c["id"],type=c["type"],title=c["title"],matched=why,selected=c["id"] in chosen)
           for _,c,why in best[:5]]
    related={c["id"]:c["matched"] for c in found}
    pool=[item for item in rows["items"] if item["action"] in ("参考","检查","验收")]
    if plan["workflow"]=="image":
        still_ids={c["id"] for c in checks}
        pool=[item for item in pool if not item["checks"] or still_ids.intersection(item["checks"])]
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
    return dict(project=x["project"],episode=x["episode"],shot=x["shot"],base=plan["base"],
                methods=[dict(id=i["id"],title=i["title"],category=i["category"],action=i["action"],
                              matched=why,via=via) for i,why,via in links],
                checks=found,checkSource=source,methodStatus=rows["status"],
                notice="根据本镜文字、素材用途和检查提示匹配。打开条目核对适用范围后再决定，不自动加到分镜或全局。")
