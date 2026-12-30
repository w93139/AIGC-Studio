"""Synthetic, in-memory change of an existing remote output and its ownership."""
from copy import deepcopy
from unittest import TestCase

from studio import model, directing, delivery


class EvidenceTests(TestCase):
    def setUp(self):
        self.state = model.initial()
        p = deepcopy(self.state["projects"][0])
        model.summarize(p)
        p.update(id="qj-fixture", source="qijing")
        for name in model.details():
            p.pop(name)
        for job in p["jobs"]:
            job["revisionStamp"] = "first"
        self.p = p
        self.where = dict(project=p["id"], episode="E01", shot="S01")
        self.snap = dict(projects=[p], status="测试")
        self.p["episodes"][0]["shots"].append(dict(id="@unassigned", title="未标镜号", jobs=["port"]))
        self.opts = dict(job="shot-1", note="灯在转头后才亮起", evidence="第 2 秒",
                         keep="视线", fix="先亮灯", intent="灯光引起反应", verdict="revise", revisionStamp="first")

    def change(self, operation, **args):
        return model.mutate(self.state, self.snap, operation, {**self.where, **args}, "导演")["id"]

    def view(self):
        return model.present(deepcopy(self.state), deepcopy(self.snap))

    def note(self, **fields):
        return self.change("feedback", **{**self.opts, **fields})

    def propose(self, note):
        return self.change("nominate", feedback=note, kind="error", scope="project",
                           scene="回望", boundary="仅在人物能看见灯塔时")

    def swap(self):
        next(j for j in self.p["jobs"] if j["key"] == "shot-1")["revisionStamp"]="second"

    def test_mismatched_or_missing_markers_never_attach_to_a_different_output(self):
        for value in (None, "second"):
            with self.assertRaisesRegex(ValueError,"标记"):
                self.note(revisionStamp=value)
        self.assertFalse(self.state["audit"])
        fid = self.note()
        cid = self.propose(fid)
        self.swap()
        with self.assertRaisesRegex(ValueError,"同名"):
            self.change("decide", candidate=cid, state="approved")
        self.change("decide", candidate=cid, state="rejected", reason="版本变化")
        with self.assertRaisesRegex(ValueError,"同名"):
            self.propose(fid)
        self.propose(self.note(revisionStamp="second"))

    def test_approved_held_on_version_drift_and_rejected_as_repair_evidence(self):
        fid = self.note()
        cid = self.propose(fid)
        self.change("decide", candidate=cid, state="approved")
        self.change("reuse", candidate=cid)
        first = model.context(self.view(), self.where)
        self.assertEqual(len(first["uses"]),1)
        self.assertEqual(first["delivery"]["shot"]["state"], "check")
        self.swap()
        before = deepcopy(self.state)
        stale = model.context(self.view(), self.where)
        self.assertEqual(stale["reviews"][0]["id"], fid)
        self.assertIn("同名", stale["reviews"][0]["outdatedReason"])
        self.assertEqual(stale["uses"], [])
        self.assertEqual(stale["experience"], [])
        self.assertEqual(stale["delivery"]["shot"]["state"], "passed")
        self.assertIsNone(stale["delivery"]["shot"]["evidence"][0]["feedbackId"])
        plan = directing.preview(self.view(), {**self.where, "patch":dict(target="shot-1", feedbackId=fid,
                                  decision="adopt", keep="站位", evidence="第 2 秒",fix="先亮灯")})
        self.assertIn("feedback_stale", [i["code"] for i in plan["issues"]])
        self.assertFalse(plan["policies"])
        self.assertEqual(self.state, before)
        with self.assertRaises(ValueError):
            self.change("reuse", candidate=cid)
        self.change("decide", candidate=cid, state="revoked", reason="重新看片")
        self.assertEqual(self.state["annotations"][self.p["id"]]["candidates"][0]["state"],"revoked")

    def test_missing_marker_in_old_feedback_is_not_backfilled(self):
        fid = self.note()
        note = self.state["annotations"][self.p["id"]]["feedback"][0]
        del note["revisionStamp"]
        with self.assertRaisesRegex(ValueError,"旧意见"):
            self.propose(fid)
        self.assertIn("outdatedReason",model.context(self.view(),self.where)["reviews"][0])
        self.assertNotIn("revisionStamp", note)

    def test_missing_artifact_holds_prior_evidence_without_losing_history(self):
        fid = self.note()
        cid = self.propose(fid)
        self.change("decide", candidate=cid, state="approved")
        self.change("reuse", candidate=cid)
        job = next(j for j in self.p["jobs"] if j["key"] == "shot-1")
        job["artifactKnown"] = False
        before = deepcopy(self.state)
        with self.assertRaisesRegex(ValueError, "产物校验"):
            self.note()
        with self.assertRaises(ValueError):
            self.change("reuse", candidate=cid)
        ctx = model.context(self.view(), self.where)
        self.assertEqual((ctx["experience"], ctx["uses"]), ([], []))
        self.assertIn("产物校验", ctx["reviews"][0]["outdatedReason"])
        self.assertIn("产物校验", ctx["reviews"][0]["restrictionReason"])
        self.assertEqual(before, self.state)
        job["artifactKnown"] = True
        job["usable"] = False
        new_id = self.note()
        self.assertEqual(self.state["annotations"][self.p["id"]]["feedback"][0]["id"], new_id)

    def test_approval_and_reuse_cannot_cross_workflow_modes(self):
        cid = self.propose(self.note())
        pending = self.propose(self.note())
        self.change("decide", candidate=cid, state="approved")
        self.change("reuse", candidate=cid)
        original = deepcopy(self.state)
        for mode in ("explore", "legacy", "unknown"):
            self.p["mode"] = mode
            with self.subTest(mode=mode):
                ctx = model.context(self.view(), self.where)
                self.assertEqual((ctx["experience"], ctx["uses"]), ([], []))
                self.assertIn("模式", ctx["reviews"][0]["outdatedReason"])
                self.assertEqual(ctx["reviews"][0]["workflowMode"], "production")
                with self.assertRaises(ValueError):
                    self.change("decide", candidate=pending, state="approved")
                with self.assertRaises(ValueError):
                    self.change("reuse", candidate=cid)
                self.assertEqual(self.state, original)
        self.p["mode"] = "production"
        self.assertEqual([v["id"] for v in model.context(self.view(), self.where)["experience"]], [cid])

    def test_old_stamped_feedback_without_mode_is_kept_but_not_authority_for_reuse(self):
        fid = self.note()
        cid = self.propose(fid)
        self.change("decide", candidate=cid, state="approved")
        annotations = self.state["annotations"][self.p["id"]]
        del annotations["feedback"][0]["workflowMode"]
        before = deepcopy(annotations)
        context = model.context(self.view(), self.where)
        self.assertEqual(context["reviews"][0]["id"], fid)
        self.assertIn("制作模式", context["reviews"][0]["restrictionReason"])
        self.assertEqual(context["experience"], [])
        self.assertEqual(annotations, before)
        with self.assertRaisesRegex(ValueError, "制作模式"):
            self.propose(fid)
        self.change("decide", candidate=cid, state="revoked", reason="核对制作模式")

    def test_unassigned_notes_can_be_archived_without_becoming_new_experience(self):
        orphan = self.note(shot="@unassigned", job="port")
        projected = model.find(self.view()["projects"], self.p["id"])["feedback"][0]
        self.assertIn("未标镜号", projected["restrictionReason"])
        self.assertNotIn("outdatedReason", projected)
        with self.assertRaisesRegex(ValueError,"未标镜号"):
            self.propose(orphan)
        cid = self.propose(self.note())
        self.change("decide",candidate=cid,state="approved")
        with self.assertRaisesRegex(ValueError,"镜号"):
            self.change("reuse",shot="@unassigned",candidate=cid)
        meta = self.state["annotations"][self.p["id"]]
        other = {**meta["candidates"][0], "id":"inherited", "shot":"@unassigned", "feedback":orphan}
        meta["candidates"].insert(0,other)
        self.assertEqual([c["id"] for c in model.context(self.view(),self.where)["experience"]], [cid])
        other["state"] = "pending"
        with self.assertRaisesRegex(ValueError,"未标镜号"):
            self.change("decide",candidate="inherited",state="approved")
        self.change("decide",candidate="inherited",state="rejected",reason="先定位")
