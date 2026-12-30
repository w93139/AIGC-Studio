"""Per-shot delivery evidence from an already projected project. No I/O or mutations."""
from __future__ import annotations

from collections import Counter
from .reviews import ReviewIndex


LABELS = {"passed": "画审通过", "review": "待画审", "check": "待核对或返修",
          "missing": "未登记", "pending": "在途", "unknown": "未知"}
NOTICE = ("已产出只统计本机已有结果记录的当前视频，同镜多版只计一次。"
          "画审通过和选版均不代表成片验收，声音、衔接与最终导出需另行核对。")
NO_SCOPE = {"legacy": "旧版记录仅供查阅，不能推断本集交付进度。",
            "explore": "概念探索不计入正式交付，请在正式制作项目核对。",
            "production": "本集还没有明确镜号，无法逐镜核对交付进度。"}


def output_video(job):
    """Reference footage can never satisfy the delivery target."""
    return job.get("kind") == "video" and job.get("assetType") != "video_ref"


def _active(job, replaced):
    return (job.get("active") is not False and job.get("key") not in replaced
            and job.get("phase") != "retired" and job.get("decision") != "superseded")


def _evidence(job, replaced, note):
    # Only status and local record identifiers. No prompts, comments or receipts.
    result = {name: job.get(name) for name in (
        "key", "phase", "review", "decision", "localChoice", "usable", "revisionOf", "revisionStamp")}
    result.update(progress=job.get("progress") or job.get("phase"),
                  needsWriteBack=bool(job.get("needsWriteBack")), active=_active(job, replaced),
                  feedbackId=note.get("id"), feedbackVerdict=note.get("verdict"),
                  reasons=list(job.get("reasons") or []))
    if job.get("artifactKnown") is False and job.get("phase")=="done" and "缺少产物校验记录" not in result["reasons"]:
        result["reasons"].append("缺少产物校验记录")
    return result


def _selected(v):
    return v["decision"] == "approve" or v["localChoice"] == "approve"


def _declined(v):
    return "reject" in (v["decision"], v["localChoice"]) or "failed" in (v["phase"], v["progress"])


def _produced(v):
    return (v["phase"] == v["progress"] == "done" and not v["needsWriteBack"]
            and "缺少产物校验记录" not in v["reasons"])


def _status(v):
    phase, progress = v["phase"], v["progress"]
    if v["needsWriteBack"]:
        return "check", "队列已有结果，需核对画布回填。"
    if "failed" in (phase, progress):
        return "check", "任务失败，请核对原版本。"
    if phase != progress or phase not in {"done", "pending", "saving", "planned", "submitting"}:
        return "unknown", "当前版本状态未明，请核对原任务。"
    if phase in ("pending", "saving"):
        return "pending", "等待原任务结果。" if phase == "pending" else "等待原任务保存结果。"
    if phase in ("planned", "submitting"):
        return "check", "只有计划，尚未提交。" if phase == "planned" else "提交回执待核对。"
    if not _produced(v):
        return "check", "缺少产物校验记录。"
    if _declined(v):
        return "check", "当前版本已被否决。"
    if v["feedbackVerdict"] == "revise":
        return "check", "本镜最近的本地反馈要求返修。"
    if v["review"] == "revise":
        return "check", "画面审核要求返修。"
    if v["review"] is None:
        if set(v["reasons"]) - {"待画面审核", "等待用户选版"}:
            return "check", "有未解决的依赖或审核问题。"
        if v["feedbackVerdict"] == "pass":
            return "review", "本地反馈已通过，尚缺平台画审记录。"
        return "review", "已有视频，尚无有效画审记录。"
    if v["review"] != "pass" or type(v["usable"]) is not bool:
        return "unknown", "画审或依赖状态未能确认。"
    if not v["usable"] or v["reasons"]:
        return "check", "画审已通过，仍有待核对项。"
    if _selected(v):
        return "passed", "画审已通过，当前版本已选定。"
    return "passed", "画审已通过，引用关系可用。"


