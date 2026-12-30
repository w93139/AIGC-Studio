"""Bind local feedback to its original shot and snapshot version.

A changed or unidentifiable source is kept in the review history. It cannot be
silently used to approve an experience or to annotate a different output.
"""
from __future__ import annotations


class ReviewIndex:
    def __init__(self, project):
        self.external = project.get("source") == "qijing"
        self.mode = project.get("mode")
        self.notes = {f["id"]: f for f in project.get("feedback", [])}
        self.jobs = {j["key"]: j for j in project.get("jobs", [])}
        self.members = {(e["id"], s["id"]): set(s["jobs"]) for e in project["episodes"] for s in e["shots"]}

    def stale(self, note):
        if not self.external:
            return ""
        if self.mode not in ("production", "explore"):
            return "当前任务只供查阅，请先核对制作模式。"
        if note.get("workflowMode", self.mode) != self.mode:
            return "原意见的制作模式与当前任务不一致，请重新核对。"
        key = note.get("job")
        job = self.jobs.get(key)
        if not job or key not in self.members.get((note.get("episode"), note.get("shot")), ()):
            return "原镜头或版本已不在当前快照中。"
        if not note.get("revisionStamp"):
            return "旧意见缺少当时的版本标记，请重新核对。"
        if job.get("artifactKnown") is False:
            return "缺少产物校验记录，请先核对原任务。"
        if job.get("revisionStamp") != note["revisionStamp"]:
            return "同名版本的产物、审核、选版或上游已有变化，请重新核对。"
        if job.get("phase") != "done" or job.get("needsWriteBack") or job.get("progress", "done") != "done":
            return "当前快照尚不能核实产物，请先核对原任务。"
        return ""

    def restriction(self, note):
        if not note:
            return "没有找到原始反馈。"
        if not note.get("shot") or note["shot"] == "@unassigned":
            return "未标镜号的素材可记录意见，不能作为镜头经验。"
        stale = self.stale(note)
        if not stale and self.external and "workflowMode" not in note:
            return "旧意见未记录制作模式，请重新核对并记录后再提炼或复用。"
        return stale

    def held(self, candidate):
        note = self.notes.get(candidate["feedback"])
        if note and (candidate.get("episode"), candidate.get("shot")) != (note["episode"], note["shot"]):
            return "原反馈与候选的镜头信息不一致。"
        return self.restriction(note)

    def project_notes(self, project):
        """Annotate only the projection, never the stored approval or original note."""
        projected, candidates = [], []
        for note in project["feedback"]:
            stale = self.stale(note)
            item = dict(note)
            if stale:
                item["outdatedReason"] = stale
            reason = self.restriction(note)
            if reason:
                item["restrictionReason"] = reason
            projected.append(item)
        for candidate in project["candidates"]:
            held = self.held(candidate)
            candidates.append({**candidate, "holdReason": held} if held else candidate)
        return {"feedback": projected, "candidates": candidates}
