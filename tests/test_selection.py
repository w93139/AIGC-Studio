"""Editorial choices use only isolated, fictional, immutable revisions."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from studio import backup, directing, model, selection, techniques
from studio.db import validate_restore
from tests import test_integration


SCOPE = dict(project="demo", episode="E01")
NOTE = dict(shot="S03", priority="must", keep="背面构图", evidence="初剪里转头早于光束",
            fix="灯扫至海面后停半拍再回头")


def codes(item, key="hard"):
    return {f["code"] for f in item[key]}


class SelectionTests(TestCase):
    def setUp(self):
        self.p = model.initial()["projects"][0]
        model.summarize(self.p)
        self.view = {"projects": [self.p]}
        self.pack = {i["id"]: i for i in techniques.EXAMPLES}
        stub = patch.object(techniques, "index", return_value=self.pack)
        stub.start()
        self.addCleanup(stub.stop)

    def save(self, *, shot="S03", sheet=None, episode="E01", **patches):
        where = dict(SCOPE, episode=episode)
        edit = dict(sheet=sheet) if sheet else dict(shot=shot, patch=patches)
        plan = directing.build(self.p, dict(**where, **edit))
        args = {**where, **{k: plan[k] for k in ("base", "signature", "sheet")}}
        directing.write(self.p, self.p, "plan_save", args, "导演", "t" + str(plan["latest"] + 1))
        return deepcopy(plan["sheet"])

    def read(self, **args):
        before = deepcopy(self.view)
        result = selection.preview(self.view, {**SCOPE, **args})
        self.assertEqual(self.view, before)
        self.assertEqual(result, json.loads(json.dumps(result, ensure_ascii=False, allow_nan=False)))
        return result

    def payload(self, winner, *, edits=None, **args):
        report = self.read(**args)
        return {**SCOPE, **args, "winner": winner, "reason": "选稿测试", "edits": edits or [],
                "signature": report["signature"]}

    def decide(self, args, *, actor="导演"):
        return selection.write(self.p, self.p, "selection_decide", args, actor, "t5")

    def test_defaults_use_two_recent_versions_and_do_not_prefer_newer_text(self):
        self.assertFalse(self.read()["available"])
        self.save()
        self.assertFalse(self.read()["available"])
        self.save(camera="镜头跟随转头，保持景别")
        self.save(intent="把注意力留给光束")
        report = self.read()
        self.assertEqual((report["reference"], report["versions"], report["shortlist"]), (2, [2, 3], [2, 3]))
        self.assertNotIn("winner", report)
        self.assertEqual(report["candidates"][1]["changes"], [dict(shot="S03", fields=["意图"])])
        self.assertNotIn("把注意力留给光束", json.dumps(report, ensure_ascii=False))
        self.assertEqual(self.read(versions=[3, 2, 1], reference=2)["shortlist"], [3, 2, 1])
        self.assertEqual(self.read(versions=[1, 3], reference=2, locks=["camera"])["shortlist"], [3])
        self.assertEqual(self.read(episode="E02")["history"], [])

    def test_duration_timing_and_camera_locks_apply_independently(self):
        self.save()
        sheet = self.save(seconds=4, camera="摇镜")
        sheet["rows"][3]["seconds"] += 1
        self.save(sheet=sheet)
        report = self.read(versions=[1, 2, 3])
        one, two, three = report["candidates"]
        self.assertEqual([item["seconds"] for item in (one, two, three)], [22, 21, 22])
        self.assertEqual(report["shortlist"], [1, 3])
        self.assertEqual(codes(two), {"duration"})
        self.assertEqual(codes(three), set())
        item = self.read(versions=[1, 3], locks=["camera", "timing"])["candidates"][1]
        self.assertEqual(codes(item), {"camera", "timing"})
        self.assertEqual({f["shot"] for f in item["hard"]}, {"S03", "S04"})
        self.assertTrue(all(i["eligible"] for i in self.read(locks=[])["candidates"]))
        self.assertFalse(self.read(versions=[2, 3], reference=1, locks=["camera"])["shortlist"])

    def test_cues_lock_spoken_words_and_source_but_not_listener_or_timing(self):
        cue = dict(speaker="邮差", dialogue="好。", listener="船长看信", start=1, end=3, kind="on")
        self.save(lines=[cue])
        self.save(lines=[dict(cue, listener="船长抬头", start=0)])
        self.save(lines=[dict(cue, speaker="船长", kind="off")])
        report = self.read(versions=[1, 2, 3], reference=1)
        self.assertEqual(report["shortlist"], [1, 2])
        self.assertEqual(codes(report["candidates"][-1]), {"dialogue"})
        self.assertIn("第 1 句", report["candidates"][-1]["hard"][0]["message"])
        locked = self.read(versions=[1, 2], locks=["timing"])
        self.assertEqual(codes(locked["candidates"][-1]), {"timing"})
        self.save(lines=[dict(cue, dialogue="不要。")])
        self.assertEqual(self.read(versions=[1, 4])["shortlist"], [1])

    def test_single_cue_and_embedded_speech_get_separate_treatment(self):
        self.save(speaker="船长", dialogue="收到了。")
        self.save(speaker="船长", dialogue="没收到。")
        self.save(sound="海浪声，邮差说：“真的？”")
        self.assertEqual(codes(self.read(versions=[1, 2])["candidates"][1]), {"dialogue"})
        report = self.read()
        self.assertEqual(report["shortlist"], [])
        self.assertIn("unparsed", codes(report["candidates"][1], "watch"))
        self.assertTrue(report["candidates"][1]["eligible"])

    def test_reference_order_and_semantics_even_with_same_image_ids(self):
        sheet = self.save()
        refs = sheet["rows"][2]["refs"]
        self.save(refs=refs[::-1])
        self.save(refs=[dict(refs[0], ignore="色调"), refs[1]])
        report = self.read(versions=[1, 2, 3])
        self.assertEqual(report["shortlist"], [1])
        for item in report["candidates"][1:]:
            self.assertIn("refs", codes(item))
        self.assertEqual(self.read(versions=[1, 2, 3], locks=[])["shortlist"], [1, 2, 3])

    def test_shared_inputs_and_different_local_repair_burden(self):
        self.save(shot="S01", actionSeconds=12)
        self.save(shot="S03", actionSeconds=12)
        report = self.read()
        self.assertEqual([(x["shot"], x["kind"]) for x in report["common"]], [("S01", "local")])
        self.assertEqual(report["shortlist"], [1])
        self.assertTrue(report["candidates"][1]["eligible"])
        self.assertEqual({x["shot"] for x in report["candidates"][1]["local"] if not x["common"]}, {"S03"})
        self.decide(self.payload(2, edits=[NOTE]))
        self.assertEqual(self.read()["history"][0]["winner"], 2)

    def test_common_blockers_preserved_but_not_repeated_in_shortlist(self):
        self.save(seconds=None)
        self.save(camera="仰拍")
        report = self.read()
        self.assertIn("duration_missing", {x["code"] for x in report["common"]})
        self.assertFalse(report["shortlist"])
        self.assertTrue(all(not item["eligible"] for item in report["candidates"]))
        with self.assertRaisesRegex(ValueError, "硬性"):
            self.decide(self.payload(2))
        self.decide(self.payload(None))
        self.assertIsNone(self.read()["history"][0]["winner"])

    def test_mixed_input_modes_and_shifting_brief_never_yield_an_automatic_pick(self):
        sheet = self.save()
        sheet["brief"] = "这里改成晴天"
        self.save(sheet=sheet)
        report = self.read()
        self.assertEqual(report["shortlist"], [])
        self.assertIn("settings", codes(report["candidates"][1], "watch"))
        sheet.update(goal="image", targetSeconds=None)
        self.save(sheet=sheet)
        report = self.read(versions=[1, 3], locks=[])
        self.assertIn("goal", codes(report["candidates"][1]))
        self.assertIsNone(report["candidates"][1]["seconds"])
        self.save(shot="S04", action="门缝透光")
        self.assertEqual(self.read()["shortlist"], [3, 4])

    def test_import_does_not_retroactively_add_shots_to_existing_candidates(self):
        self.save()
        add = dict(**SCOPE, text="S09 | 近景 | 倒一杯水 | 水声 | 固定 | 1秒")
        add["signature"] = directing.import_preview(self.view, add)["signature"]
        directing.import_text(self.p, add, "导演", "t2")
        self.assertEqual(len(directing.build(self.p, dict(**SCOPE, version=1))["sheet"]["rows"]), 6)
        a, b = self.read(locks=["shots"])["candidates"]
        self.assertEqual([len(i["shots"]) for i in (a, b)], [5, 6])
        self.assertIn("shots", codes(b))
        self.assertEqual(b["changes"], [dict(shot="S09", fields=["新增镜头"])])
        self.assertEqual(self.read(locks=[])["shortlist"], [])
        self.p["episodes"][0]["shots"].pop(1)
        self.assertTrue(all("missing_shots" in codes(c) for c in self.read()["candidates"]))

    def test_actor_reason_winner_and_revision_fields_are_enforced_together(self):
        self.save()
        self.save(camera="固定")
        good = self.payload(2, edits=[NOTE])
        before = deepcopy(self.p)
        with self.assertRaises(ValueError):
            self.decide(good, actor="Codex")
        for bad in ({"winner": None}, {"winner": 0}, {"winner": True}, {"winner": 1.0}, {"winner": 3},
                    {"reason": 20}, {"reason": "   "}, {"reason": "甲"*601}, {"reason": "不可\x00控制"},
                    {"approval": True}, {"project": "other"}, {"signature": ""}, {"edits": [NOTE]*6},
                    {"edits": [NOTE, NOTE]}, {"edits": True}, {"edits": [dict(NOTE, priority=42)]},
                    {"edits": [dict(NOTE, shot="S06")]}, {"edits": [dict(NOTE, keep="")]},
                    {"edits": [dict(NOTE, evidence="")]}, {"edits": [dict(NOTE, fix="x"*601)]},
                    {"edits": [dict(NOTE, data="额外字段")]}):
            with self.subTest(fields=list(bad)), self.assertRaises(ValueError):
                self.decide(good | bad)
        with self.assertRaises(ValueError):
            self.decide({k: v for k, v in good.items() if k != "winner"})
        self.assertEqual(self.p, before)
        self.decide(good)
        self.assertEqual({k: v for k, v in self.p.items() if k != "selections"}, before)
        self.assertEqual(self.read()["history"][0]["edits"], [NOTE])

    def test_signatures_guard_actor_replay_changes_in_inputs_and_superseding_decisions(self):
        self.save()
        self.save(shot="S01", intent="核对空间关系")
        original = self.payload(1)
        for bad in ({"reference": 2}, {"versions": [2, 1]}, {"locks": []}):
            with self.assertRaises(ValueError):
                self.decide(original | bad)
        self.decide(original)
        with self.assertRaises(ValueError):
            self.decide(original)
        later = self.payload(None)
        current = directing.build(self.p, SCOPE)
        command = dict(**SCOPE, signature=current["signature"], base=current["base"])
        directing.write(self.p, self.p, "plan_confirm", command, "导演", "t4")
        with self.assertRaises(ValueError):
            self.decide(later)
        self.assertFalse(self.read()["history"][0]["stale"])
        self.assertEqual(selection.for_context(self.p, "E01", "S03")["state"], "earlier")
        self.decide(self.payload(None))
        newest, older = self.read()["history"]
        self.assertFalse(newest["stale"])
        self.assertTrue(older["stale"])
        self.assertIn("后续", older["staleReason"])

    def test_plan_and_evidence_drift_cannot_turn_into_a_new_decision(self):
        self.save()
        self.save(camera="固定")
        current = self.payload(2)
        self.save(camera="缓慢转向")
        with self.assertRaises(ValueError):
            self.decide(current)
        self.decide(self.payload(3))
        pick = self.payload(2)
        self.p["mode"] = "explore"
        with self.assertRaises(ValueError):
            self.decide(pick)
        self.assertTrue(self.read()["history"][0]["stale"])
        self.p["mode"] = "production"
        self.p["jobs"][0]["label"] = "新内容"
        self.assertTrue(self.read()["history"][0]["stale"])
        self.assertIn("basis", codes(self.read()["candidates"][0]))
        with self.assertRaises(ValueError):
            self.decide(pick)

    def test_history_tracks_requested_fields_and_unplanned_edits_without_judging_quality(self):
        self.save()
        self.save(camera="向海面推近")
        self.decide(self.payload(2, edits=[NOTE]))
        self.assertIsNone(self.read()["history"][0]["review"][0]["changed"])
        self.save(priority="must")
        info = self.read()["history"][0]
        self.assertEqual(info["latest"], 2)
        self.assertTrue(info["stale"])
        self.assertFalse(info["review"][0]["changed"])
        self.save(shot="S04", scale="全景")
        self.save(camera="摇向海面")
        info = self.read()["history"][0]
        self.assertEqual(info["otherShots"], ["S04"])
        self.assertTrue(info["review"][0]["changed"])
        self.assertEqual(info["review"][0]["fields"], ["运镜"])
        self.assertIn("不能证明", info["review"][0]["message"])

    def test_context_never_projects_the_other_shot_or_an_earlier_version_request(self):
        def brief(shot="S03"):
            return selection.for_context(self.p, "E01", shot)

        self.assertIsNone(brief())
        self.save()
        self.save(camera="推向灯塔")
        note = dict(NOTE, shot="S01", evidence="不应串给别镜的原文")
        self.decide(self.payload(1, edits=[NOTE]))
        self.assertEqual(brief()["state"], "earlier")
        self.assertEqual(brief()["edits"], [])
        self.decide(self.payload(None))
        self.assertEqual(brief()["state"], "returned")
        self.assertEqual(brief()["edits"], [])
        self.decide(dict(self.payload(2, edits=[NOTE, note]), reason="只在整集选稿中阅读"))
        data = brief()
        self.assertEqual(data["state"], "active")
        self.assertEqual(data["edits"], [NOTE])
        self.assertEqual(brief("S04")["edits"], [])
        self.assertIsNone(brief("S06"))
        self.assertIsNone(selection.for_context(self.p, "E02", "S06"))
        body = json.dumps(data, ensure_ascii=False)
        self.assertNotIn(note["evidence"], body)
        self.assertNotIn("只在整集选稿中阅读", body)
        data["edits"][0]["fix"] = "不能改到原记录"
        self.assertEqual(brief()["edits"], [NOTE])
        self.p["jobs"][0]["label"] = "现场改名"
        self.assertEqual(brief()["state"], "stale")
        self.assertEqual(brief()["edits"], [])
        self.save(action="灯扫过海面后再回头")
        updated = brief()
        self.assertEqual((updated["latest"], updated["current"], updated["state"]), (2, 3, "stale"))
        self.assertEqual([r["shot"] for r in updated["review"]], ["S03"])
        self.assertTrue(updated["review"][0]["changed"])
        self.assertNotIn(NOTE["evidence"], json.dumps(updated, ensure_ascii=False))
        self.p["mode"] = "legacy"
        self.assertIsNone(brief())

    def test_priority_does_not_rewrite_the_directors_original_order(self):
        self.save()
        self.save(camera="摇向海面")
        edits = [dict(NOTE, priority="minor"), dict(NOTE, priority="normal"), NOTE]
        self.decide(self.payload(2, edits=edits))
        self.assertEqual(self.read()["history"][0]["edits"], edits)
        brief = selection.for_context(self.p, "E01", "S03")
        self.assertEqual([e["priority"] for e in brief["edits"]], ["must", "normal", "minor"])

    def test_inactive_timing_and_audio_cannot_exclude_a_still(self):
        image = directing.build(self.p, SCOPE)["sheet"]
        image["goal"] = "image"
        image["rows"][2]["refs"][0].update(start=0, end=4)
        self.save(sheet=image)
        self.p["jobs"].append(model.job("take", "试音", "audio", [], "登记", 0))
        model.summarize(self.p)
        image["rows"][2]["refs"][0].update(end=5)
        image["rows"][2]["media"] = [dict(key="take", kind="audio", role="sound", extract="水声", ignore="无")]
        self.save(sheet=image)
        self.assertEqual(self.read()["shortlist"], [1, 2])
        image["rows"][2]["refs"][0].update(owner="灯塔")
        self.save(sheet=image)
        self.assertEqual(codes(self.read()["candidates"][1]), {"refs"})

    def test_malformed_scope_candidate_or_custom_content_does_not_get_evaluated(self):
        self.save()
        self.save(camera="固定")
        for value in (None, [], {}, dict(SCOPE, episode=[]), dict(SCOPE, project="other"),
                      dict(SCOPE, episode="wrong"), dict(SCOPE, patch={}), dict(SCOPE, sheet={}),
                      dict(SCOPE, winner=1), dict(SCOPE, locks=[True]), dict(SCOPE, locks=["shots", "shots"]),
                      dict(SCOPE, locks=["ratio"]), dict(SCOPE, locks=None), dict(SCOPE, reference=1.0),
                      dict(SCOPE, reference=True), dict(SCOPE, reference=3), dict(SCOPE, versions=[1, 1]),
                      dict(SCOPE, versions=[1, 3]), dict(SCOPE, versions=[True, 2]), dict(SCOPE, versions=[1, 2.0]),
                      dict(SCOPE, versions=[1]), dict(SCOPE, versions=[1, 2, 1, 2]), dict(SCOPE, versions="12")):
            with self.subTest(query=value), self.assertRaises(ValueError):
                selection.preview(self.view, value)
        self.p["mode"] = "legacy"
        with self.assertRaises(ValueError):
            self.read()

    def test_restore_validates_saved_references_without_private_sources(self):
        self.save()
        self.save(camera="静止")
        self.decide(self.payload(2, edits=[NOTE]))
        self.decide(self.payload(None))
        records, plans = self.p["selections"], self.p["plans"]
        with patch.object(techniques, "index", side_effect=AssertionError("恢复不能依赖本地专项库")):
            selection.validate(records, plans, "demo")
        for bad in ({"project": "new"}, {"episode": "E02"}, {"id": records["E01"][1]["id"]},
                    {"winner": False}, {"winner": None}, {"basis": "no"}, {"latest": 1}, {"at": 0},
                    {"versions": [1, 3]}, {"edits": [dict(NOTE, shot="S06")]}, {"extra": 0}):
            with self.subTest(fields=list(bad)), self.assertRaises(ValueError):
                copy = deepcopy(records)
                copy["E01"][0].update(bad)
                selection.validate(copy, plans, "demo")

    def test_timing_and_reference_locks_include_cue_pace_audio_video_and_picture_details(self):
        for key, role in (("move", "video_ref"), ("take", "audio")):
            item = model.job(key, key, role, [], "手工登记", 0, review="pass")
            item["sourceSeconds"] = 10
            self.p["jobs"].append(item)
        model.summarize(self.p)
        media = [dict(key="move", kind="video", role="motion", owner="信", start=1, end=4,
                      offset=2, extract="折信动作", ignore="桌面"),
                 dict(key="take", kind="audio", role="voice", owner="邮差", start=2, end=4,
                      offset=0, extract="声线", ignore="环境声")]
        cue = dict(speaker="邮差", dialogue="来了。", kind="on", start=2, end=4)
        sheet = self.save(lines=[cue], media=media)
        self.save(lines=[dict(cue, pace="slow")])
        self.assertEqual(self.read(locks=["dialogue"])["shortlist"], [1, 2])
        self.assertEqual(self.read(locks=["timing"])["shortlist"], [1])
        self.save(media=[dict(media[0], offset=4), media[1]])
        self.assertEqual(codes(self.read()["candidates"][1]), {"refs"})
        self.save(media=[dict(media[0], offset=4), dict(media[1], start=1)])
        self.assertEqual(codes(self.read()["candidates"][1]), {"refs"})
        self.save(refs=[dict(sheet["rows"][2]["refs"][0], owner="灯塔"), sheet["rows"][2]["refs"][1]])
        self.assertEqual(codes(self.read()["candidates"][1]), {"refs"})
        self.save(media=[dict(media[0], offset=9), media[1]])
        item = self.read(locks=[])["candidates"][1]
        self.assertIn("source_review", codes(item, "watch"))
        self.assertTrue(item["eligible"])
        self.save(media=[dict(media[0], role="source", offset=9), media[1]])
        self.assertIn("source_duration", codes(self.read(locks=[])["candidates"][1]))

    def test_focus_shows_only_requested_original_shot_and_never_changes_decision_signature(self):
        self.save(action="侧身追光")
        self.save(action="转身停半拍")
        self.save(shot="S04", action="机舱内的景象")
        self.save(action="先抬眼")
        opts = dict(versions=[2, 4, 1], reference=3)
        plain = self.read(**opts)
        focused = self.read(**opts, focus="S03")
        self.assertEqual(plain["signature"], focused["signature"])
        self.assertNotIn("excerpts", plain)
        self.assertEqual([v["version"] for v in focused["excerpts"]], [2, 4, 1, 3])
        self.assertEqual([v["row"]["action"] for v in focused["excerpts"]],
                         ["转身停半拍", "先抬眼", "侧身追光", "转身停半拍"])
        self.assertNotIn("机舱内的景象", json.dumps(focused, ensure_ascii=False))
        self.assertTrue(all(v["row"] is None for v in self.read(focus="S06")["excerpts"]))
        self.assertNotIn("excerpts", self.read(focus="S03", episode="E02"))
        for invalid in ("", None, 0, [], "x" * 101):
            with self.assertRaises(ValueError):
                self.read(focus=invalid)
        self.decide(dict(self.payload(4, **opts), signature=focused["signature"]))

    def test_focus_hides_time_sound_and_motion_when_storyboard_is_still(self):
        sheet = self.save(dialogue="收到了", speaker="邮差", pace="slow")
        sheet["goal"] = "image"
        sheet["rows"][2]["refs"][0].update(owner="码头", start=0, end=1)
        self.save(sheet=sheet)
        movie, still = self.read(focus="S03")["excerpts"]
        self.assertEqual(movie["row"]["pace"], "slow")
        self.assertEqual(still["row"]["refs"][0]["owner"], "码头")
        self.assertNotIn("start", still["row"]["refs"][0])
        self.assertFalse(set(still["row"]) & {"seconds", "media", "sound", "speaker", "dialogue", "lines", "pace", "camera"})

    def test_realistic_snapshot_keeps_shared_evidence_but_does_not_change_the_source(self):
        sheet = directing.build(self.p, SCOPE)["sheet"]
        p = deepcopy(self.p)
        for key in model.details():
            p.pop(key)
        p.update(id="qj-fiction", source="qijing")
        p["jobs"][0]["revisionStamp"] = "asset-first"
        snapshot = dict(status="测试", projects=[p])
        original = deepcopy(snapshot)
        state, q = model.initial(), dict(project=p["id"], episode="E01")

        def view():
            return model.present(deepcopy(state), deepcopy(snapshot))

        def act(action, payload):
            return model.mutate(state, snapshot, action, payload, "导演")

        act("feedback", dict(project=p["id"], job="port", shot="S06", episode="E02",
                            revisionStamp="asset-first", verdict="pass", note="只在后篇可见的说明"))
        for size in ("全景", "远景"):
            sheet["rows"][2]["scale"] = size
            plan = directing.preview(view(), dict(**q, sheet=sheet))
            act("plan_save", dict(**q, sheet=sheet, base=plan["base"], signature=plan["signature"]))
        result = selection.preview(view(), q)
        self.assertEqual(result["shortlist"], [1, 2])
        self.assertNotIn("只在后篇可见", json.dumps(result, ensure_ascii=False))
        act("selection_decide", dict(**q, winner=1, reason="全景让动作清楚", signature=result["signature"]))
        self.assertEqual(original, snapshot)
        self.assertNotIn("selections", state["projects"][0])
        self.assertIn("selections", state["annotations"][p["id"]])
        validate_restore(backup.encode(state))
        p["jobs"][0]["revisionStamp"] = "new-same-name"
        new_result = selection.preview(view(), q)
        self.assertTrue(new_result["history"][0]["stale"])
        self.assertFalse(new_result["shortlist"])


class SelectionIntegrationTests(TestCase):
    def test_http_cli_restart_export_and_stale_write_rollback(self):
        web = test_integration.IntegrationTests()
        web.setUp()
        self.addCleanup(web.doCleanups)
        route = "/api/selection"
        archive = web.root / "选择.json"
        with web.serve():
            self.assertFalse(web.request(route, msg=SCOPE)["available"])
            for key, role in (("voice", "audio"), ("movement", "video_ref")):
                web.action("job_add", dict(**SCOPE, shot="S03", key=key, assetType=role, label=key, sourceSeconds=9))
                web.action("feedback", dict(**SCOPE, shot="S03", job=key, note="已查原件", verdict="pass"))
            refs = [dict(key="voice", kind="audio", owner="邮差", role="voice", extract="音色", ignore="回声"),
                    dict(key="movement", kind="video", role="motion", extract="动作", ignore="背景", offset=1)]
            for speed in ("normal", "slow", "quick"):
                edit = dict(speaker="邮差", dialogue="好。", media=refs, pace=speed)
                plan = web.request("/api/plan", msg=dict(**SCOPE, shot="S03", patch=edit))
                self.assertFalse(plan["blockers"])
                web.action("plan_save", dict(**SCOPE, sheet=plan["sheet"], base=plan["base"], signature=plan["signature"]))
            query = dict(**SCOPE, versions=[2, 3], reference=1)
            read = web.request(route, msg=query)
            self.assertEqual(read["shortlist"], [2, 3])
            self.assertEqual(web.call("selection", **query), read)
            self.assertFalse(web.call("selection", **query, locks=["timing"])["shortlist"])
            for attributes in ({"X-Studio": ""}, {"Origin": "https://invalid.example"}):
                web.request(route, msg=query, headers=attributes, status=403)
            payload = dict(**query, signature=read["signature"], winner=2, edits=[NOTE], reason="表演留出停顿")
            web.cli("call", "selection_decide", "-", ok=False, payload=payload)
            web.request(route, msg=payload, status=400)
            entry = web.action("selection_decide", payload)
            after = web.request("/api/state")
            self.assertNotIn("selections", after["projects"][0])
            self.assertEqual(after["audit"][0]["target"], entry["id"])
            web.action("selection_decide", payload, status=400)
            self.assertEqual(web.request("/api/state"), after)
            saved = web.request(route, msg=query)
            self.assertEqual(saved["history"][0]["winner"], 2)
            context = web.call("context", **SCOPE, shot="S03")
            self.assertEqual(context["selection"]["state"], "earlier")
            self.assertFalse(context["selection"]["edits"])
            self.assertEqual(web.call("plan", **SCOPE)["version"], 3)
            self.assertFalse(web.call("plan", **SCOPE)["confirmed"])
        with web.serve():
            self.assertEqual(web.request(route, msg=query), saved)
        web.cli("export", str(archive))
        empty = web.root / "导入"
        web.cli("restore", str(archive), str(empty))
        self.assertEqual(web.call("selection", directory=empty, **query), saved)
        state = backup.decode(archive.read_bytes())
        state["projects"][0]["selections"]["E01"][0]["edits"][0]["shot"] = "S06"
        with self.assertRaises(ValueError):
            validate_restore(backup.encode(state))