def _resolve(current):
    if not current:
        return None, "missing", ["本镜尚未登记当前视频。"]
    selected = [v for v in current if _selected(v)]
    candidates = selected or [v for v in current if not _declined(v)] or current
    if len(candidates) == 1:
        version = candidates[0]
        state, reason = _status(version)
        # Prefer the precise recorded blocker over a second generic sentence.
        details = list(dict.fromkeys(version["reasons"]))
        if state == "review" and version["feedbackVerdict"] == "pass":
            details = [reason]
        elif not details or version["feedbackVerdict"] == "revise" or state == "unknown":
            details.insert(0, reason)
        return version, state, details
    # Never choose the last row or collapse distinct alternatives into an approval.
    if selected:
        return None, "check", ["多个当前版本已选定，请核对本镜选版。"]
    states = {_status(v)[0] for v in candidates}
    if len(states) == 1 and "passed" not in states:
        return None, states.pop(), [f'{v["key"]} · {_status(v)[1]}' for v in candidates]
    return None, "check", ["本镜有多个当前视频，请核对并选定版本。"]


def summarize(project, episode_id):
    """Count only explicit production shots in one episode. Never infer final sign-off."""
    episode = next((e for e in project["episodes"] if e["id"] == episode_id), None)
    if episode is None:
        raise ValueError("找不到对应剧集，请刷新后重试")
    mode = project.get("mode", "unknown")
    jobs = {j["key"]: j for j in project["jobs"]}
    duplicates = {k for k, n in Counter(j["key"] for j in project["jobs"]).items() if n > 1}
    # A failed replacement does not take the original off the board in Qijing.
    replaced = {j["revisionOf"] for j in jobs.values() if j.get("revisionOf")
                and (j.get("progress") or j.get("phase")) not in ("failed", "retired")}
    shots, unassigned = {}, set()
    for shot in episode["shots"]:
        sid = shot.get("id")
        if not sid or sid == "@unassigned":
            unassigned.update(shot["jobs"])
            continue
        if sid in shots:
            raise ValueError("本集镜号重复，请核对分镜记录")
        shots[sid] = shot
    assigned = Counter(k for shot in shots.values() for k in set(shot["jobs"]))
    extras = sum(k in jobs and output_video(jobs[k]) and _active(jobs[k], replaced)
                 for k in unassigned - assigned.keys())
    counts = dict(total=0, produced=0, **dict.fromkeys(LABELS, 0))
    rows = []
    applicable = mode == "production" and bool(shots)
    result = dict(project=project["id"], episode=episode_id, mode=mode, applicable=applicable,
                  notice=NOTICE, unassigned=extras, counts=counts, shots=rows)
    if not applicable:
        result["notice"] = NO_SCOPE.get(mode, "项目模式未知，无法推断本集交付进度。")
        return result
    if extras:
        result["notice"] += f" 另有 {extras} 个未标镜号的视频未计入。"
    # Feedback is stored newest first. A local revision is a caution; a local
    # pass never substitutes for the platform review or platform selection.
    notes = {}
    index = ReviewIndex(project)
    for note in project.get("feedback", []):
        if note.get("episode") == episode_id and not index.stale(note):
            notes.setdefault((note.get("shot"), note.get("job")), note)
    for sid, shot in shots.items():
        keys = dict.fromkeys(shot["jobs"])
        ambiguous = {k for k in keys if k in jobs and output_video(jobs[k])
                     and assigned[k] > 1 and not jobs[k].get("shotId") and _active(jobs[k], replaced)}
        evidence = [_evidence(jobs[k], replaced, notes.get((sid, k), {})) for k in keys
                    if k in jobs and k not in duplicates and k not in ambiguous and output_video(jobs[k])
                    and jobs[k].get("shotId") in (None, sid)]
        current = [v for v in evidence if v["active"]]
        version, state, reasons = _resolve(current)
        if any(k not in jobs or k in duplicates or (jobs[k].get("kind") not in ("image", "video")
               and not (jobs[k].get("kind") == jobs[k].get("assetType") == "audio"
                        and project.get("source") in ("demo","local"))) for k in keys):
            version, state, reasons = None, "unknown", ["本镜存在缺失、重复或类型未知的版本，请核对记录。"]
        elif ambiguous:
            version, state, reasons = None, "unknown", ["视频 " + "、".join(sorted(ambiguous)) + " 关联多个镜号，归属待核对。"]
        elif state == "passed" and project.get("source") == "qijing" and shot.get("reasons"):
            state, reasons = "check", list(shot["reasons"])
        produced = any(_produced(v) for v in current)
        selected = state == "passed" and version and _selected(version)
        rows.append(dict(id=sid, title=shot.get("title") or sid, state=state,
                         label="已选定" if selected else LABELS[state], produced=produced,
                         job=version["key"] if version else None, versions=[v["key"] for v in current],
                         reasons=reasons, evidence=evidence))
        counts["total"] += 1
        counts["produced"] += int(produced)
        counts[state] += 1
    return result
