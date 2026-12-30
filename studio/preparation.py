"""Plan the next local step and verify a returned segment sheet. No executor or network."""
from __future__ import annotations

import json
import re
from decimal import Decimal

from . import backup, bindings, directing, handoff, selection, delivery, rehearsal
from .directing import need

INTENTS = {"continue":"继续本镜", "outline":"只梳理剧情", "storyboard":"只做分镜", "assets":"只核对素材",
           "analysis":"只分析参考","adapt":"整理改编方案",
           "prompt":"整理提示词", "review":"审阅现有结果", "revision":"按意见返修"}
_FIELDS = {"schema":"格式", "project":"项目", "episode":"剧集", "clip":"片段", "version":"底稿版本",
           "mode":"制作模式", "basis":"编排依据", "template":"编号格式", "model":"模型偏好", "goal":"交付物",
           "ratio":"画幅", "seconds":"总时长", "shots":"镜号和时窗", "fromClip":"尾帧来源", "placement":"场面调度",
           "images":"图片顺序", "videos":"视频顺序", "audio":"音频顺序", "usage":"用途、绑定和时窗",
           "prompt":"提示词正文", "revisions":"返修底版与范围", "selection":"导演选稿依据",
           "confirmed":"本地确认状态", "platformAuthorized":"执行边界"}
_ARRAYS = {"image":"images", "video":"videos", "audio":"audio"}
_NOTE = "仅在本机核对已登记的文字与版本。模型为偏好，未核实平台资源、权限、价格或成片效果。"


def _packet(project, plan, clip, notation, choice):
    """Rebuild the reference map from the same spans used by the preview."""
    sheet = plan["sheet"]
    still = sheet["goal"] == "image"
    lookup = {r["id"]:r for r in sheet["rows"]}
    orders = {"image":clip["referenceOrder"], "video":[], "audio":[], **clip.get("mediaOrder",{})}
    uses, positions, spans = [], [], []
    separator = "_" if notation == "underscore" else ""
    for span in clip["spans"]:
        sid = span["shot"]
        row = lookup[sid]
        spans.append(dict(shot=sid,start=span["start"],end=span["end"]))
        positions.append(dict(shot=sid,scene=row["scene"],opening=row["entry"],closing="" if still else row["exit"]))
        for ref in (*span["refs"],*span.get("media",[])):
            kind = ref.get("kind","image")
            token = "@" + bindings.KINDS[kind] + separator + str(ref["index"])
            use = {k:ref.get(k,"") for k in ("key","role","owner","extract","ignore")}
            if not still:
                use.update({k:ref[k] for k in ("start","end","offset") if ref.get(k) is not None})
            uses.append(dict(shot=sid,token=token,kind=kind,**use))
    text = clip["prompt"]
    revisions = [dict(shot=sid, **{k:lookup[sid][k] for k in ("target","priority","evidence","keep","fix")})
                 for sid in clip["revisionTargets"]]
    pick = {k:choice[k] for k in ("id","winner","state")} if choice else None
    if separator:
        text = re.sub(r"(?m)^@(图片|视频|音频)(\d+) ",r"@\1_\2 ",text)
    # All tokens have one source, possibly shared across several shots.
    mapped = [u["token"] for u in uses]
    valid = (bindings.TOKEN.findall(text) == mapped and all(
        list(dict.fromkeys(u["key"] for u in uses if u["kind"] == kind)) == order
        for kind,order in orders.items()))
    packet = dict(schema=1,project=project["id"],episode=plan["episode"],mode=project["mode"],
                  clip=clip["id"],version=plan["version"],basis=directing.digest([plan["base"],plan["signature"]]),
                  confirmed=plan["confirmed"],goal=sheet["goal"],template=notation,
                  model=project["prefs"]["image" if still else "video"],ratio=sheet["ratio"],
                  seconds=clip["seconds"],shots=spans,fromClip=clip["dependsOn"],placement=positions,
                  prompt=text,usage=uses,revisions=revisions,selection=pick,platformAuthorized=False,
                  **{_ARRAYS[k]:v for k,v in orders.items()})
    return packet, valid


