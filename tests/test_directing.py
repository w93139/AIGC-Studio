"""Offline acceptance tests. Exercise public views, transactions, HTTP and the CLI.

All projects, including the SQLite snapshot, are disposable fictional fixtures.
No production store, external process from a connector, or model is required.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from app import call
from studio import backup, model, snapshot, techniques
from studio.db import Workspace, validate_restore
from tests import test_integration, test_snapshot


DEMO = dict(project="demo", episode="E01")
SCRIPT = ("镜号 | 景别角度 | 画面描述 | 声音 | 运镜 | 时长\n"
          "S01 | 远景，平视 | 渡轮从薄雾中靠岸。 | 一声汽笛 | 固定 | 4秒\n"
          "S02 | 近景，侧面 | 邮差抬头，捏紧手里的信。 | 邮差：「你回来了。」 | 缓慢推近 | 5秒")


def stamp(plan, **fields):
    return {k: plan[k] for k in ("project", "episode", "base", "signature")} | fields


def blocks(plan):
    return {x["code"] for x in plan["issues"] if x["level"] == "block"}


def ref(key, role="place", extract="方位", ignore="路人"):
    return dict(key=key, role=role, extract=extract, ignore=ignore)


class DirectingTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.app = Workspace(self.root / "studio", live=False)
        rules = patch.object(techniques, "LOCAL", self.root / "checks.json")
        rules.start()
        self.addCleanup(rules.stop)

    def plan(self, where=DEMO, **options):
        result = call(self.app, "plan", {**where, **options})
        self.assertIs(result["platformAuthorized"], False)
        return result

    def save(self, plan, **options):
        call(self.app, "plan_save", stamp(plan, sheet=plan["sheet"], **options))
        return self.plan(project=plan["project"], episode=plan["episode"])

    def confirm(self, plan):
        self.app.change("plan_confirm", stamp(plan))
        current = self.plan(project=plan["project"], episode=plan["episode"])
        self.assertEqual((current["state"], current["stage"], current["confirmed"]),
                         ("confirmed", "handoff", True))
        return current

    def test_preview_changes_neither_workspace_nor_other_episodes(self):
        before = self.app.view()
        p = self.plan()
        self.assertEqual((p["version"], p["state"], p["blockers"], p["totalSeconds"]),
                         (0, "unsaved", 0, 22))
        self.assertEqual([c["shots"] for c in p["clips"]],
                         [["S01", "S02"], ["S03", "S04"], ["S05"]])
        self.assertEqual(p["impact"]["S01"]["downstream"], ["C02"])
        self.assertNotIn("S05", p["impact"]["S03"]["shots"])
        self.assertEqual(p["clips"][1]["referenceOrder"], ["port", "look", "post"])
        rows = p["sheet"]["rows"]
        changed = self.plan(shot="S03", patch={"refs": list(reversed(rows[2]["refs"]))})
        a, b = changed["clips"][1]["spans"]
        self.assertEqual(changed["clips"][1]["referenceOrder"], ["look", "port", "post"])
        self.assertEqual([x["index"] for x in b["refs"]], [3, 1])
        self.assertIn("@图片1 造型", a["text"])
        self.assertIn("@图片1 造型", b["text"])
        self.assertIn("忽略", b["text"])
        self.assertNotEqual(changed["signature"], p["signature"])
        self.assertEqual(changed["base"], p["base"])
        self.assertEqual(self.plan(), p)
        self.assertEqual(before, self.app.view())
        self.save(p)
        view = model.overview(self.app.view())
        self.assertNotIn("plans", view["projects"][0])
        self.assertEqual(view["projects"][0]["planVersions"], {"E01": 1})
        self.assertNotIn("direction", call(self.app, "context", dict(project="demo", episode="E02")))

    def test_shared_sources_and_context_include_the_other_shot_but_not_its_feedback(self):
        p = self.save(self.plan())
        self.assertIn(dict(episode="E02", shot="S06", planned=False), p["shared"]["port"])
        self.assertIn(dict(episode="E01", shot="S03", planned=True), p["shared"]["port"])
        self.assertEqual(len(p["shared"]["port"]), 5)
        ctx = call(self.app, "context", dict(**DEMO, shot="S03"))
        self.assertEqual(ctx["direction"]["shared"]["port"], p["shared"]["port"])
        self.assertIn("post", {j["key"] for j in ctx["jobs"]})
        self.assertTrue(all(f["shot"] == "S03" for f in ctx["reviews"]))
        self.assertFalse(any(j["key"] == "board-6" for j in ctx["jobs"]))

    def test_quoted_multiline_dialogue_never_creates_another_field_or_camera_event(self):
        words = "看海面，\n运镜　快切。"
        p = self.plan(shot="S03", patch=dict(speaker="邮差", dialogue=words, camera="固定，不要快切",
                                             action="她说「切到反打」。"))
        span = p["clips"][1]["spans"][0]
        self.assertIn(["", "邮差　「" + words + "」"], span["parts"])
        self.assertEqual([v for k, v in span["parts"] if k == "运镜"], ["固定，不要快切"])
        self.assertNotIn("written_cut", {v["code"] for v in p["issues"]})
        for field, value in (("camera", "推进，切至侧面。"), ("action", "灯亮了，切到反打。")):
            sample = self.plan(shot="S03", patch={field:value})
            note, = [i for i in sample["issues"] if i["code"] == "written_cut"]
            self.assertEqual((note["input"], note["shot"], note["level"]), (field, "S03", "warning"))
            self.assertEqual(len(sample["sheet"]["rows"]), 5)

    def test_observed_check_respects_clip_dependencies_before_first_save(self):
        check = dict(id="example-001", result="pass", note="光束确实先扫过水面")
        initial = self.plan(shot="S03", patch={"checks":[check]})
        marks = [dict(shot="S03", id=check["id"], stamp=initial["checkStamps"]["S03"][check["id"]])]
        for idx in range(5):
            sheet = deepcopy(initial["sheet"])
            sheet["rows"][idx]["action"] += " 天色骤暗。"
            preview = self.plan(sheet=sheet, observedChecks=marks)
            self.assertEqual("check_stale" in blocks(preview), idx != 4, idx)
            if idx == 3:
                changed = preview
        with self.assertRaises(ValueError):
            self.save(changed)
        stale = self.save(changed, observedChecks=marks)
        self.assertIn("check_stale", blocks(stale))
        with self.assertRaises(ValueError):
            self.confirm(stale)
        for invalid in (marks + marks, [dict(**marks[0], unknown=True)], [{**marks[0], "stamp":"bad"}]):
            with self.assertRaises(ValueError):
                self.plan(observedChecks=invalid)

    def test_image_brief_keeps_single_frames_without_inventing_timing(self):
        sheet = self.plan()["sheet"]
        sheet.update(goal="image", targetSeconds=99)
        sheet["rows"][0].update(seconds=None, dialogue="不要合成语音", camera="", sound="")
        p = self.plan(sheet=sheet)
        self.assertEqual((p["blockers"], p["totalSeconds"], p["timing"]), (0, None, []))
        self.assertEqual(len(p["clips"]), 5)
        for clip in p["clips"]:
            self.assertEqual((clip["dependsOn"], clip["seconds"]), ([], None))
            span, = clip["spans"]
            self.assertEqual((span["start"], span["end"]), (None, None))
            self.assertNotRegex(clip["prompt"], "秒|声音|运镜|不要合成语音|上一段尾帧")
        sheet.update(goal="video")
        self.assertTrue({"speaker", "fields", "duration_missing"} <= blocks(self.plan(sheet=sheet)))
        sheet["rows"][0].update(seconds=4, speaker="旁白", camera="固定")
        self.assertEqual(blocks(self.plan(sheet=sheet)), {"target_length"})

    def test_manual_numbers_only_gate_fields_used_by_the_current_prompt(self):
        for key in ("camera", "sound", "speaker", "dialogue", "listener", "exit", "lines"):
            with self.subTest(key=key):
                patch = {key: "@图片7"}
                if key == "lines":
                    patch[key] = [dict(speaker="船长", dialogue="看 @图片7")]
                if key == "speaker":
                    patch["dialogue"] = "快回家。"
                video = self.plan(shot="S03", patch=patch)
                self.assertIn("manual_index", blocks(video))
                image = self.plan(sheet={**video["sheet"], "goal": "image"})
                self.assertEqual(blocks(image), set())
                self.assertNotIn("@图片7", image["clips"][2]["prompt"])
                self.assertEqual(video["sheet"]["rows"], image["sheet"]["rows"])
        edit = dict(decision="skip", fix="使用 @图片7", reason="保留原版")
        self.assertNotIn("manual_index", blocks(self.plan(shot="S03", patch=edit)))
        for key in ("entry", "scene", "intent", "action", "scale"):
            with self.subTest(key=key):
                sheet = self.plan(shot="S03", patch={key: "@image7"})["sheet"]
                self.assertIn("manual_index", blocks(self.plan(sheet={**sheet, "goal": "image"})))

    def test_invalid_input_cannot_rebind_shots_or_inject_capabilities(self):
        before = self.app.view()
        sheet = self.plan()["sheet"]
        rows = sheet["rows"]
        for x in (dict(project="missing"), dict(episode="missing"), dict(version=True),
                  dict(version=1), dict(sheet={**sheet, "rows": rows[::-1]}),
                  dict(sheet={**sheet, "rows": rows + [rows[0]]}),
                  dict(sheet={**sheet, "rows": rows[1:]}),
                  dict(sheet={**sheet, "ratio": "32:9"}), dict(sheet={**sheet, "goal": "submit"}),
                  dict(sheet={**sheet, "platformAuthorized": True})):
            with self.subTest(query=list(x)), self.assertRaises(ValueError):
                self.plan(**x)
        for edit in (dict(id="S01"), dict(seconds=True), dict(seconds=float("nan")),
                     dict(afterSeconds=-1), dict(action="浮标\0声"), dict(action="夜" * 1501),
                     dict(refs=[ref("shot-3-v2")]), dict(refs=[ref("missing")]),
                     dict(refs=[ref("port")] * 2), dict(refs=[dict(**ref("port"), path="file")]),
                     dict(checks=[dict(id="../outside")]), dict(checks=[dict(id="example-001")] * 2),
                     dict(authorization="禁止注入")):
            with self.subTest(patch=list(edit)), self.assertRaises(ValueError):
                self.plan(shot="S03", patch=edit)
        self.assertEqual(before, self.app.view())

    def test_reference_numbers_and_frame_conflicts_gate_confirmation(self):
        cases = [
            ("S01", {"refs": [ref("port", "end")]}, "end_only"),
            ("S02", {"refs": [ref("port", "start"), ref("look", "start")]}, "duplicate_frame"),
            ("S03", {"refs": [ref("port", "start")]}, "two_starts"),
            ("S03", {"refs": [ref("look", ignore="")]}, "incomplete"),
            ("S03", {"refs": [ref("look", ignore="@图片 7")]}, "manual_index"),
            ("S03", {"action": "沿用 @image2 的机位"}, "manual_index"),
        ]
        for shot, edit, code in cases:
            with self.subTest(code=code, shot=shot):
                self.assertIn(code, blocks(self.plan(shot=shot, patch=edit)))
        sheet = self.plan()["sheet"]
        sheet["brief"] = "复用 @图3 的道具"
        saved = self.save(self.plan(sheet=sheet))
        self.assertIn("global_index", blocks(saved))
        with self.assertRaises(ValueError):
            self.app.change("plan_confirm", stamp(saved))
        self.assertFalse(self.plan()["confirmed"])

    def test_one_start_and_end_per_clip_across_shot_boundaries(self):
        for pins in (["start"], ["end"], ["start", "end"]):
            sheet = self.plan()["sheet"]
            first, second = sheet["rows"][:2]
            first["refs"] = [ref(k, role) for k, role in zip(("port", "look"), pins)]
            second["refs"] = [ref(k, role) for k, role in zip(("look", "post"), pins)]
            with self.subTest(pins=pins):
                self.assertIn("clip_frame", blocks(self.plan(sheet=sheet)))
                second["join"] = "separate"
                separate = self.plan(sheet=sheet)
                self.assertNotIn("clip_frame", blocks(separate))
                self.assertEqual(separate["clips"][0]["shots"], ["S01"])
                self.assertEqual(separate["clips"][1]["shots"], ["S02"])

    def test_unsplit_dialogue_remains_a_warning_after_import(self):
        voices = "邮差：「等一等！」船长：「上船吧。」"
        text = "S11 | 近景 | 两人隔岸对望 | " + voices + " | 固定 | 5秒"
        incoming = dict(**DEMO, text=text)
        parsed = call(self.app, "breakdown", incoming)
        self.assertTrue(parsed["canImport"])
        self.assertIn("voice_review", [i["code"] for i in parsed["issues"]])
        call(self.app, "shots_import", dict(**incoming, signature=parsed["signature"]))
        p = self.plan()
        self.assertIn(("S11", "voice_review", "warning"),
                      [(i["shot"], i["code"], i["level"]) for i in p["issues"]])
        self.assertEqual(p["sheet"]["rows"][-1]["sound"], voices)
        self.assertEqual(p["clips"][-1]["prompt"].count(voices), 1)
        ctx = call(self.app, "context", dict(**DEMO, shot="S11"))
        self.assertIn("voice_review", [i["code"] for i in ctx["direction"]["issues"]])
        revised = self.plan(shot="S11", patch=dict(speaker="邮差", dialogue="等一等！", sound="潮水声"))
        self.assertNotIn("voice_review", [i["code"] for i in revised["issues"]])

    def test_feedback_binding_skip_requires_reason_and_adopt_scopes_the_edit(self):
        feedback = call(self.app, "context", dict(**DEMO, shot="S03"))["reviews"][0]
        edit = dict(target=feedback["job"], feedbackId=feedback["id"], priority="must",
                    keep="留住原有光束", fix="晚半拍回头", evidence="第 2 秒，灯未亮")
        for update, code in [({}, "unresolved_feedback"), ({"decision": "skip"}, "skip"),
                             ({"decision": "adopt", "keep": ""}, "edit"),
                             ({"decision": "adopt", "target": "shot-3-v2"}, "feedback"),
                             ({"decision": "adopt", "target": "shot-4"}, "target")]:
            with self.subTest(code=code):
                self.assertIn(code, blocks(self.plan(shot="S03", patch={**edit, **update})))
        waiting = self.plan(shot="S05", patch={**edit, "target": "shot-5",
                                              "decision": "adopt", "feedbackId": ""})
        self.assertIn("target_wait", blocks(waiting))
        skipped = self.plan(shot="S03", patch=dict(**edit, decision="skip", reason="按原节奏"))
        self.assertEqual(skipped["blockers"], 0)
        self.assertNotIn(edit["fix"], skipped["clips"][1]["prompt"])
        sheet = skipped["sheet"]
        sheet.update(goal="revision")
        self.assertIn("no_edit", blocks(self.plan(sheet=sheet)))
        sheet["rows"][2]["decision"] = "adopt"
        p = self.confirm(self.save(self.plan(sheet=sheet)))
        clip = p["clips"][1]
        self.assertEqual((clip["revisionTargets"], clip["sourceKeys"]), (["S03"], [feedback["job"]]))
        self.assertIn(edit["keep"], clip["spans"][0]["text"])
        self.assertIn(edit["fix"], clip["spans"][0]["text"])
        self.assertNotIn(edit["fix"], clip["spans"][1]["text"])
        self.assertNotIn(edit["evidence"], clip["prompt"])
        self.assertEqual(call(self.app, "context", dict(**DEMO, shot="S03"))["reviews"], [feedback])

    def test_confirmed_copy_cannot_be_replayed_after_rollback_or_revocation(self):
        v1 = self.save(self.plan())
        with self.assertRaises(ValueError):
            self.save(v1)
        for tool in ("plan_confirm", "plan_revoke", "plan_restore"):
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                call(self.app, tool, stamp(v1, actor="导演"))
        with self.assertRaises(ValueError):
            self.app.change("plan_confirm", stamp(v1), actor="Codex")
        old_tab = self.plan(shot="S03", patch={"camera": "侧面跟拍"})
        locked = self.confirm(v1)
        with self.assertRaises(ValueError):
            self.app.change("plan_revoke", stamp(locked, reason="  "))
        edit = dict(shot="S03", patch={"camera": "侧面跟拍"})
        with self.assertRaises(ValueError):
            call(self.app, "plan_patch", stamp(old_tab, **edit))
        current = self.plan(**edit)
        with self.assertRaises(ValueError):
            call(self.app, "plan_patch", stamp(current, shot="S03", patch={"camera": "拉远"}))
        call(self.app, "plan_patch", stamp(current, **edit))
        v2 = self.plan()
        self.assertEqual(v2["change"], dict(settings=[], shots=[]))
        self.assertEqual(v2["revisions"][0]["change"]["shots"], [dict(shot="S03", fields=["运镜"])])
        old = self.plan(version=1)
        self.assertFalse(old["confirmed"])
        self.assertEqual(old["sheet"], v1["sheet"])
        with self.assertRaises(ValueError):
            self.app.change("plan_restore", stamp(locked, version=1))
        self.app.change("plan_restore", stamp(old, version=1))
        v3 = self.plan()
        self.assertEqual(v3["sheet"], v1["sheet"])
        self.assertEqual((v3["version"], v3["state"], v3["revisions"][0]["source"]), (3, "draft", 1))
        self.assertEqual(self.plan(version=2)["sheet"], v2["sheet"])
        new = self.confirm(v3)
        self.app.change("plan_revoke", stamp(new, reason="收回，等待试读"))
        with self.assertRaises(ValueError):
            self.app.change("plan_confirm", stamp(v3))
        restored = Workspace(self.root / "studio", live=False)
        status = call(restored, "context", dict(**DEMO, shot="S03"))["direction"]
        self.assertEqual((status["state"], status["confirmed"], status["version"]), ("revoked", False, 3))
        self.assertEqual([a["action"] for a in restored.view()["audit"]][::-1],
                         ["plan_save", "plan_confirm", "plan_patch", "plan_restore", "plan_confirm", "plan_revoke"])

    def test_two_simultaneous_edits_commit_one_matching_audit_record(self):
        self.save(self.plan())
        ready = Barrier(2, timeout=5)

        def writer(camera):
            edit = dict(shot="S03", patch=dict(camera=camera))
            draft = self.plan(**edit)
            ready.wait()
            try:
                call(self.app, "plan_patch", stamp(draft, **edit))
            except ValueError:
                return None
            return camera

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(writer, ["俯视固定", "跟随邮差"]))
        self.assertEqual(results.count(None), 1)
        current = self.plan()
        self.assertEqual(current["version"], 2)
        self.assertIn(current["sheet"]["rows"][2]["camera"], [s for s in results if s])
        self.assertEqual([a["action"] for a in self.app.view()["audit"]], ["plan_patch", "plan_save"])

    def test_new_review_and_reselection_do_not_revive_prior_confirmation(self):
        choose = dict(project="demo", job="port", reason="核对灯塔位置")
        self.app.change("choice", dict(**choose, choice="approve"))
        locked = self.confirm(self.save(self.plan()))
        feedback = dict(**DEMO, shot="S03", job="shot-3-v2", note="画面可用", verdict="pass")
        call(self.app, "feedback", feedback)
        self.assertEqual(self.plan()["signature"], locked["signature"])
        self.app.change("choice", dict(**choose, choice="reject"))
        self.assertIn("not_ready", blocks(self.plan()))
        self.app.change("choice", dict(**choose, choice="approve"))
        changed = self.plan()
        self.assertEqual((changed["blockers"], changed["state"], changed["confirmed"]), (0, "stale", False))
        locked = self.confirm(self.save(changed))
        feedback.update(job="port", verdict="revise", note="栏杆需核对")
        call(self.app, "feedback", feedback)
        self.assertIn("not_ready", blocks(self.plan()))
        call(self.app, "feedback", {**feedback, "verdict": "pass", "note": "核对后通过"})
        self.app.change("choice", dict(**choose, choice="approve"))
        changed = self.plan()
        self.assertEqual((changed["blockers"], changed["state"], changed["stage"]), (0, "stale", "save"))
        with self.assertRaises(ValueError):
            self.app.change("plan_revoke", stamp(locked, reason="依据已经改变"))
        self.confirm(self.save(changed))
        # A second pass on a referenced job also carries a new review identity.
        call(self.app, "feedback", {**feedback, "job": "look", "verdict": "pass"})
        self.assertEqual(self.plan()["state"], "stale")

    def test_policy_is_opt_in_scoped_and_revocation_invalidates_signed_plan(self):
        candidate = self.app.view()["projects"][0]["candidates"][0]
        link = dict(project="demo", candidate=candidate["id"])
        route = dict(**DEMO, shot="S03")
        self.confirm(self.save(self.plan()))
        with self.assertRaises(ValueError):
            self.app.change("reuse", {**link, **route})
        self.app.change("decide", dict(**link, state="approved"))
        self.assertTrue(self.plan()["confirmed"])
        self.assertEqual(self.plan()["policies"], {})
        with self.assertRaises(ValueError):
            self.app.change("reuse", dict(**link, episode="E02", shot="S06"))
        self.app.change("reuse", {**link, **route, "note": "核对视线的触发点"})
        revised = self.plan()
        self.assertEqual(revised["state"], "stale")
        self.assertEqual(revised["policies"]["S03"][0]["id"], candidate["id"])
        self.assertEqual(self.plan(episode="E02")["policies"], {})
        self.confirm(self.save(revised))
        self.app.change("decide", dict(**link, state="revoked", reason="手电与灯塔的触发点不同"))
        current = self.plan()
        self.assertEqual((current["state"], current["policies"]), ("stale", {}))
        ctx = call(self.app, "context", route)
        self.assertFalse(ctx["direction"]["confirmed"])
        self.assertEqual((ctx["uses"], ctx["experience"]), ([], []))
        with self.assertRaises(ValueError):
            self.app.change("plan_confirm", stamp(current))

    def test_specialty_evidence_private_pack_change_loss_and_backup(self):
        rule = dict(id="video-912", title="灯光与视线", source="合成检查库", type="video",
                    topic="动作", tags=["光束", "亮度"], check="私库原文不随底稿导出", boundary="仅限背光")
        techniques.LOCAL.write_text(json.dumps([rule]), encoding="utf8")
        techniques.LOCAL.chmod(0o600)
        self.assertEqual(call(self.app, "techniques", dict(type="video", query="亮度 视线"))["items"], [rule])
        for result, note, code in [("pending", "", "pending_check"), ("revise", "光束过早", "check_revise"),
                                   ("pass", "", "check_evidence"), ("skip", "", "check_evidence")]:
            check = dict(id=rule["id"], result=result, note=note)
            self.assertIn(code, blocks(self.plan(shot="S03", patch=dict(checks=[check]))))
        check = dict(id=rule["id"], result="pass", note="第 2 秒光束先出现")
        self.confirm(self.save(self.plan(shot="S03", patch=dict(checks=[check]))))
        blob = self.app.change("export", {})
        validate_restore(blob)
        self.assertIn(check["note"], blob.decode())
        self.assertNotIn(rule["check"], blob.decode())
        rule.update(check="更新后的检查要点")
        techniques.LOCAL.write_text(json.dumps([rule]), encoding="utf8")
        self.assertEqual(self.plan()["state"], "stale")
        techniques.LOCAL.unlink()
        self.assertIn("check_lost", blocks(self.plan()))
        backup.restore(blob, self.root / "restore")
        other = Workspace(self.root / "restore", live=False)
        p = call(other, "plan", DEMO)
        self.assertEqual(p["sheet"]["rows"][2]["checks"], [check])
        self.assertEqual((p["state"], p["confirmed"]), ("stale", False))

    def test_changed_shot_requires_new_check_evidence_or_matching_explicit_recheck(self):
        check = dict(id="example-001", result="pass", note="光束先过水面")
        first = self.confirm(self.save(self.plan(shot="S03", patch=dict(checks=[check]))))
        edit = dict(shot="S03", patch=dict(action="灯光照到水面，邮差才转过头。"))
        changed = self.plan(**edit)
        self.assertIn("check_stale", blocks(changed))
        stale = self.save(changed)
        self.assertIn("check_stale", blocks(stale))
        issue = next(i for i in stale["issues"] if i["code"] == "check_stale")
        self.assertEqual(issue["shot"], "S03")
        self.assertEqual(stale["sheet"]["rows"][2]["checks"], [check])
        with self.assertRaises(ValueError):
            self.app.change("plan_confirm", stamp(stale))
        recheck = dict(shot="S03", id=check["id"], stamp=issue["stamp"])
        next_change = self.plan(shot="S03", patch={"action": "灯光落在远处的船上。"})
        self.assertNotEqual(next(i["stamp"] for i in next_change["issues"] if i["code"] == "check_stale"),
                            recheck["stamp"])
        new_note = self.plan(shot="S03", patch=dict(checks=[{**check, "note": "复核改稿后人物转头时机"}]))
        self.assertNotIn("check_stale", blocks(new_note))
        accepted = self.plan(rechecks=[recheck])
        self.assertNotIn("check_stale", blocks(accepted))
        approved = self.confirm(self.save(accepted, rechecks=[recheck]))
        self.assertEqual((approved["version"], approved["sheet"]), (3, changed["sheet"]))
        self.assertEqual(self.plan(version=1)["sheet"], first["sheet"])
        self.assertIn("check_stale", blocks(self.plan(version=2)))
        self.assertNotIn("check_stale", blocks(self.plan()))

    def test_recheck_binds_project_episode_and_version_but_saved_evidence_stays_stable(self):
        first = call(self.app, "project_create", dict(title="甲", episode="首集", mode="production"))["id"]
        other = call(self.app, "project_create", dict(title="乙", episode="首集", mode="production"))["id"]
        call(self.app, "episode_add", dict(project=first, title="续集"))
        routes = [dict(project=pid, episode=e["id"]) for pid in (first, other)
                  for e in call(self.app, "context", dict(project=pid))["episodes"]]
        self.assertEqual(len(routes), 3)
        check = dict(id="example-001", result="pass", note="渡轮靠岸后再停下")

        def token(plan):
            issue = next(i for i in plan["issues"] if i["code"] == "check_stale")
            return {k: issue[k] for k in ("shot", "id", "stamp")}

        evidence, previews, saved = [], [], []
        for route in routes:
            args = dict(**route, text=SCRIPT)
            parsed = call(self.app, "breakdown", args)
            call(self.app, "shots_import", dict(**args, signature=parsed["signature"]))
            approved = self.confirm(self.save(self.plan(route, shot="S01", patch=dict(checks=[check]))))
            changed = self.plan(route, shot="S01", patch=dict(action="渡轮静止"))
            stale = self.save(changed)
            self.assertEqual(changed["signature"], stale["signature"])
            self.assertFalse(stale["outdated"])
            self.assertEqual(approved["checkStamps"], stale["checkStamps"])
            evidence.append(approved["checkStamps"])
            previews.append(token(changed))
            saved.append(token(stale))
        self.assertEqual(evidence[0], evidence[1])
        self.assertEqual(evidence[1], evidence[2])
        self.assertEqual(len({x["stamp"] for x in previews + saved}), 6)
        for index, route in enumerate(routes):
            for wrong in previews + [x for x in saved if x != saved[index]]:
                self.assertIn("check_stale", blocks(self.plan(route, rechecks=[wrong])))
            rechecks = [saved[index]]
            reviewed = self.plan(route, rechecks=rechecks)
            self.assertEqual(blocks(reviewed), set())
            accepted = self.confirm(self.save(reviewed, rechecks=rechecks))
            self.assertNotEqual(accepted["checkStamps"], evidence[index])
            self.assertEqual(self.plan(route)["signature"], accepted["signature"])

    def test_roster_edits_expire_import_preview_and_keep_old_history(self):
        self.confirm(self.save(self.plan()))
        incoming = dict(**DEMO, text=SCRIPT.replace("S01", "S11").replace("S02", "S12"))
        preview = call(self.app, "breakdown", incoming)
        self.assertTrue(preview["canImport"])
        for shot, brief in [("S\x0107", ""), ("S07\nS08", ""), ("S07", "异常\x02内容")]:
            with self.subTest(shot=shot), self.assertRaises(ValueError):
                call(self.app, "shot_add", dict(**DEMO, shot=shot, title="靠岸", brief=brief))
        call(self.app, "shot_add", dict(**DEMO, shot="S07", title="靠岸"))
        self.assertEqual(self.plan()["state"], "stale")
        with self.assertRaises(ValueError):
            call(self.app, "shots_import", dict(**incoming, signature=preview["signature"]))
        updated = call(self.app, "breakdown", incoming)
        call(self.app, "shots_import", dict(**incoming, signature=updated["signature"]))
        p = self.plan()
        self.assertEqual((p["version"], p["state"], p["revisions"][0]["source"]), (2, "draft", "import"))
        self.assertEqual(p["revisions"][1]["shots"], 5)
        self.assertEqual([r["id"] for r in p["sheet"]["rows"]][-3:], ["S07", "S11", "S12"])
        corrupt = backup.decode(self.app.change("export", {}))
        corrupt["projects"][0]["plans"]["E01"][0]["sheet"]["rows"][0]["seconds"] = -1
        with self.assertRaises(ValueError):
            validate_restore(backup.encode(corrupt))

    def test_shot_limit_is_shared_by_manual_entry_and_import(self):
        rows = [f"S{i:03} | 近景 | 走到堤边 | 海浪声 | 固定 | 2秒" for i in range(6, 501)]
        draft = dict(**DEMO, text="\n".join(rows))
        parsed = call(self.app, "breakdown", draft)
        self.assertTrue(parsed["canImport"])
        call(self.app, "shots_import", dict(**draft, signature=parsed["signature"]))
        with self.assertRaises(ValueError):
            call(self.app, "shot_add", dict(**DEMO, shot="S501", title="渡轮离岸"))
        more = dict(**DEMO, text="S501 | 远景 | 渡轮离岸 | 汽笛 | 固定 | 3秒")
        overflow = call(self.app, "breakdown", more)
        self.assertFalse(overflow["canImport"])
        with self.assertRaises(ValueError):
            call(self.app, "shots_import", dict(**more, signature=overflow["signature"]))
        p = self.plan()
        self.assertEqual((p["version"], len(p["sheet"]["rows"]), p["blockers"]), (1, 500, 0))

    def test_restore_only_changes_shots_present_in_the_historical_version(self):
        first = self.save(self.plan())
        incoming = dict(**DEMO, text=SCRIPT.replace("S01", "S11").replace("S02", "S12"))
        parsed = call(self.app, "breakdown", incoming)
        call(self.app, "shots_import", dict(**incoming, signature=parsed["signature"]))
        sheet = self.plan()["sheet"]
        sheet["rows"][2].update(camera="从侧面拍邮差")
        sheet["rows"][-1].update(listener="船长点头", reactionSeconds=.5,
                                 refs=[ref("look", "look", "领口", "背景")],
                                 checks=[dict(id="example-002", result="pass", note="听者点头")])
        current = self.save(self.plan(sheet=sheet))
        before = call(self.app, "context", dict(**DEMO, shot="S12"))["shot"]["origin"]
        preview = self.plan(version=1)
        self.assertEqual(preview["sheet"]["rows"][:5], first["sheet"]["rows"])
        self.assertEqual(preview["sheet"]["rows"][5:], current["sheet"]["rows"][5:])
        self.assertEqual([d["shot"] for d in preview["change"]["shots"]], ["S03"])
        self.app.change("plan_restore", stamp(preview, version=1))
        after = self.plan()
        self.assertEqual((after["version"], after["state"], after["blockers"]), (4, "draft", 0))
        self.assertEqual(after["sheet"], preview["sheet"])
        self.assertEqual(self.plan(version=3)["sheet"], current["sheet"])
        self.assertEqual(call(self.app, "context", dict(**DEMO, shot="S12"))["shot"]["origin"], before)

    def test_http_and_cli_share_preview_and_saved_context_across_processes(self):
        # Reuse the integration fixture's temporary offline server and CLI harness.
        web = test_integration.IntegrationTests()
        web.setUp()
        self.addCleanup(web.doCleanups)
        pid = web.call("project_create", title="离线新片", episode="第一集", mode="production")["id"]
        eid = web.call("context", project=pid)["episodes"][0]["id"]
        route = dict(project=pid, episode=eid)
        payload = {**route, "text": SCRIPT}
        archive = web.root / "export.json"
        with web.serve():
            before = web.request("/api/state")
            for url, args in (("/api/breakdown", payload), ("/api/plan", route)):
                web.request(url, msg=args, headers={"X-Studio": ""}, status=403)
                web.request(url, msg=args, headers={"Origin": "https://invalid.example"}, status=403)
                web.request(url, msg=["wrong"], status=400)
            preview = web.call("breakdown", **payload)
            self.assertEqual(web.request("/api/breakdown", msg=payload), preview)
            self.assertEqual(before, web.request("/api/state"))
            approved = {**payload, "signature": preview["signature"]}
            web.action("shots_import", {**approved, "text": SCRIPT.replace("4秒", "3秒")}, status=400)
            self.assertEqual(before, web.request("/api/state"))
            web.call("shots_import", **approved)
            web.action("shots_import", approved, status=400)
            p = web.request("/api/plan", msg=route)
            self.assertEqual(p, web.call("plan", **route))
            self.assertEqual((p["version"], p["totalSeconds"], p["blockers"]), (1, 9, 0))
            self.assertEqual(p["clips"][0]["prompt"].count("你回来了。"), 1)
            edit = dict(shot="S02", patch={"camera": "停在信封上"})
            preview = web.request("/api/plan", msg={**route, **edit})
            web.call("plan_patch", **stamp(preview, **edit))
            web.action("plan_confirm", stamp(p), status=400)
            saved = web.call("plan", **route)
            web.cli("call", "plan_confirm", "-", payload=stamp(saved, actor="导演"), ok=False)
            web.action("plan_confirm", stamp(saved))
            view = web.call("context", **route, shot="S02")
            self.assertEqual(view["shot"]["origin"], dict(text=SCRIPT.splitlines()[-1], line=3, endLine=3))
            self.assertEqual(view["direction"]["row"]["camera"], "停在信封上")
            self.assertTrue(view["direction"]["confirmed"])
            self.assertFalse(view["direction"]["platformAuthorized"])
            web.cli("export", str(archive))
        restored = web.root / "empty"
        web.cli("restore", str(archive), str(restored))
        self.assertEqual(web.call("context", directory=restored, **route, shot="S02"), view)
        audit = Workspace(restored, live=False).view()["audit"]
        self.assertEqual([(a["action"], a["actor"]) for a in audit[1:4]],
                         [("plan_confirm", "导演"), ("plan_patch", "Codex"), ("shots_import", "Codex")])

    def production(self, identity, title):
        plan = dict(script="hidden-script", confirmation="hidden-authorization",
                    assets=[dict(id="dock", type="scene")], shots=[dict(id="S03", needs=["dock"])])
        job = test_snapshot.job
        jobs = [job("location", asset="scene", asset_id="dock", label="场地底图"),
                job("panel", asset="storyboard", shot="S03", refs=["location"], label="关键帧"),
                job("clip", kind="video", shot="S03", refs=["panel"], phase="pending", reserve=7,
                    spec={"model": "HappyWan", "prompt": "hidden-text"})]
        return test_snapshot.run(jobs, id=identity, title=title, workflowMode="production", plan=plan)

    def use_snapshot(self, name, *runs):
        # Create a new static file for each reading. The app never gets a writable connection.
        path = self.root / name
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE runs(id TEXT PRIMARY KEY, seq INTEGER NOT NULL, data TEXT NOT NULL)")
            for seq, run in enumerate(runs):
                db.execute("INSERT INTO runs VALUES(?,?,?)", (run["id"], seq, json.dumps(run)))
        path.chmod(0o400)
        self.app.external = lambda: snapshot.read(path)
        return path

    def snapshot_edit(self):
        return dict(shot="S03", patch=dict(action="灯灭后邮差转身", camera="固定", scale="中景", sound="汽笛",
                                        seconds=4, refs=[ref("panel", "composition")]))

    def test_snapshot_annotations_are_isolated_even_with_identical_shot_and_job_keys(self):
        first = self.production("hidden-a", "灯塔试片甲")
        twin = self.production("hidden-b", "灯塔试片乙")
        old = test_snapshot.run([], id="hidden-old", title="旧记录")
        path = self.use_snapshot("canvas.sqlite", first, twin, old)
        before = path.stat().st_mtime_ns, path.read_bytes(), set(self.root.iterdir())
        by_title = {p["title"]: dict(project=p["id"], episode="unassigned")
                    for p in self.app.external()["projects"]}
        a, b = by_title[first["title"]], by_title[twin["title"]]
        edit = self.snapshot_edit()
        pa, pb = self.plan(a, **edit), self.plan(b, **edit)
        self.assertFalse(pa["demo"])
        self.assertNotEqual(pa["base"], pb["base"])
        self.assertNotEqual(pa["signature"], pb["signature"])
        self.assertEqual(pa["blockers"], 0)
        with self.assertRaises(ValueError):
            self.plan(by_title[old["title"]])
        with self.assertRaises(ValueError):
            self.app.change("plan_patch", {**stamp(pa, **edit), **b, "base": pb["base"]})
        for tool, data in (("breakdown", dict(text=SCRIPT)), ("shots_import", dict(text=SCRIPT)),
                           ("shot_add", dict(shot="S04", title="新镜")),
                           ("plan", dict(shot="S03", patch={"refs": [ref("port")]}))):
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                call(self.app, tool, {**a, **data})
        self.confirm(self.save(pa))
        jobs = call(self.app, "context", dict(**a, shot="S03"))["jobs"]
        marker = next(j["revisionStamp"] for j in jobs if j["key"]=="panel")
        call(self.app, "feedback", dict(**a, shot="S03", job="panel", verdict="revise", note="本机意见甲", revisionStamp=marker))
        self.assertEqual(self.plan(a)["state"], "stale")
        self.assertEqual(self.plan(b)["version"], 0)
        ctx = call(self.app, "context", dict(**a, shot="S03"))
        self.assertEqual((ctx["costs"]["spent"], ctx["costs"]["reserved"], ctx["costs"]["available"]),
                         (10, 7, 83))
        self.assertEqual(ctx["reviews"][0]["note"], "本机意见甲")
        self.assertEqual([j["review"] for j in ctx["jobs"][:2]], ["pass", "pass"])
        self.assertEqual(call(self.app, "context", dict(**b, shot="S03"))["reviews"], [])
        blob = self.app.change("export", {})
        validate_restore(blob)
        state = backup.decode(blob)
        self.assertEqual(set(state["annotations"]), {a["project"]})
        self.assertEqual([p["source"] for p in state["projects"]], ["demo"])
        self.assertNotIn(first["title"], blob.decode())
        self.assertNotIn("场地底图", blob.decode())
        self.assertNotRegex(blob.decode() + json.dumps(ctx), "hidden-|internal-|userQuote|nodeId|outputHash")
        self.assertEqual(before, (path.stat().st_mtime_ns, path.read_bytes(), set(self.root.iterdir())))
        backup.restore(blob, self.root / "restored")
        recovered = Workspace(self.root / "restored", live=False)
        with self.assertRaises(ValueError):
            call(recovered, "plan", a)
        recovered.external = lambda: snapshot.read(path)
        self.assertEqual(call(recovered, "plan", a), self.plan(a))

    def test_snapshot_changed_upstream_content_invalidates_even_if_approved_under_same_key(self):
        raw = self.production("hidden-p", "海港")
        self.use_snapshot("first.sqlite", raw)
        route = dict(project=self.app.external()["projects"][0]["id"], episode="unassigned")
        initial = self.confirm(self.save(self.plan(route, **self.snapshot_edit())))
        # Counters and polling timestamps do not change the approved creative inputs.
        raw["usage"]["totalCredits"] = 55
        raw["jobs"][0]["checkedAt"] = "2026-01-01T10:11:12Z"
        self.use_snapshot("poll.sqlite", raw)
        self.assertEqual(self.plan(route)["signature"], initial["signature"])
        before_edit = self.plan(route, shot="S03", patch={"sound": "远处汽笛"})
        changed = deepcopy(raw)
        location = changed["jobs"][0]
        location["outputHash"] = location["userDecision"]["outputHash"] = "hidden-new-output"
        location["review"]["reviewId"] = location["userDecision"]["reviewId"] = "hidden-new-review"
        self.use_snapshot("new.sqlite", changed)
        current = self.plan(route)
        self.assertEqual((current["state"], current["confirmed"], current["blockers"]), ("stale", False, 0))
        self.assertNotEqual(current["signature"], initial["signature"])
        with self.assertRaises(ValueError):
            call(self.app, "plan_patch", stamp(before_edit, shot="S03", patch={"sound": "远处汽笛"}))
        self.confirm(self.save(current))
        location["userDecision"]["reviewId"] = "obsolete"
        self.use_snapshot("outdated.sqlite", changed)
        self.assertIn("not_ready", blocks(self.plan(route)))
        changed["jobs"] = [location]
        self.use_snapshot("lost.sqlite", changed)
        missing = self.plan(route)
        self.assertIn("missing", blocks(missing))
        self.assertFalse(missing["confirmed"])
        self.assertEqual(missing["sheet"]["rows"][0]["refs"][0]["key"], "panel")
