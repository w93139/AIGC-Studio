"""One editable shot sheet per episode. Compiled text and references share the same bindings.

All writes are made by model.mutate in the workspace transaction. A sheet is a local
production note. No object in this module is a vendor submission or authorization.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import re

from . import bindings, sequence, techniques, performance, references
from .reviews import ReviewIndex

GOALS = {"story": "故事分镜", "video": "视频提示词", "image": "画面设计", "revision": "局部返修"}
ROLES = {"subject": "角色", "look": "造型", "place": "场景", "prop": "道具", "light": "光色",
         "style": "风格", "composition": "构图", "motion": "动作", "start": "首帧", "end": "尾帧",
         "other": "其他"}
FIELDS = {"scene": 120, "scale": 100, "camera": 350, "action": 1500, "sound": 500,
          "speaker": 100, "dialogue": 1200, "listener": 300, "entry": 400, "exit": 400,
          "intent": 400, "keep": 600, "fix": 600, "evidence": 600, "feedbackId": 80,
          "target": 100, "reason": 500}
TIMES = ("seconds", "actionSeconds", "afterSeconds", "reactionSeconds")
ROOT_FIELDS = {"goal", "limit", "targetSeconds", "brief", "ratio", "rows"}
PICKS = {"join": ("cut", "continue", "tail", "separate"), "priority": ("normal", "must", "minor"),
         "decision": ("none", "adopt", "skip")}
LABELS = {"scene": "场次", "scale": "景别", "camera": "运镜", "action": "画面动作", "sound": "声音",
          "dialogue": "对白", "speaker": "说话人", "listener": "听者反应", "entry": "起幅", "exit": "落幅",
          "seconds": "时长", "join": "衔接", "refs": "参考图", "checks": "专项", "target": "底版",
          "fix": "修改项", "keep": "保留项", "evidence": "依据", "intent": "意图", "priority": "优先级",
          "decision": "采纳", "feedbackId": "意见来源", "reason": "判断依据", "actionSeconds": "同步动作",
          "afterSeconds": "后续动作", "reactionSeconds": "反应时长", "lines": "分句对白",
          "media": "视频与音频", "pace": "表演语速"}
ACTIONS = {"plan_save": "保存分镜", "plan_patch": "局部修改分镜", "plan_confirm": "确认本地底稿",
           "plan_revoke": "撤回底稿确认", "plan_restore": "恢复分镜版本"}
DIGEST = re.compile("[a-f0-9]{32}")
RESULT = ("pending", "pass", "revise", "skip")


def need(condition, text="分镜内容有误，请核对后重试"):
    if not condition:
        raise ValueError(text)


def _str(obj, field, length=200, default=""):
    text = obj.get(field, default)
    need(isinstance(text, str) and len(text) <= length and not any((ord(c)<32 and c not in "\n\r\t") or 0xd800<=ord(c)<=0xdfff for c in text),
         "请检查" + LABELS.get(field, field) + f"的内容，最长 {length} 字")
    return text.strip()


def _num(value, minimum=0):
    if value is None or value == "":
        return None
    need(type(value) in (int, float) and minimum <= value <= 86400 and math.isfinite(value),
         "请检查秒数，时长应大于零，动作时长可以为零")
    return value


def _items(obj, name, max_count=64):
    rows = obj.get(name, [])
    need(isinstance(rows, list) and len(rows) <= max_count and all(isinstance(i, dict) for i in rows),
         LABELS.get(name, name) + f"需要列表，最多 {max_count} 项")
    return rows


def digest(content):
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                                     allow_nan=False).encode("utf-8")).hexdigest()[:32]


def _row(row):
    need(not set(row).difference({"id", "refs", "media", "checks", "lines", "pace", *FIELDS, *PICKS, *TIMES}), "镜头含未知字段，请核对数据版本")
    out = dict(id=_str(row, "id", 100), refs=[], checks=[])
    need(out["id"] and out["id"] != "@unassigned", "请先指定真实镜号")
    for k, length in FIELDS.items():
        out[k] = _str(row, k, length)
    for k, opts in PICKS.items():
        out[k] = _str(row, k, 20, opts[0])
        need(out[k] in opts, "请检查" + LABELS[k])
    for k in TIMES:
        out[k] = _num(row.get(k), 0.01 if k == "seconds" else 0)
    lines = performance.normalize(row.get("lines", []))
    if lines:
        out["lines"] = lines
    if sequence.pace(row) != "normal":
        need(not lines, "多句对白请逐句设置语速。")
        out["pace"] = row["pace"]
    seen = set()
    for field in ("refs","media"):
        for ref in _items(row, field):
            allowed = {"key", "role", "extract", "ignore", "owner", "start", "end"}
            media = field == "media"
            if media:
                allowed.update({"kind","offset"})
            need(not set(ref).difference(allowed), "仅接受本项目参考版本、用途和时间说明。")
            key, role = _str(ref, "key", 100), _str(ref, "role", 20)
            kind = _str(ref,"kind",10) if media else "image"
            need(key and role in (bindings.ROLES.get(kind,{}) if media else ROLES), "请指定参考版本和用途")
            need(key not in seen, "同一镜头内不能重复引用同一版本")
            seen.add(key)
            item = dict(key=key,role=role,extract=_str(ref,"extract",500),ignore=_str(ref,"ignore",500))
            owner = _str(ref,"owner",100)
            a, b = _num(ref.get("start")), _num(ref.get("end"))
            # Omit defaults from old rows so existing approvals keep their original signature.
            if media or owner:
                item["owner"] = owner
            if media or a is not None or b is not None:
                item.update(start=a,end=b)
            if media:
                item.update(kind=kind,offset=_num(ref.get("offset")))
            out.setdefault(field,[]).append(item)
    for item in _items(row, "checks", 24):
        need(not set(item).difference({"id","result","note"}))
        key, result = _str(item, "id", 80), _str(item, "result", 10, "pending")
        need(re.fullmatch(r"(image|video|motion|example)-[0-9]{3,5}", key) and result in RESULT, "请核对专项编号和检查结果")
        need(key not in [x["id"] for x in out["checks"]], "本镜已加入该专项")
        out["checks"].append(dict(id=key, result=result, note=_str(item, "note", 600)))
    return out


def sheet_clean(sheet):
    need(isinstance(sheet, dict) and not set(sheet).difference(ROOT_FIELDS), "分镜表含未知字段或版本不一致")
    goal, limit = sheet.get("goal", "story"), _num(sheet.get("limit", 12), 0.01)
    ratio = _str(sheet, "ratio", 20)
    need(isinstance(goal, str) and goal in GOALS and limit is not None, "请填写交付物和片段上限")
    need(ratio in ("", "16:9", "9:16", "4:3", "3:4", "1:1", "2.39:1"), "请核对画幅")
    rows = [_row(r) for r in _items(sheet, "rows", 500)]
    need(len(rows) == len({r["id"] for r in rows}), "本集镜号重复")
    return dict(goal=goal, limit=limit, targetSeconds=_num(sheet.get("targetSeconds"), .01),
                brief=_str(sheet, "brief", 1500), ratio=ratio, rows=rows)


def _sample(shot):
    # Shown only for the original fictional demo. Never injected into personal records.
    i = shot.get("art")
    if i not in (1, 2, 3, 4, 5, 6) or shot["id"] != f"S{i:02}":
        return {}
    scene, seconds, join, camera, entry, exit_, sound, intention, keys = [
        ("外景 · 雾港", 4, "cut", "岸上平视，固定", "雾中海湾", "灯塔在左，堤岸在右", "海浪声，远处一声汽笛",
         "先交代港口和灯塔的方位。", ["port"]),
        ("外景 · 雾港", 4, "cut", "平视，沿堤岸向左跟拍", "灯塔在左，堤岸在右", "邮差右手搭上栏杆",
         "脚步由近到远，风声渐强", "让红风衣从灰蓝色海面中跳出来。", ["look", "port"]),
        ("外景 · 雾港", 5, "tail", "背面平视，缓慢向前推", "邮差右手搭上栏杆", "右手伸向口袋里的信",
         "风压低，灯塔继电器轻响", "先让观众看到灯光，再跟随她的视线。", ["port", "look"]),
        ("外景 · 雾港", 3, "cut", "俯视，固定特写", "右手伸向口袋里的信", "拇指抚过封口",
         "纸张摩擦，画外传来汽笛", "保留信封的悬念。", ["post", "look"]),
        ("外景 · 航道", 6, "separate", "水平长焦，固定", "渡轮驶过灯塔", "渡轮消失在雾中",
         "汽笛回声消散，只剩浪声", "留出等待的时间。", ["port"]),
        ("外景 · 晨雾", 5, "cut", "静止，平视", "灰蓝色海面", "船头刚进入画面",
         "清晨海鸟叫声", "呼应上一集的航道。", ["port"]),
    ][i - 1]
    refs = {"port": ("place", "海平线高度、灯塔方位和雾的层次", "岸边行人和船只"),
            "look": ("look", "邮差的短发、红风衣的剪裁和质地", "试装背景与棚灯"),
            "post": ("prop", "米白纸张与圆形蜡封的位置", "静物台和桌面反光")}
    return dict(scene=scene, seconds=seconds, join=join, camera=camera, entry=entry, exit=exit_,
                sound=sound, intent=intention, actionSeconds=2 if i == 3 else None,
                reactionSeconds=.5 if i == 3 else None,
                refs=[dict(key=k, role=refs[k][0], extract=refs[k][1], ignore=refs[k][2]) for k in keys])


def _start(project, ep, previous=None):
    existing = {r["id"]: r for r in previous["rows"]} if previous else {}
    demo = project["id"] == "demo" and project["source"] == "demo"
    rows = []
    for s in ep["shots"]:
        if s["id"] == "@unassigned":
            continue
        rows.append(existing.get(s["id"]) or dict(id=s["id"], scale=s.get("scale", ""),
                    action=s.get("brief", "")[:1500], **(_sample(s) if demo else {})))
    if previous:
        return sheet_clean({**previous, "rows": rows})
    return sheet_clean(dict(rows=rows, goal="story", ratio="16:9" if demo else "",
                            brief="海雾将散，邮差在岸边等待远方的回信。" if demo else ""))


def _episode(project, query):
    need(project["mode"] in ("production", "explore"), "旧任务只供查阅，不能编排")
    ep = next((e for e in project["episodes"] if e["id"] == query.get("episode")), None)
    need(ep is not None, "请先选择剧集")
    return ep


def _history(project, ep):
    return project.get("plans", {}).get(ep["id"], [])


def _diff(previous, sheet):
    old = {r["id"]: r for r in previous["rows"]}
    changes = []
    for r in sheet["rows"]:
        sid = r["id"]
        fields = [LABELS.get(k, k) for k in dict.fromkeys([*r, *old.get(sid, {})]) if k != "id"
                  and r.get(k) != old.get(sid, {}).get(k)]
        if fields:
            changes.append(dict(shot=sid, fields=fields))
    prefs = [label for k,label in (("goal","交付物"),("brief","创作要求"),("ratio","画幅"),
             ("limit","片段上限"),("targetSeconds","全长")) if previous.get(k) != sheet.get(k)]
    return dict(shots=changes, settings=prefs)


def _duplicate_lines(row):
    """Match an entire exchange. Mixed sounds and partial matches stay untouched."""
    if not row.get("lines") or not row["sound"]:
        return False
    proposed = performance.propose(row["sound"])
    def spoken(cue):
        return cue["speaker"], cue["kind"], cue["dialogue"]
    return len(proposed) == len(row["lines"]) and all(
        spoken(a) == spoken(b) for a, b in zip(proposed, row["lines"]))


def _prompt_fields(row, still):
    """Only check user-authored fields visible in the current prompt for @ image numbers."""
    yield from (row[k] for k in ("id", "action", "intent", "scale", "entry", "scene"))
    yield from (v.get(k,"") for v in (*row["refs"], *([] if still else row.get("media",[])))
                for k in ("owner","extract","ignore"))
    if row["decision"] == "adopt":
        yield from (row["fix"], row["keep"])
    if not still:
        yield from (row["camera"], row["sound"], row["exit"])
        for cue in row.get("lines") or [row]:
            yield from (cue["dialogue"], cue["listener"])
            if cue["dialogue"] or row.get("lines"):
                yield cue["speaker"]


def _references(project, ep, sheet, issues, pack):
    jobs = {j["key"]: j for j in project["jobs"]}
    evidence, attached, policies, check_meta = {}, {}, {}, {}
    reviewed = {}
    index = ReviewIndex(project)
    for note in project["feedback"]:
        if not index.stale(note):
            reviewed.setdefault(note["job"],note["id"])
    def issue(row, code, message, field="refs", level="block"):
        issues.append(dict(shot=row["id"], code=code, message=message, field=field, level=level))
    def source(key):
        stack = [key]
        while stack:
            k = stack.pop()
            if k in evidence:
                continue
            j = jobs.get(k)
            if j is not None:
                evidence[k] = {name: j.get(name) for name in (
                    "key", "label", "phase", "review", "active", "usable", "decision",
                    "localChoice", "refs", "revisionOf", "progress", "needsWriteBack", "model", "revisionStamp")}
                evidence[k]["latestReview"] = reviewed.get(k)
                evidence[k]["selectionEvents"] = len(j.get("choices", []))
                if "sourceSeconds" in j:
                    evidence[k]["sourceSeconds"] = j["sourceSeconds"]
                stack.extend(j.get("refs", []))
    feedback = {f["id"]: f for f in project["feedback"] if f["episode"] == ep["id"]}
    members = {s["id"]: set(s["jobs"]) for s in ep["shots"]}
    approved = {c["id"]: c for c in project["candidates"] if c["state"] == "approved" and not index.held(c)
                and (c["scope"] == "project" or c["episode"] == ep["id"])}
    for use in project["uses"]:
        if use["episode"] == ep["id"] and use["candidate"] in approved:
            c = approved[use["candidate"]]
            policies.setdefault(use["shot"], []).append(dict(id=c["id"], scene=c["scene"],
                    boundary=c["boundary"], note=use.get("note", ""), kind=c["kind"]))
    line_by_shot = {s["id"]:s.get("origin", {}).get("line") for s in ep["shots"]}
    still = sheet["goal"] == "image"
    for row in sheet["rows"]:
        sid = row["id"]
        required = ("action", "scale") if still else ("action", "scale", "camera", "sound")
        missing = [LABELS[k] for k in required if not row[k] and not (k == "sound" and (row["dialogue"] or row.get("lines")))]
        if missing:
            issue(row, "fields", "请补充" + "、".join(missing) + "。", "frame")
        if not still:
            for key in ("action", "camera"):
                # Flag written edits for a human check. Quoted dialogue is not a cut.
                text = re.sub(r'「[^」]*」|“[^”]*”|"[^"]*"|『[^』]*』', "", row[key])
                cut = re.search(r"(?<!不)(?<!无)(?<!避免)(?<!不要)(?<!禁止)(?:快切|硬切|跳切|切至|切到反打|切到特写|切到近景|切到远景|切回)", text)
                if cut:
                    issue(row, "written_cut", f"{LABELS[key]}里写有「{cut[0]}」。如需换机位或切到另一镜，请拆开镜号，分别核对时长和接点。",
                          "frame", "warning")
                    issues[-1]["input"] = key
                    break
        if not still and row.get("lines") and (row["dialogue"] or row["speaker"] or row["listener"]):
            issue(row,"mixed_lines","逐句对白和单句对白不能同时编排，请保留一种并核对内容。","frame")
        if not still and _duplicate_lines(row):
            issue(row, "duplicate_lines", "声音栏与逐句对白重复。请核对原稿，移除声音栏中的重复台词并保留音效。", "frame")
        elif not still and (performance.QUOTES.search(row["sound"]) or
                            (not row["dialogue"] and performance.VOICE_START.search(row["action"]))):
            where = f"原稿第 {line_by_shot[sid]} 行，" if line_by_shot.get(sid) else ""
            issue(row, "voice_review", where + "尚有未拆分引语，未计入对白时长。请核对说话人、口型和逐句时长。",
                  "frame", "warning")
        if not still and row["dialogue"] and not row["speaker"]:
            issues[:] = [i for i in issues if i["shot"] != sid or i["code"] != "speaker_missing"]
            issue(row, "speaker", "有对白时需指定说话人，旁白和心声请分开标注。", "frame")
        if any(bindings.manual(t) for t in _prompt_fields(row, still)):
            issue(row, "manual_index", "发现手填的素材编号。请在参考区按使用顺序添加，避免重排后错绑。")
        bindings.check(row, jobs, issue, source, still)
        pins = set()
        for ref in row["refs"]:
            k = ref["key"]
            j = jobs.get(k)
            if j is None or j["kind"] != "image":
                issue(row, "missing", f"{k} 没有匹配本项目图片，请换用已登记的版本。")
                continue
            source(k)
            if not j.get("active", True) or not j.get("usable") or not bindings.verifiable(j):
                issue(row, "not_ready", f"{j['label']} 尚不可用。请核对当前版本、画审、选版和上游。")
            if not ref["extract"] or not ref["ignore"]:
                issue(row, "incomplete", f"请注明从「{j['label']}」提取什么、忽略什么。没有例外可填“无”。")
            if not still and ref["role"] in ("start", "end"):
                if ref["role"] in pins:
                    issue(row, "duplicate_frame", "本镜只能指定一张首帧和一张尾帧。")
                pins.add(ref["role"])
        if "end" in pins and "start" not in pins and row["join"] != "tail":
            issue(row, "end_only", "已定尾帧，请指定首帧或沿用上一段尾帧。")
        if row["join"] == "tail" and "start" in pins:
            issue(row, "two_starts", "沿用上一段尾帧与指定首帧不能同时生效。")
        target = row["target"]
        if target:
            if target not in members[sid] or target not in jobs:
                issue(row, "target", "底版未匹配到本镜，请重新选择。", "revision")
            else:
                source(target)
                if not bindings.verifiable(jobs[target]):
                    issue(row, "target_wait", "底版未完成，请先查原任务。", "revision")
                if still and jobs[target]["kind"]!="image" and row["decision"]=="adopt":
                    issue(row, "target_type", "画面设计请使用本镜图片底版，音视频返修请回到动态分镜。", "revision")
        if row["feedbackId"]:
            f = feedback.get(row["feedbackId"])
            if not f or f["shot"] != sid or f["job"] != target:
                issue(row, "feedback", "原意见和返修底版不一致，请重新选取同镜意见。", "revision")
            elif index.stale(f):
                issue(row, "feedback_stale", index.stale(f) + "请选取新意见或清除本镜返修。", "revision")
            else:
                attached[sid] = f
        if row["decision"] == "adopt":
            if not all(row[k] for k in ("target", "evidence", "keep", "fix")):
                issue(row, "edit", "采纳返修时需明确底版、证据、保留项和修改项。", "revision")
        elif row["decision"] == "skip" and not row["reason"]:
            issue(row, "skip", "请记录这次不采纳的原因。", "revision")
        elif row["decision"] == "none" and any(row[k] for k in ("target","feedbackId","fix","keep","evidence")):
            issue(row, "unresolved_feedback", "这条返修意见尚未决定是否采纳。", "revision")
        for note in row["checks"]:
            key = note["id"]
            x = pack.get(key)
            if not x:
                issue(row, "check_lost", f"本机缺少 {key}。请恢复专项库或移除此项。", "checks")
                continue
            check_meta[key] = x
            if note["result"] == "pending":
                issue(row, "pending_check", f"待检查「{x['title']}」。", "checks")
            elif not note["note"]:
                issue(row, "check_evidence", f"请为「{x['title']}」写下依据或不适用的原因。", "checks")
            elif note["result"] == "revise":
                issue(row, "check_revise", f"「{x['title']}」仍需修改，修改后请复查。", "checks")
    return evidence, attached, policies, check_meta


def _compile(clip, rows, jobs, sheet, issues):
    """Rebuild every number, including the clip-local first-use order, in a single pass."""
    image = sheet["goal"] == "image"
    head = [clip["id"], GOALS[sheet["goal"]], sheet["ratio"]]
    if not image:
        head.append(str(clip["seconds"]) + " 秒" if clip["seconds"] is not None else "时长待定")
    sections = [" · ".join(x for x in head if x)]
    if sheet["brief"]:
        sections.append(sheet["brief"])
        if bindings.manual(sheet["brief"]):
            issues.append(dict(shot=clip["shots"][0], code="global_index", level="block", field="settings",
                               message="全片要求中出现手填素材编号。请改在每镜的参考区里指定。"))
    if not image and clip["dependsOn"]:
        sections.append("从 " + clip["dependsOn"][0] + " 的尾帧延续动作和空间关系。")
    for item in clip["refs"]:
        item["label"] = jobs.get(item["key"], {}).get("label", "未匹配版本")
    for span in clip["spans"]:
        r = rows[span["shot"]]
        head = [span["shot"], r["scene"], r["scale"]]
        if not image and span["end"] is not None:
            head.insert(1, f"{span['start']}–{span['end']} 秒")
        text = [" · ".join(h for h in head if h)]
        span["heading"] = " · ".join(v for v in (r["scene"], r["scale"]) if v)
        span["parts"] = []
        def emit(label, value, sep="　"):
            span["parts"].append([label, value])
            text.append(label + sep + value if label else value)
        for ref in (*span["refs"], *span.get("media",[])):
            kind = ref.get("kind","image")
            use = [bindings.ROLES.get(kind,ROLES)[ref["role"]], *bindings.timing(ref,image)]
            if ref["extract"]:
                use.append("提取" + ref["extract"])
            if ref["ignore"] and ref["ignore"] not in ("无", "没有"):
                use.append("忽略" + ref["ignore"])
            emit(f"@{bindings.KINDS[kind]}{ref['index']}", "，".join(use), " ")
        if r["intent"]:
            emit("意图", r["intent"])
        if r["entry"]:
            emit("起幅", r["entry"])
        if r["action"]:
            emit("画面", r["action"])
        if not image:
            if r["camera"]:
                emit("运镜", r["camera"])
            for line in r.get("lines", []):
                label = performance.KINDS[line["kind"]]
                if line["speaker"] and line["speaker"] != label:
                    label += " · " + line["speaker"]
                if line["start"] is not None and line["end"] is not None:
                    label = f"镜内 {line['start']}–{line['end']} 秒 · " + label
                if line.get("pace"):
                    label += " · " + sequence.PACES[line["pace"]]
                emit("", label + "　「" + line["dialogue"] + "」")
                if line["listener"]:
                    emit("听者", line["listener"])
            if r["dialogue"] and not r.get("lines"):
                style = " · " + sequence.PACES[r["pace"]] if r.get("pace") else ""
                emit("", (r["speaker"] or "说话人待定") + style + "　「" + r["dialogue"] + "」")
            if r["listener"] and not r.get("lines"):
                emit("听者", r["listener"])
            if r["sound"] and not _duplicate_lines(r):
                emit("声音", r["sound"])
            if r["exit"]:
                emit("落幅", r["exit"])
        if r["decision"] == "adopt" and (not image or jobs.get(r["target"],{}).get("kind")=="image"):
            emit("保留", r["keep"])
            emit("只改", r["fix"])
        span["text"] = "\n".join(text)
        sections.append(span["text"])
    clip["prompt"] = "\n\n".join(sections)
    clip["referenceOrder"] = [r["key"] for r in clip["refs"]]


def _image_plan(rows, limit):
    # One independent frame per shot. Never invent clip timecodes for an image brief.
    body = sequence.plan([{**r, "join": "separate", "seconds": None} for r in rows], limit)
    body.update(issues=[], totalSeconds=None, timing=[], timingBasis="", knownSeconds=None)
    for clip in body["clips"]:
        for span in clip["spans"]:
            span["start"] = None
    return body


def _last_decision(v):
    history = v.get("decisions", [])
    return history[-1] if history else {}


def _reconcile(p, ep, query, saved, version):
    start = _start(p, ep, saved["sheet"] if saved else None)
    if "sheet" in query:
        sheet = sheet_clean(query["sheet"])
    elif "patch" in query:
        need(isinstance(query["patch"], dict) and "id" not in query["patch"], "请指定本镜要修改的字段")
        sheet = deepcopy(start)
        idx = next((i for i,r in enumerate(sheet["rows"]) if r["id"] == query.get("shot")), None)
        need(idx is not None, "本集没有该镜号")
        sheet["rows"][idx].update(query["patch"])
        sheet = sheet_clean(sheet)
    else:
        sheet = start
    need([r["id"] for r in sheet["rows"]] == [r["id"] for r in start["rows"]],
         "本集镜号或顺序有变化，请重新读取后再编排")
    need(len(sheet["rows"]) > 0, "请先添加镜头或导入分镜稿")
    valid_keys = {j["key"] for j in p["jobs"] if j.get("kind") == "image"}
    media = {(j["key"],j["kind"]) for j in p["jobs"] if j.get("kind") in bindings.ROLES}
    old = {r["id"]: r for r in start["rows"]}
    for row in sheet["rows"]:
        known = valid_keys | {r["key"] for r in old[row["id"]]["refs"]}
        need(all(r["key"] in known for r in row["refs"]), "请使用当前项目已有的图片版本")
        remembered = {(r["key"],r["kind"]) for r in old[row["id"]].get("media",[])}
        need(all((r["key"],r["kind"]) in media or (r["key"],r["kind"]) in remembered
                 for r in row.get("media",[])), "请使用当前项目已有的音视频版本，并核对类型")
    return sheet, start


def _version_summary(v):
    last = _last_decision(v)
    return {k: v[k] for k in ("n", "at", "actor", "change")} | {
        "state": last.get("state", "draft"), "reason": last.get("reason", ""),
        "source": v.get("source"), "shots": len(v["sheet"]["rows"])}


def _basis(p, ep, history):
    # Optimistic write barrier for the shot roster, editorial decisions and current revision.
    v = history[-1] if history else {}
    return digest([p["id"], ep["id"], [[s["id"], s["title"]] for s in ep["shots"]],
                   v.get("n", 0), v.get("signature"), v.get("decisions", [])])


def _frames(clip, rows, issues):
    """First/last controls belong to a clip, even when declared on different shots."""
    if len(clip["shots"]) == 1:
        return
    starts = []
    ends = []
    for sid in clip["shots"]:
        for r in rows[sid]["refs"]:
            if r["role"] in ("start", "end"):
                (starts if r["role"] == "start" else ends).append((sid, r["key"]))
    def problem(sid, message, code="clip_frame"):
        issues.append(dict(level="block", field="refs", code=code, shot=sid,
                           message=clip["id"] + " " + message))
    for values, title in ((starts, "首帧"), (ends, "尾帧")):
        if len({x[0] for x in values}) > 1:
            names = "、".join(s+" ("+k+")" for s,k in values)
            problem(values[1][0], f"只有一个{title}位置，{names} 同时指定。请改为普通参考或独立起段。")
    if starts and clip["dependsOn"] and starts[0][0] != clip["shots"][0]:
        problem(starts[0][0], "已接上一段尾帧，不能再指定首帧。")
    if starts and starts[0][0] != clip["shots"][0]:
        problem(starts[0][0], f"首帧应由段首 {clip['shots'][0]} 指定，或让本镜独立起段。")
    if ends and ends[-1][0] != clip["shots"][-1]:
        problem(ends[-1][0], f"尾帧应由段末 {clip['shots'][-1]} 指定，或让下一镜独立起段。")
    if ends and (starts or clip["dependsOn"]):
        # A valid start can come from an earlier shot of this same clip.
        ids = set(clip["shots"])
        issues[:] = [issue for issue in issues if issue["code"] != "end_only" or issue["shot"] not in ids]


def _carry(chosen, current):
    """An older version has no say over shots added afterwards."""
    if not chosen or chosen is current:
        return chosen
    seen = {r["id"] for r in chosen["sheet"]["rows"]}
    extra = [r for r in current["sheet"]["rows"] if r["id"] not in seen]
    if not extra:
        return chosen
    additions = {k:v for k,v in current.get("checkStamps", {}).items() if k not in seen}
    return {**chosen, "sheet": {**chosen["sheet"], "rows": chosen["sheet"]["rows"]+extra},
            "checkStamps": {**chosen.get("checkStamps", {}), **additions}}


def _recheck_token(scope, sid, ident, actual):
    # Keep the permanent evidence stamp reusable in its own history. The one-time
    # recheck shown to the user also binds the project, episode and version.
    return digest([scope, sid, ident, actual])


def _check_stamps(chosen, query, sheet, arrangement, evidence, feedback, policies, checks, scope):
    """Re-checks are scoped to the exact text, ordered references, footage and linked tail.

    A normal save retains obsolete evidence until the director changes the conclusion
    or notes, or expressly rechecks that exact new basis. It never silently renews it.
    """
    rechecked = set()
    for entry in _items(query, "rechecks", 12000):
        need(set(entry) == {"shot", "id", "stamp"}, "请核对本次复查的镜号和专项")
        stamp = _str(entry, "stamp", 32)
        need(DIGEST.fullmatch(stamp), "复查标记无效")
        rechecked.add((_str(entry, "shot", 100), _str(entry, "id", 80), stamp))
    # In-editor decisions may precede the first saved version. A client can
    # tighten the stale gate with its last preview, but cannot erase saved evidence.
    observed = {}
    for item in _items(query, "observedChecks", 12000):
        need(set(item) == {"shot", "id", "stamp"}, "请核对预览依据")
        tag = _str(item, "stamp", 32)
        need(DIGEST.fullmatch(tag), "预览标记无效")
        key = (_str(item, "shot", 100), _str(item, "id", 80))
        need(key not in observed, "重复的预览标记")
        observed[key] = tag
    prior = {r["id"]:{x["id"]:x for x in r["checks"]} for r in chosen["sheet"]["rows"]} if chosen else {}
    saved = chosen.get("checkStamps", {}) if chosen else {}
    by_id = {r["id"]:r for r in sheet["rows"]}
    if not any(r["checks"] for r in by_id.values()):
        return {}
    result, prior_tail = {}, None
    roots = [sheet[k] for k in ("goal", "ratio", "brief")]
    for clip in arrangement["clips"]:
        used = {}
        ids = clip["shots"]
        pending = [x["key"] for x in clip["refs"]] + [by_id[s]["target"] for s in ids]
        pending.extend(k for order in clip.get("mediaOrder",{}).values() for k in order)
        while pending:
            k = pending.pop()
            if k in used or k not in evidence:
                continue
            used[k] = evidence[k]
            pending.extend(used[k].get("refs") or [])
        story = [[{k:v for k,v in by_id[s].items() if k!="checks"}, feedback.get(s), policies.get(s)] for s in ids]
        stamp = digest([roots, story, used, prior_tail if clip["dependsOn"] else None])
        prior_tail = stamp
        for sid in ids:
            for item in by_id[sid]["checks"]:
                ident = item["id"]
                if item["result"] not in ("pass", "skip") or not item["note"]:
                    continue
                was = saved.get(sid, {}).get(ident)
                actual = digest([stamp, sid, item, checks.get(ident)])
                compared = prior.get(sid, {}).get(ident) == item
                if ident not in checks:
                    if was:
                        result.setdefault(sid, {})[ident] = was
                    continue
                prior_observation = observed.get((sid, ident))
                needs = (compared and was != actual) or (prior_observation is not None and prior_observation != actual)
                if needs and rechecked:
                    needs = (sid, ident, _recheck_token(scope, sid, ident, actual)) not in rechecked
                if needs:
                    arrangement["issues"].append(dict(level="block", field="checks", code="check_stale",
                        shot=sid, id=ident, stamp=actual,
                        message="「"+checks[ident]["title"]+"」的镜头、素材或核对依据已变。请复看后确认或更新记录。"))
                prior_stamp = was if compared and was != actual else prior_observation
                result.setdefault(sid, {})[ident] = (prior_stamp or "0"*32) if needs else actual
    return result



def _restore_signature(base, number, signature):
    # A historical preview is only a restore request, even when its content
    # happens to be identical to the current version after a rollback.
    return digest(["plan_restore", base, number, signature])


def missing_shots(project, ep, version):
    if not version or project["source"] != "qijing":
        return []
    roster = {s["id"] for s in ep["shots"] if s["id"] != "@unassigned"}
    return [r["id"] for r in version["sheet"]["rows"] if r["id"] not in roster]


def build(project, query, *, pack=None, _restoring=False):
    ep = _episode(project, query)
    history = _history(project, ep)
    current = history[-1] if history else None
    number = query.get("version", len(history))
    need(type(number) is int and (1 <= number <= len(history) or number == len(history) == 0),
         "没有对应的分镜版本")
    chosen = history[number - 1] if number else None
    basis_version = _carry(chosen, current)
    # A partial snapshot must not silently drop authored rows on the next save.
    missing, write_block = missing_shots(project, ep, basis_version), ""
    if missing:
        write_block = ("当前快照暂缺已保存的 " + str(len(missing)) + " 镜，原稿仍在。"
                       "请等镜号恢复后刷新，再保存、恢复或确认分镜。")
        need(any(s["id"] != "@unassigned" for s in ep["shots"]), write_block)
    sheet, original = _reconcile(project, ep, query, basis_version, number)
    items = {r["id"]: r for r in sheet["rows"]}
    image = sheet["goal"] == "image"
    arrangement = (_image_plan if image else sequence.plan)(sheet["rows"], sheet["limit"])
    issues = arrangement["issues"]
    if write_block:
        issues.append(dict(shot=sheet["rows"][0]["id"], level="block", code="snapshot_missing_shots",
                           field="frame", message=write_block))
    proposals = {}
    if not image:
        for timing in arrangement["timing"]:
            r = items[timing["shot"]]
            if r.get("lines"):
                extra = performance.assess(r)
                issues[:] = [i for i in issues if i["shot"] != r["id"] or i["code"] != "timing_short"]
                issues.extend(extra.pop("issues"))
                timing.update(extra)
            elif not any(r[k] for k in ("dialogue","speaker","listener")):
                turns = performance.propose(r["sound"])
                if turns:
                    proposals[r["id"]] = turns
    if not image and sheet["targetSeconds"] and arrangement["totalSeconds"] is not None:
        diff = round(arrangement["totalSeconds"] - sheet["targetSeconds"], 3)
        if diff:
            issues.append(dict(shot=sheet["rows"][0]["id"], level="block", field="settings", code="target_length",
                message="与目标总长相比" + ("多 " if diff>0 else "少 ") + str(abs(diff)) + " 秒，请核对镜长或目标。"))
    if sheet["goal"] == "revision" and not any(r["decision"] == "adopt" for r in sheet["rows"]):
        issues.append(dict(shot=sheet["rows"][0]["id"], level="block", field="revision", code="no_edit",
                           message="请至少指定一镜的返修底版和修改范围。"))
    evidence, feedback, policies, checks = _references(project, ep, sheet, issues,
                                                         techniques.index() if pack is None else pack)
    jobs = {j["key"]: j for j in project["jobs"]}
    # The media state can change while the task sheet stays on the same revision.
    for clip in arrangement["clips"]:
        if not image:
            _frames(clip, items, issues)
        bindings.arrange(clip, items, image)
        _compile(clip, items, jobs, sheet, issues)
        clip["revisionTargets"] = [sid for sid in clip["shots"] if items[sid]["decision"] == "adopt"
                                   and (not image or jobs.get(items[sid]["target"],{}).get("kind")=="image")]
        clip["sourceKeys"] = [items[sid]["target"] for sid in clip["revisionTargets"]]
    bindings.continuity(arrangement["clips"],issues)
    basis = _basis(project, ep, history)
    scope = (basis, number)
    stamps = _check_stamps(basis_version, query, sheet, arrangement, evidence, feedback, policies, checks, scope)
    for issue in issues:
        issue.setdefault("field", "frame")
    issues.sort(key=lambda i: i["level"] != "block")
    blocks = [i for i in issues if i["level"] == "block"]
    # A new focus target must not invalidate an existing director approval.
    findings = [{k:v for k,v in i.items() if k not in ("line", "input")} for i in issues]
    signature = digest([project["id"], ep["id"], sheet, evidence, feedback, policies, checks, stamps,
                        [[c["prompt"], c["referenceOrder"]] for c in arrangement["clips"]], findings])
    # Only stable evidence belongs to the saved signature. Issue the scoped
    # tokens afterwards, otherwise saving a draft would itself make it stale.
    for issue in issues:
        if issue["code"] == "check_stale":
            issue["stamp"] = _recheck_token(scope, issue["shot"], issue["id"], issue["stamp"])
    last = _last_decision(chosen or {})
    changed = bool(chosen and chosen["signature"] != signature)
    state = "unsaved" if not chosen else "draft"
    if last.get("state") == "confirmed":
        state = "stale" if last.get("signature") != signature else "confirmed"
    elif last:
        state = "revoked"
    if sheet != original:
        state = "unsaved"
    effective = state == "confirmed" and chosen is current and not blocks
    if blocks:
        stage, owner, action = "complete", "导演 / Codex", blocks[0]["message"]
    elif not chosen or sheet != original or changed or chosen is not current:
        stage, owner, action = "save", "导演 / Codex", "先保存当前编排，再核对本地底稿。"
    elif not effective:
        stage, owner, action = "review", "导演", "核对素材顺序、镜长与修改范围，确认本地底稿。"
    else:
        stage, owner, action = "handoff", "Codex", "可交给 Codex 继续创作。平台选版、报价与生成需独立核对。"
    base_sheet = _start(project, ep, current["sheet"] if current else None)
    if chosen is not current and not _restoring:
        signature = _restore_signature(basis, number, signature)
    summary = dict(project=project["id"], episode=ep["id"], version=number, latest=len(history), base=basis,
                   writeBlock=write_block, missingShots=missing,
                   signature=signature, savedAt=chosen["at"] if chosen else None, state=state,
                   outdated=changed and sheet == original, confirmed=effective, workflow=sheet["goal"],
                   stage=stage, owner=owner, next=action, blockers=len(blocks), warnings=len(issues)-len(blocks),
                   demo=project["source"] == "demo", origin="本机分镜计划", platformAuthorized=False)
    return dict(**summary, sheet=sheet, **arrangement, lineProposals=proposals,
                shared=references.affected(project,ep,sheet), checkInfo=checks, checkStamps=stamps, policies=policies,
                revisions=[_version_summary(v) for v in reversed(history)], change=_diff(base_sheet, sheet),
                notice="计划片段仅供创作，不等同于平台任务。没有提交、选版或扣费。")


def preview(view, query):
    need(isinstance(query, dict), "请提供项目和剧集")
    p = next((x for x in view["projects"] if x["id"] == query.get("project")), None)
    need(p is not None, "找不到对应项目")
    plan = build(p, query)
    if p.get("selections") and "version" not in query:
        from . import selection
        selection.for_plan(p, plan)
    return plan


def for_context(p, ep, sid):
    if not p.get("plans", {}).get(ep):
        return None
    try:
        plan = build(p, dict(episode=ep))
    except ValueError:
        return {"state": "unavailable", "next": "底稿与本机资料不一致，请在分镜编排中重新核对。"}
    brief = {k: plan[k] for k in ("workflow", "stage", "next", "state", "version", "owner", "signature", "base",
                                    "confirmed", "platformAuthorized", "blockers", "totalSeconds", "notice",
                                    "writeBlock", "missingShots")}
    if sid:
        r = next((r for r in plan["sheet"]["rows"] if r["id"] == sid), None)
        if r:
            clip = next(part for part in plan["clips"] if sid in part["shots"])
            brief.update(row=r, impact=plan["impact"][sid], clip=clip,
                         shared={key:plan["shared"][key] for key in references.sources(r)},
                         time=next((t for t in plan["timing"] if t["shot"] == sid), None),
                         issues=[i for i in plan["issues"] if i["shot"] in clip["shots"]],
                         checks=[plan["checkInfo"].get(n["id"]) for n in r["checks"]])
    return brief


def _project(p):
    from .model import summarize
    view = deepcopy(p)
    if p["source"] != "qijing":
        summarize(view)
    return view


def write(p, target, action, query, actor, at):
    ep = _episode(p, query)
    versions = target.setdefault("plans", {}).setdefault(ep["id"], [])
    need(query.get("base") == _basis(p, ep, versions), "分镜版本或镜号已变化，请先另存输入内容并重新读取。")
    if action != "plan_restore" and "version" in query:
        need(type(query["version"]) is int and query["version"] == len(versions), "请先核对最新分镜版本。")
    if action in ("plan_confirm", "plan_revoke"):
        need(actor == "导演" and versions, "请在本机界面核对已保存底稿")
        last = versions[-1]
        data = build(_project(p), {"episode": ep["id"]})
        need(query.get("signature") == data["signature"], "依据已变化，请刷新并重新核对底稿。")
        if action == "plan_confirm":
            need(not data["writeBlock"], data["writeBlock"])
            need(data["stage"] == "review" and not data["blockers"], "请先保存当前分镜并处理未完成项。")
            state, reason = "confirmed", _str(query, "reason", 500)
        else:
            need(_last_decision(last).get("state") == "confirmed", "当前版本没有生效的确认")
            state, reason = "revoked", _str(query, "reason", 500)
            need(reason, "请填写撤回原因")
        last.setdefault("decisions", []).append(dict(at=at, state=state, reason=reason, signature=data["signature"]))
        return ep["id"], f"{ep['title']} · v{last['n']}"
    args = dict(episode=ep["id"])
    if action == "plan_patch":
        args.update(shot=query.get("shot"), patch=query.get("patch"))
    elif action == "plan_restore":
        need(type(query.get("version")) is int and 0 < query["version"] < len(versions), "请选择一个历史版本")
        args.update(version=query["version"])
    else:
        args.update(sheet=query.get("sheet"))
    if action in ("plan_save", "plan_patch"):
        args.update({k:query[k] for k in ("rechecks","observedChecks") if k in query})
    restoring = action == "plan_restore"
    data = build(_project(p), args, _restoring=restoring)
    need(not data["writeBlock"], data["writeBlock"])
    expected = (_restore_signature(data["base"], data["version"], data["signature"])
                if restoring else data["signature"])
    need(query.get("signature") == expected, "请先预览当前修改。依据有更新，请重新核对后保存。")
    need(not versions or versions[-1]["signature"] != data["signature"] or action == "plan_restore",
         "本版内容和依据均未变化")
    n = len(versions)+1
    versions.append(dict(n=n, at=at, actor=actor, sheet=data["sheet"], signature=data["signature"],
                         change=data["change"], checkStamps=data["checkStamps"], source=args.get("version"), decisions=[]))
    changes = "、".join(s["shot"] for s in data["change"]["shots"][:4])
    return ep["id"], f"{ep['title']} · v{n}" + (" · " + changes if changes else "")


def validate(plans):
    """Check saved history on import without assuming the original MCP or private pack exists."""
    need(isinstance(plans, dict))
    for episode, history in plans.items():
        need(isinstance(episode, str) and episode and isinstance(history, list))
        for n, v in enumerate(history, 1):
            need(v["n"] == n and DIGEST.fullmatch(v["signature"]) and v["sheet"] == sheet_clean(v["sheet"]))
            need(isinstance(v["at"], str) and isinstance(v["actor"], str))
            need(isinstance(v["change"]["settings"], list) and isinstance(v["change"]["shots"], list))
            stamps = v.get("checkStamps", {})
            need(isinstance(stamps, dict))
            identifiers = {r["id"]:{x["id"] for x in r["checks"]} for r in v["sheet"]["rows"]}
            for sid, keys in stamps.items():
                need(sid in identifiers and isinstance(keys, dict) and set(keys) <= identifiers[sid])
                need(all(isinstance(value,str) and DIGEST.fullmatch(value) for value in keys.values()))
            for d in v["decisions"]:
                need(d["state"] in ("confirmed", "revoked") and DIGEST.fullmatch(d["signature"]))
                need(isinstance(d["reason"], str) and isinstance(d["at"], str))


def _import_preview(p, x):
    from .breakdown import preview as parse
    need(p["source"] in ("local","demo"), "奇镜快照只读，请在本地项目导入")
    ep = _episode(p, x)
    versions = _history(p, ep)
    text = x.get("text")
    need(isinstance(text, str) and "\x00" not in text, "请输入分镜稿")
    existing = [s["id"] for s in ep["shots"]]
    result = parse(text, existing)
    if len(result["shots"]) + len(existing) > 500:
        raise ValueError("本集已超过 500 镜，请按剧集拆分后导入。")
    result["base"] = _basis(p, ep, versions)
    result["signature"] = digest([result["base"], text, result["shots"], result["issues"]])
    return result


def import_preview(view, x):
    need(isinstance(x, dict))
    p = next((p for p in view["projects"] if p["id"] == x.get("project")), None)
    need(p is not None, "项目不可用，请重新读取")
    return _import_preview(p, x)


def import_text(p, x, actor, at):
    result = _import_preview(p, x)
    need(result["canImport"] and result["shots"], "请先修正分镜稿中的问题。")
    need(x.get("signature") == result["signature"], "剧集或内容已变化，请重新预览。")
    ep = _episode(p, x)
    versions = p.setdefault("plans", {}).setdefault(ep["id"], [])
    original = _start(p, ep, versions[-1]["sheet"] if versions else None)
    draft = deepcopy(original)
    for shot in result["shots"]:
        ep["shots"].append(dict(id=shot["id"], title=shot["title"], brief=shot["brief"],
                 scale=shot["row"].get("scale", ""), needs=[], jobs=[],
                 origin=dict(text=shot["source"], line=shot["line"], endLine=shot["endLine"])))
        draft["rows"].append(shot["row"])
    plan = build(_project(p), {"episode":ep["id"], "sheet":draft})
    versions.append(dict(n=len(versions)+1, at=at, actor=actor, sheet=plan["sheet"], signature=plan["signature"],
                         change=_diff(original,plan["sheet"]), checkStamps=plan["checkStamps"], decisions=[], source="import"))
    return result["shots"][0]["id"], f"{ep['title']} · 导入 {len(result['shots'])} 镜"