def _compare(got, expected):
    if isinstance(got, str):
        need(0 < len(got) <= 1_700_000, "请粘贴本地片段核对稿，过长内容请分段。")
        try:
            got = json.loads(got,object_pairs_hook=backup._unique_object)
        except (ValueError,RecursionError):
            raise ValueError("请粘贴完整的核对稿 JSON，不能有重复字段或代码围栏。") from None
    need(isinstance(got,dict), "请提供一份本地片段核对稿。")
    # A browser emits 1 for 1.0. A Boolean must never pass as a time or integer.
    def same(a,b):
        if type(b) in (float,int):
            return type(a) in (float,int) and a == b
        if type(a) is not type(b):
            return False
        if isinstance(b,dict):
            return a.keys()==b.keys() and all(same(a[k],b[k]) for k in b)
        if isinstance(b,list):
            return len(a)==len(b) and all(same(x,y) for x,y in zip(a,b))
        return a == b
    errors = []
    if set(got) - set(_FIELDS):
        errors.append("含核对稿之外的字段，请移除无关信息。")
    for key, name in _FIELDS.items():
        if key not in got or not same(got[key],expected[key]):
            message = name + ("有变化" if key in got else "缺失")
            if key in _ARRAYS.values() and isinstance(got.get(key),list):
                before, after = expected[key], got[key]
                n = next((i for i,(x,y) in enumerate(zip(before,after)) if x!=y), min(len(before),len(after)))
                message += f"，请从第 {n+1} 项核对"
            errors.append(message + "。")
    return {"same":not errors,"differences":errors}


def _blocks(clip, issues):
    return [i for s in clip["shots"] for i in issues.get(s,[]) if i["level"]=="block"]


def _stages(plan, issues):
    """Dependency groups are for preparing text. They never imply footage is ready."""
    depth, result, stopped = {}, [], set()
    for clip in plan["clips"]:
        cid = clip["id"]
        previous = next(iter(clip["dependsOn"]),None)
        depth[cid] = 1 + depth.get(previous,0)
        faults = _blocks(clip,issues)
        if faults or previous in stopped:
            stopped.add(cid)
        mark = "missing" if faults else "upstream" if previous in stopped else "tail" if previous else "independent"
        result.append(dict(id=cid,shots=clip["shots"],seconds=clip["seconds"],after=previous,
                           group=depth[cid],state=mark,blockers=len(faults)))
    return result


