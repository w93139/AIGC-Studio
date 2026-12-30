"""Synthetic and fictional delivery records only. No database or platform calls."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest

from studio import delivery, model


def video(key, **changes):
    return {**dict(key=key, kind="video", phase="done", active=True, usable=True, review="pass",
                   reasons=[], refs=[], estimated=2, reserve=0, secret="not-for-output"), **changes}


def shot(sid, *keys, reasons=()):
    return dict(id=sid, title="镜头 " + sid, jobs=list(keys), reasons=list(reasons))


def project(*jobs, shots=None, mode="production", source="local", feedback=None):
    return dict(id="demo-episode", source=source, mode=mode, jobs=list(jobs), feedback=feedback or [],
                episodes=[dict(id="E01", shots=shots if shots is not None else [shot("A", *(j["key"] for j in jobs))])])


def first(*jobs, **settings):
    return delivery.summarize(project(*jobs, **settings), "E01")["shots"][0]


class DeliveryTests(unittest.TestCase):
    def test_ui_overview_and_codex_context_agree_with_the_full_delivery_call(self):
        from app import call
        view = model.present(model.initial(), {"projects": [], "status": "测试"})
        app = SimpleNamespace(editing_view=lambda _: deepcopy(view), view=lambda: deepcopy(view))
        query = {"project": "demo", "episode": "E01"}
        report = call(app, "delivery", query)
        shot = call(app, "context", dict(query, shot="S03"))["delivery"]
        overview = model.overview(deepcopy(view))["projects"][0]["episodes"][0]["delivery"]
        self.assertEqual(overview["counts"], report["counts"])
        self.assertEqual(shot["counts"], report["counts"])
        self.assertEqual(shot["shot"], report["shots"][2])
        self.assertEqual(overview["shots"][2], {k: v for k, v in shot["shot"].items() if k != "evidence"})
        self.assertTrue(shot["shot"]["evidence"])

    def test_demo_episode_counts_only_current_outputs_and_keeps_other_episode_separate(self):
        p = model.initial()["projects"][0]
        model.summarize(p)
        before = deepcopy(p)
        d = delivery.summarize(p, "E01")
        self.assertEqual(p, before)
        self.assertEqual(d["counts"], dict(total=5, produced=4, passed=2, review=1, check=1,
                                           missing=0, pending=1, unknown=0))
        self.assertTrue(d["applicable"])
        self.assertEqual([r["id"] for r in d["shots"]], ["S01", "S02", "S03", "S04", "S05"])
        self.assertEqual([r["state"] for r in d["shots"]], ["passed", "passed", "review", "check", "pending"])
        self.assertEqual(d["shots"][2]["versions"], ["shot-3-v2"])
        self.assertEqual([v["active"] for v in d["shots"][2]["evidence"]], [False, True])
        self.assertIn("不代表成片验收", d["notice"])
        self.assertEqual(delivery.summarize(p, "E02")["counts"]["missing"], 1)
        # No aliases into project state, including nested reason arrays.
        d["shots"][3]["evidence"][0]["reasons"].append("changed")
        self.assertEqual(p, before)
        with self.assertRaisesRegex(ValueError, "剧集"):
            delivery.summarize(p, "other")

    def test_legacy_exploration_unknown_modes_and_unassigned_are_not_inferred(self):
        for mode in ("legacy", "unknown", "future", "explore"):
            d = delivery.summarize(project(video("v"), mode=mode), "E01")
            self.assertFalse(d["applicable"])
            self.assertTrue(d["notice"])
            self.assertEqual(d["shots"], [])
            self.assertFalse(any(d["counts"].values()))
        for shots in ([], [shot("@unassigned", "v", "v", "old")]):
            d = delivery.summarize(project(video("v"), video("old", active=False), shots=shots), "E01")
            self.assertFalse(d["applicable"])
            self.assertEqual(d["unassigned"], int(bool(shots)))
            self.assertEqual(d["shots"], [])

    def test_scope_deduplicates_video_keys_and_excludes_cross_shot_video_references(self):
        p = project(video("v", shotId="B"), video("orphan"), video("board", kind="image"),
                    shots=[shot("@unassigned", "orphan", "orphan", "v"), shot("A", "board", "v"),
                           shot("B", "v", "v")])
        d = delivery.summarize(p, "E01")
        self.assertEqual(d["unassigned"], 1)
        self.assertEqual(d["counts"]["total"], 2)
        self.assertEqual(d["counts"]["produced"], 1)
        self.assertEqual([r["versions"] for r in d["shots"]], [[], ["v"]])
        self.assertEqual([r["state"] for r in d["shots"]], ["missing", "passed"])
        self.assertNotIn("not-for-output", json.dumps(d))
        self.assertNotIn("estimated", json.dumps(d))
        # A clip without an explicit binding cannot complete two different shots.
        p = project(video("shared"), shots=[shot("A", "shared"), shot("B", "shared")])
        counts = delivery.summarize(p, "E01")["counts"]
        self.assertEqual((counts["total"], counts["produced"], counts["unknown"]), (2, 0, 2))

    def test_replacements_discard_old_pass_and_preserve_failed_revision_parent(self):
        original = video("v1")
        changed = first(original, video("v2", revisionOf="v1", phase="pending", review=None, usable=False))
        self.assertEqual((changed["state"], changed["job"], changed["produced"]), ("pending", "v2", False))
        failure = first(original, video("v2", revisionOf="v1", phase="failed", review=None, usable=False))
        self.assertEqual((failure["state"], failure["job"], failure["produced"]), ("passed", "v1", True))
        for fields in (dict(active=False), dict(phase="retired"), dict(decision="superseded")):
            old = first(video("old", **fields))
            self.assertFalse(old["produced"])
            self.assertEqual((old["job"], old["versions"], old["state"]), (None, [], "missing"))

    def test_multiple_current_videos_never_inflate_totals_or_implicitly_pick_the_last(self):
        p = project(video("one"), video("two"))
        d = delivery.summarize(p, "E01")
        self.assertEqual((d["counts"]["produced"], d["counts"]["check"], d["counts"]["passed"]), (1, 1, 0))
        self.assertIsNone(d["shots"][0]["job"])
        self.assertIn("选定", d["shots"][0]["reasons"][0])
        for source, field in (("local", "localChoice"), ("qijing", "decision")):
            chosen = video("one", **{field: "approve"})
            decided = first(chosen, video("two"), source=source)
            self.assertEqual((decided["job"], decided["label"], decided["state"]), ("one", "已选定", "passed"))
            conflict = first(chosen, video("two", **{field: "approve"}), source=source)
            self.assertEqual((conflict["state"], conflict["job"]), ("check", None))
        waiting = first(video("a", phase="pending"), video("b", phase="saving"))
        self.assertEqual((waiting["state"], waiting["job"]), ("pending", None))

    def test_pending_planned_failed_write_back_and_unconfirmed_progress(self):
        for phase, progress, waiting, state in (
            ("pending", "pending", False, "pending"), ("saving", "saving", False, "pending"),
            ("planned", "planned", False, "check"), ("submitting", "submitting", False, "check"),
            ("failed", "failed", False, "check"), ("saving", "done", True, "check"),
            ("pending", "failed", True, "check"), ("unknown", "unknown", False, "unknown"),
            ("future", "future", False, "unknown"), ("done", "unknown", False, "unknown")
        ):
            with self.subTest(phase=phase, progress=progress):
                r = first(video("v", phase=phase, progress=progress, needsWriteBack=waiting), source="qijing")
                self.assertEqual((r["state"], r["produced"]), (state, False))
                self.assertTrue(r["reasons"])
                self.assertEqual(r["evidence"][0]["progress"], progress)
        r = first(video("v", usable=False, reasons=["缺少产物校验记录"]), source="qijing")
        self.assertEqual((r["state"], r["produced"]), ("check", False))

    def test_screening_selection_dependencies_and_missing_state_remain_distinct(self):
        for fields, state in ((dict(review=None, usable=False), "review"), (dict(review="revise"), "check"),
                              (dict(decision="reject"), "check"), (dict(localChoice="reject"), "check"),
                              (dict(usable=False, reasons=["上游 base 未就绪"]), "check"),
                              (dict(review=None, usable=False, reasons=["待画面审核", "上游 base 未就绪"]), "check"),
                              (dict(review="future"), "unknown"), (dict(usable=None), "unknown")):
            r = first(video("v", **fields))
            self.assertEqual((r["state"], r["produced"]), (state, True))
            self.assertTrue(r["reasons"])
        r = first(video("v"), source="qijing", shots=[shot("A", "v", reasons=["样片 S0 待审核或选版"])])
        self.assertEqual((r["state"], r["reasons"]), ("check", ["样片 S0 待审核或选版"]))

    def test_private_feedback_can_flag_rework_but_never_substitutes_platform_review(self):
        note = dict(id="new", episode="E01", shot="A", job="v", verdict="revise", note="private-quote", revisionStamp="source-a")
        notes = [dict(note, episode="E02"), dict(note, shot="B"), note, dict(note, id="old", verdict="pass")]
        r = first(video("v", decision="approve",revisionStamp="source-a"), source="qijing", feedback=notes)
        self.assertEqual(r["state"], "check")
        self.assertEqual(r["evidence"][0]["feedbackId"], "new")
        self.assertNotIn("private-quote", json.dumps(r))
        r = first(video("v", review=None, usable=False, revisionStamp="source-a"), source="qijing", feedback=[notes[-1]])
        self.assertEqual(r["state"], "review")
        self.assertIn("尚缺平台画审", r["reasons"][0])
        self.assertEqual(first(video("v"), feedback=notes[:2])["state"], "passed")

    def test_ambiguous_records_never_become_confirmed(self):
        self.assertEqual(first(shots=[shot("A", "absent")])["state"], "unknown")
        self.assertEqual(first(video("same"), video("same"))["state"], "unknown")
        self.assertEqual(first(video("unknown", kind="unknown"))["state"], "unknown")
        with self.assertRaisesRegex(ValueError, "镜号重复"):
            first(video("v"), shots=[shot("A", "v"), shot("A", "v")])


if __name__ == "__main__":
    unittest.main()