def _route(p, shot, plan, clip, intent, active, choice, issues, upstream):
    sid = shot["id"]
    jobs = {j["key"]:j for j in p["jobs"]}
    selected = [jobs[k] for k in shot["jobs"] if k in jobs and jobs[k].get("active",True)
                and (plan["workflow"] != "image" or jobs[k].get("kind") == "image")]
    pending = [j["key"] for j in selected if (j.get("phase") in ("pending","submitting","saving","unknown")
               or j.get("progress") in ("pending","submitting","saving","unknown")
               or j.get("needsWriteBack") or j.get("artifactKnown") is False)]
    row = next(r for r in plan["sheet"]["rows"] if r["id"]==sid)
    blockers = _blocks(clip,issues)
    def step(stage, title, why, action, source=sid):
        return dict(stage=stage,title=title,reason=why,action=action,shot=source,
                    waiting=pending,requested=intent,intent=INTENTS[intent])
    if active:
        if active["stale"]:
            return step(active["stage"],"先核对原交接",active["next"],"handoff")
        if intent not in ("continue",active["stage"]):
            return step(active["stage"], "已有交接 · "+active["label"],
                        "「"+INTENTS[intent]+"」尚未开始。先核对当前交接。若要换方向，撤回后再建立新任务。","handoff")
        return step(active["stage"],active["stateLabel"]+" · "+active["owner"],active["next"],"handoff")
    if plan["writeBlock"]:
        return step("storyboard","先恢复镜头清单",plan["writeBlock"],"refresh")
    if pending and intent=="continue":
        return step("review","先查原任务","、".join(pending)+" 尚未核实结果。继续只查已有进度，避免重复发起。","shot")
    if choice and choice["state"]!="active" and intent in ("continue","prompt","revision"):
        if choice["review"]:
            return step("review","先看改稿差异",choice["review"][0]["message"],"selection")
        return step("storyboard","先核对本集选稿",choice["notice"],"selection")
    if intent in ("analysis","adapt"):
        if not row["refs"] and (plan["workflow"]=="image" or not row.get("media")):
            return step(intent,"先明确参考来源","请限定本镜引用的素材与用途，避免把参考分析当成新拍摄方案。","refs")
        return step(intent,INTENTS[intent],"按版本区分已观察事实和推断，参考资料不代表可复制或发布。","handoff")
    if intent in ("outline","storyboard","assets"):
        return step(intent,INTENTS[intent],"只整理当前阶段的文字和问题，不扩大到其他交付物。","handoff")
    item=None
    if plan["workflow"]!="image" and p.get("mode")=="production":
        item=next((s for s in delivery.summarize(p,plan["episode"])["shots"] if s["id"]==sid),None)
    key=item.get("job") if item else None
    if intent=="review":
        if item:
            if not key or key not in jobs or not bindings.verifiable(jobs[key]) or not item["produced"]:
                note="；".join(item["reasons"]) if item else "尚未登记本镜样片。"
                return step(intent,"先核对当前样片",note+" 可单独审核现有素材，分镜或参考视频不计作样片。","shot")
            return step(intent,"审阅 "+key,"请对照原意看片，记录时间点与可观察的依据。","shot")
        if not any(bindings.verifiable(j) for j in selected):
            return step(intent,"先取得待审版本","目前无可核验产出。可对照原稿，不能代替实际看片。","shot")
        return step(intent,"对照原意看片","在镜头工作台选准版本，写下时间点和画面依据。","shot")
    text_revision = choice and choice["edits"] and not row["target"]
    # Resolve several current versions exactly as the episode delivery view does.
    # A local note must not overrule a platform rejection or invent an approved take.
    revise = any(j.get("review")=="revise" or "reject" in (j.get("decision"),j.get("localChoice"))
                 for j in selected if not item or not delivery.output_video(j))
    if item and intent=="continue" and item["state"] in ("check","unknown","pending"):
        evidence=next((e for e in item["evidence"] if e["key"]==key),{})
        if not key or not bindings.verifiable(jobs[key]) or item["state"]=="unknown" or "reject" in (
                evidence.get("decision"),evidence.get("localChoice")):
            return step("review","先核对当前版本","；".join(item["reasons"]),"shot")
        if "revise" in (evidence.get("review"),evidence.get("feedbackVerdict")):
            revise=True
        else:
            return step("review","先核对样片依据","；".join(item["reasons"]),"shot")
    if not text_revision and (intent=="revision" or (intent=="continue" and row["decision"]=="none" and revise)):
        if row["decision"]!="adopt":
            return step("revision","限定本次返修","先指定返修底版、问题证据、保留和只改。","revision")
    if blockers:
        first=next((i for i in blockers if i["shot"]==sid),blockers[0])
        stage={"refs":"assets","revision":"revision","checks":"review"}.get(first["field"],"storyboard")
        return step(stage,"先补 "+first["shot"]+" 的缺口",first["message"],"issue",first["shot"])
    if upstream:
        first=upstream[0]
        return step("storyboard","先核对上游 "+first["shot"],"本段依赖上游尾帧。"+first["message"],"issue",first["shot"])
    if plan["state"]=="unsaved" or plan["outdated"]:
        return step("storyboard","先保存本次编排","让后续工作引用这份原稿，旧版仍可对照。","save")
    if choice and choice["edits"] and intent in ("continue","revision"):
        return step("revision","按选稿意见返修","核对保留项和修改范围，可将本镜意见交给智能体。","handoff")
    if intent=="continue" and any(j.get("phase")=="done" and not j.get("review") for j in selected
                                   if not item or not delivery.output_video(j) or j["key"]==key):
        return step("review","先审已有版本","当前有产物尚未审核，先确认画面或声音是否符合原意。","shot")
    if plan["blockers"]:
        return step("storyboard","检查本集待补项","本段已编排，其他镜头仍有阻塞。可先交接本镜文字工作。","issues")
    if not plan["confirmed"]:
        return step("review","核对本地底稿","复看素材、计时和保留项。底稿确认不包含平台操作。","confirm")
    return step("revision" if intent=="revision" else "prompt","交给智能体复核",
                "本地底稿已确认。用原镜号和段内编号传递要求，收回结果后逐项验收。","handoff")


def _balance(plan, clip, sid):
    """Offer a reversible, same-segment exchange. Never shorten an unmeasured performance."""
    if plan["workflow"]=="image" or plan["totalSeconds"] is None:
        return None
    rows = {r["id"]:r for r in plan["sheet"]["rows"]}
    if not any(i["shot"]==sid and i["code"] in ("timing_short","line_timing") for i in plan["issues"]):
        return None
    estimates = {t["shot"]:t.get("minimumSeconds") for t in plan["timing"]}
    length = Decimal(str(rows[sid]["seconds"]))
    extra = Decimal(str(estimates.get(sid) or 0))-length
    if extra <= 0 or any(i.get("code") in ("line_short","voice_review","line_overlap") and i["shot"]==sid for i in plan["issues"]):
        return None
    if plan["blockers"] or any(r.get("role")=="end" for r in rows[sid]["refs"]):
        return None
    for donor in sorted((s for s in clip["shots"] if s!=sid),key=lambda k:abs(clip["shots"].index(k)-clip["shots"].index(sid))):
        r = rows[donor]
        floor = estimates.get(donor)
        if not floor or any(i["shot"]==donor and i["code"] in ("voice_review","line_short","line_overlap") for i in plan["issues"]):
            continue
        before = Decimal(str(r["seconds"]))
        # Time marks and trims may require explicit retiming, independent of dialogue.
        if before-extra < Decimal(str(floor)) or any(ref.get("end") is not None or ref.get("offset") is not None
                or ref["role"] in ("speech","source","sound") for ref in
                [*r["refs"],*r.get("media",[]),*rows[sid]["refs"],*rows[sid].get("media",[])]):
            continue
        return dict(shot=sid,seconds=float(length+extra),fromShot=donor,fromSeconds=float(before-extra),
                    extra=float(extra),floor=floor,
                    note="同段等量调时，总长不变。仅按已填表演估算，请复看两镜、接点和片段划分。")
    return None


def preview(view, x):
    need(isinstance(x,dict) and set(x)<= {"project","episode","shot","intent","notation","packet",
         "sheet","observedChecks","rechecks"} and all(isinstance(x.get(k),str) and x[k].strip()
         for k in ("project","episode","shot")),"请指定项目、剧集、镜号与核对内容。")
    intent, notation = x.get("intent","continue"),x.get("notation","plain")
    need(isinstance(intent,str) and intent in INTENTS and notation in ("plain","underscore"),"请核对目标和编号格式。")
    project=next((p for p in view["projects"] if p["id"]==x["project"]),None)
    need(project is not None,"找不到当前项目。")
    episode=directing._episode(project,x)
    shot=next((s for s in episode["shots"] if s["id"]==x["shot"] and s["id"]!="@unassigned"), None)
    need(shot is not None,"请从本集选择一个有镜号的镜头。")
    plan=directing.build(project,x)
    sid=shot["id"]
    clip=next(c for c in plan["clips"] if sid in c["shots"])
    task=handoff.for_context(project,episode["id"],sid)
    accepted=handoff.latest_accepted(project,episode["id"],sid) if not task else None
    choice=selection.for_context(project,episode["id"],sid)
    packet, valid=_packet(project,plan,clip,notation,choice)
    issues={}
    for issue in plan["issues"]:
        issues.setdefault(issue["shot"],[]).append(issue)
    blockers=_blocks(clip,issues)
    stages=_stages(plan,issues)
    preceding={c["id"]:c for c in plan["clips"]}
    upstream=[]
    prior=clip
    while prior["dependsOn"]:
        prior=preceding[prior["dependsOn"][0]]
        upstream.extend(_blocks(prior,issues))
    route=_route(project,shot,plan,clip,intent,task,choice,issues,upstream)
    if (accepted and intent=="continue" and route["action"] not in ("shot","issue","selection","refresh")
            and plan["state"]!="unsaved" and not plan["outdated"]):
        route.update(stage=accepted["stage"],title="已收下 · "+accepted["label"],
                     reason=accepted["next"],action="handoff")
    if "sheet" in x and plan["state"]=="unsaved" and route["action"] in ("handoff","selection"):
        route.update(stage="storyboard", title="先保存或暂存当前修改", action="save",
                     reason=("当前交接仍以原稿为准。保存新稿后需复核原交接，想保留原依据可先暂存。" if task else
                             "交接与选稿只使用本机已保存的分镜，请先核对这份草稿。"))
    if route["action"]=="issue":
        route["issue"]=next(n for n,i in enumerate(plan["issues"]) if i["shot"]==route["shot"] and i["level"]=="block")
    # Strictly compare any returned text against the saved local version, never against a
    # submitted sheet supplied by the same caller.
    match=None
    if "packet" in x:
        need(not {"sheet","observedChecks","rechecks"}.intersection(x),"回传稿只能与已保存的本地底稿核对。")
        need(plan["version"] and not plan["outdated"] and not plan["writeBlock"],"请先保存当前依据，再核对回传稿。")
        match=_compare(x["packet"],packet)
    return dict(version=plan["version"],base=plan["base"],signature=plan["signature"],state=plan["state"],
                group=stages,active=task,accepted=accepted,selection=choice,route=route,packet=packet,comparison=match,
                complete=bool(valid and not blockers and not upstream and not plan["writeBlock"]
                              and not (choice and choice["state"]!="active")),
                upstream=upstream,canCompare=bool(plan["version"] and plan["state"]!="unsaved"
                                               and not plan["outdated"] and not plan["writeBlock"]),
                mappingValid=valid,confirmed=plan["confirmed"],blockers=blockers,
                balance=_balance(plan,clip,sid),notes=rehearsal.notes(plan,sid),
                trackMap=bindings.track_map(clip,{j["key"]:j for j in project["jobs"]}),
                platformAuthorized=False,notice=_NOTE)
