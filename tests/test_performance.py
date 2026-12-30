"""Synthetic, shot-relative dialogue cases. No media or model is contacted."""
from copy import deepcopy
from itertools import permutations
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import call
from studio import backup, directing, performance, sequence, techniques
from studio.db import Workspace, validate_restore


def line(speaker="邮差", dialogue="你等我回来好吗", start=None, end=None, kind="on", listener=""):
    return dict(speaker=speaker, dialogue=dialogue, start=start, end=end, kind=kind, listener=listener)


def codes(report, level=None):
    return [i["code"] for i in report["issues"] if level is None or i["level"] == level]


class PerformanceTests(TestCase):
    def assess(self, lines, **timing):
        row = dict(id="S03", lines=lines, **timing)
        original = deepcopy(row)
        result = performance.assess(row)
        self.assertEqual(row, original)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        self.assertEqual(len(result["lines"]), len(lines))
        for cue, estimate in zip(performance.normalize(lines), result["lines"]):
            self.assertEqual({k: estimate[k] for k in cue}, cue)
        for issue in result["issues"]:
            self.assertEqual((issue["field"], issue["shot"]), ("frame", "S03"))
            self.assertIn(issue["level"], {"block", "warning"})
            self.assertTrue(issue["message"])
            if issue["code"] == "line_timing":
                self.assertNotIn("line", issue)
                self.assertNotIn("input", issue)
            else:
                self.assertIn(issue["line"], range(1, len(lines)+1))
                self.assertIn(issue["input"], {"speaker", "dialogue", "kind", "listener", "start", "end"})
        return result

    def test_each_issue_targets_the_original_line_and_control(self):
        first = line(kind="narration", start=0, end=2)
        for code, control, second in [
                ("line_speaker", "speaker", line(speaker="")),
                ("line_dialogue", "dialogue", line(dialogue="")),
                ("line_unclear", "dialogue", line(dialogue="……")),
                ("line_source", "kind", line(speaker="船长（画外音）")),
                ("line_listener", "listener", line(listener="邮差")),
                ("line_untimed", "start", line()),
                ("line_window", "start", line(end=4)),
                ("line_window", "end", line(start=2)),
                ("line_window", "end", line(start=3, end=2)),
                ("line_outside", "start", line(start=5, end=7)),
                ("line_outside", "end", line(start=3, end=5)),
                ("line_short", "end", line(start=2, end=2.25)),
                ("line_overlap", "start", line(start=0, end=3))]:
            with self.subTest(code=code, control=control, second=second):
                issues = self.assess([first, second], seconds=4)["issues"]
                self.assertEqual([(i["line"], i["input"]) for i in issues if i["code"] == code], [(2, control)])
        # Chronological sorting must not change the target when a later line starts earlier.
        reverse = self.assess([line(start=2, end=4), line(start=5, end=7), line(start=1, end=3)])
        self.assertEqual([(i["code"], i["line"], i["input"]) for i in reverse["issues"]],
                         [("line_overlap", 3, "start")])

    def test_normalize_preserves_exact_dialogue_and_never_infers_times(self):
        words = "  你说「等等」……？！\r\n  先别走。  "
        raw = [dict(speaker="邮差", dialogue=words, listener="船长\t点头", start="")]
        normalized = performance.normalize(raw)
        self.assertEqual(normalized, [line(dialogue=words, listener="船长\t点头")])
        self.assertEqual(performance.normalize(normalized), normalized)
        normalized[0]["dialogue"] = "改动"
        self.assertEqual(raw[0]["dialogue"], words)
        self.assertEqual(self.assess([]), dict(issues=[], lines=[], minimumSeconds=None, speechSeconds=None))

    def test_rejects_untrusted_shapes_and_nonfinite_values(self):
        inputs = [None, "对白", {}, [None], [line()] * 65, [{"path": "local"}],
                  [dict(authorization=True)], [line(kind=[])], [line(kind="guess")],
                  [line(dialogue="字" * 1201)], [line(listener="字" * 301)], [line(speaker="人" * 101)],
                  [line(speaker="甲\n乙")], [line(dialogue="\x01")], [line(dialogue="\ud800")],
                  [line(listener="\0")], [line(start=False)], [line(end=86401)],
                  [line(start=-.1)], [line(end=float("nan"))], [line(start=float("inf"))],
                  [line(start="0.5")], [line(end=[])], [line(end=10**400)]]
        for index, value in enumerate(inputs):
            with self.subTest(case=index), self.assertRaises(ValueError):
                performance.normalize(value)
        for key, bad in (("seconds", False), ("seconds", 0), ("actionSeconds", -1),
                         ("afterSeconds", "1"), ("reactionSeconds", float("nan"))):
            with self.subTest(key=key), self.assertRaises(ValueError):
                performance.assess({"id": "S01", "lines": [line()], key: bad})

    def test_conservative_proposal_recognizes_named_sources_and_nested_quotes(self):
        text = ('邮差：「 你说“明天”……是吗？ 」\r\n船长（画外音）：“对，明天！”；'
                '心声·邮差："会等到吗……" 旁白：「潮水退了。」')
        self.assertEqual(performance.propose(text),
                         [line(dialogue=" 你说“明天”……是吗？ "),
                          line("船长", "对，明天！", kind="off"),
                          line("邮差", "会等到吗……", kind="thought"),
                          line("旁白", "潮水退了。", kind="narration")])
        self.assertEqual(performance.propose('画外·甲：「等等！」乙(心声):"这是哪儿？"'),
                         [line("甲", "等等！", kind="off"), line("乙", "这是哪儿？", kind="thought")])
        self.assertEqual(performance.propose('A: "Go."\nB: "No!"'), [line("A", "Go."), line("B", "No!")])

    def test_proposal_never_discards_interleaved_action_sound_or_unknown_labels(self):
        pair = "甲：「等一下。」乙：「好。」"
        for text in (None, {}, "", "甲：「等一下。」", "甲：等一下。乙：好。", "海风。" + pair, pair + "风声",
                     pair + "丙：", pair + "；", pair + "丙：“未说完", pair + "丙：「  」",
                     "甲：「等一下。」 + 汽笛声 + 乙：「好。」", "甲：「等一下。」 门开了。乙：「好。」",
                     "甲：「走”乙：「好。」", "甲：「他说“走。」乙：「好。」", "甲说：「走。」乙：「好。」",
                     "字幕：「走。」乙：「好。」", "甲（耳语）：「走。」乙：「好。」", "OS：「走。」乙：「好。」",
                     "os·甲：「走。」乙：「好。」", "音效·风声：「走。」乙：「好。」",
                     "背景音乐：『渔舟』乙：『好。』", "BGM：「海风」乙：「好。」", "歌词：「走。」乙：「好。」",
                     "甲：（停顿）「走。」乙：「好。」", "甲：「走。」乙：「\0」", pair * 33, "甲" * 40001):
            with self.subTest(value=str(text)[:45]):
                self.assertEqual(performance.propose(text), [])

    def test_line_estimates_match_single_shot_timing_without_rounded_accumulation(self):
        texts = ["你等我回来好吗", "等一下！", "甲，乙……丙？！", "A1、B2。\n好了？", "……"]
        lines = [line(dialogue=t) for t in texts]
        report = self.assess(lines)
        for text, cue in zip(texts, report["lines"]):
            timing = sequence.plan([dict(id="S03", speaker="邮差", dialogue=text)])["timing"][0]
            self.assertEqual((cue["speechSeconds"], cue["minimumSeconds"]),
                             (timing["speechSeconds"], timing["minimumSeconds"]))
        self.assertIn("line_unclear", codes(report))
        seven = self.assess([line(dialogue="好") for _ in range(7)], seconds=2)
        self.assertEqual((seven["speechSeconds"], seven["minimumSeconds"]), (2, 2))
        self.assertNotIn("line_timing", codes(seven))
        self.assertTrue(all(cue["start"] is None and cue["end"] is None for cue in seven["lines"]))

    def test_explicit_windows_preserve_gaps_parallel_action_and_reaction_time(self):
        turns = [line(start=0, end=2, listener="船长点头"),
                 line("船长", start=3, end=5, listener="邮差转身")]
        beats = dict(actionSeconds=4, afterSeconds=.4, reactionSeconds=.6)
        exact = self.assess(turns, seconds=6, **beats)
        self.assertEqual((exact["speechSeconds"], exact["minimumSeconds"], exact["issues"]), (4, 6, []))
        short = self.assess(turns, seconds=5.9, **beats)
        self.assertEqual(codes(short, "warning"), ["line_timing"])
        self.assertEqual(codes(short, "block"), [])
        action = self.assess(turns, seconds=8, actionSeconds=7.5, afterSeconds=.3, reactionSeconds=.2)
        self.assertEqual((action["minimumSeconds"], action["issues"]), (8, []))

    def test_touching_and_overlapping_windows_are_not_accumulated_as_serial_dialogue(self):
        touching = self.assess([line(start=0, end=2), line(start=2, end=4)], seconds=4)
        self.assertEqual(touching["issues"], [])
        overlap = self.assess([line(start=0, end=2), line(start=1, end=3)], seconds=3)
        self.assertEqual((overlap["speechSeconds"], overlap["minimumSeconds"]), (4, 3))
        self.assertEqual(codes(overlap, "warning"), ["line_overlap"])
        self.assertEqual(codes(overlap, "block"), [])
        nested = [line(dialogue="好", start=0, end=6), line(dialogue="嗯", start=1, end=2),
                  line(dialogue="走", start=4, end=5)]
        for ordering in permutations(nested):
            report = self.assess(list(ordering), seconds=6)
            self.assertEqual(codes(report), ["line_overlap", "line_overlap"])
            self.assertEqual(report["minimumSeconds"], 6)

    def test_short_windows_never_imply_unmarked_interruptions(self):
        # Two 2-second reads should still need 4 seconds when planned back to back.
        adjacent = [line(start=0, end=1), line(start=1, end=2)]
        for cues in (adjacent, adjacent[::-1], [line(), adjacent[1]], [adjacent[0], line()]):
            report = self.assess(cues, seconds=3)
            self.assertEqual((report["minimumSeconds"], report["speechSeconds"]), (4, 4))
            self.assertIn("line_timing", codes(report, "warning"))
            self.assertNotIn("line_overlap", codes(report))
            self.assertEqual(codes(report, "block"), [])
        delayed = self.assess([line(start=3, end=4), line(start=4, end=5)], seconds=7)
        self.assertEqual(delayed["minimumSeconds"], 7)
        self.assertEqual(codes(delayed), ["line_short", "line_short"])

    def test_missing_and_impossible_windows_are_distinct_from_an_estimate(self):
        untimed = self.assess([line()], seconds=3)
        self.assertEqual(codes(untimed, "warning"), ["line_untimed"])
        self.assertEqual(codes(untimed, "block"), [])
        for start, end in ((0, None), (None, 3), (3, 1), (1, 1), (None, 0)):
            with self.subTest(start=start, end=end):
                self.assertIn("line_window", codes(self.assess([line(start=start, end=end)]), "block"))
        self.assertIn("line_outside", codes(self.assess([line(start=2, end=4)], seconds=3), "block"))
        self.assertNotIn("line_outside", codes(self.assess([line(start=2, end=4)], seconds=None)))
        self.assertEqual(codes(self.assess([{}]), "block"), ["line_speaker", "line_dialogue"])

    def test_only_visible_speakers_get_lip_sync_advice(self):
        for kind in ("on", "off", "thought", "narration"):
            with self.subTest(kind=kind):
                cue = line(kind=kind, start=0, end=.5)
                report = self.assess([cue], seconds=3)
                self.assertEqual(codes(report), ["line_short"])
                self.assertEqual("口型" in report["issues"][0]["message"], kind == "on")
                self.assertEqual(report["minimumSeconds"], 2)
                self.assertEqual(report["lines"][0]["end"], .5)
        narrator = self.assess([line(speaker="", kind="narration", start=0, end=2)])
        self.assertEqual(narrator["issues"], [])
        source = self.assess([line(speaker="画外·船长", kind="on", start=0, end=2)])
        self.assertEqual(codes(source, "warning"), ["line_source"])

    def test_listener_is_a_review_cue_only_for_dialogue(self):
        facing = [line(start=0, end=2), line("船长", start=2, end=4)]
        self.assertEqual(codes(self.assess(facing), "warning"), ["line_listener", "line_listener"])
        self.assertEqual(codes(self.assess([line(listener="邮差", start=0, end=2)])), ["line_listener"])
        inner = self.assess([line(kind="thought", start=0, end=2, listener="邮差"),
                             line("旁白", kind="narration", start=2, end=4)])
        self.assertEqual(inner["issues"], [])


class PerformanceIntegrationTests(TestCase):
    """Use only the offline public tool contract and local director transactions."""

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        local = patch.object(techniques, "LOCAL", self.root / "absent.json")
        local.start()
        self.addCleanup(local.stop)
        self.app = Workspace(self.root / "workspace", live=False)
        self.route = dict(project="demo", episode="E01")

    def plan(self, **options):
        return call(self.app, "plan", {**self.route, **options})

    def save(self, draft):
        call(self.app, "plan_save", dict(**self.route, signature=draft["signature"],
                                         base=draft["base"], sheet=draft["sheet"]))
        return self.plan()

    def approve(self, plan):
        self.app.change("plan_confirm", dict(**self.route, signature=plan["signature"], base=plan["base"]))

    def test_import_propose_preserve_approve_restart_and_restore(self):
        source = "邮差：「你回来了？」船长（画外音）：「嗯。」心声·邮差：「等到了。」旁白：「潮水退了。」"
        text = "S11 | 中景 | 邮差在码头停住 | " + source + " | 固定 | 8秒"
        args = dict(**self.route, text=text)
        parsed = call(self.app, "breakdown", args)
        call(self.app, "shots_import", dict(**args, signature=parsed["signature"]))
        original = self.plan()
        turns = deepcopy(original["lineProposals"]["S11"])
        self.assertEqual([cue["kind"] for cue in turns], ["on", "off", "thought", "narration"])
        self.assertEqual(original["sheet"]["rows"][-1]["sound"], source)
        self.assertFalse(original["sheet"]["rows"][-1].get("lines"))
        for cue, (start, end) in zip(turns, [(0, 2), (2, 3), (3, 5), (5, 7)]):
            cue.update(start=start, end=end)
        turns[0]["listener"], turns[1]["listener"] = "船长轻轻点头", "邮差抬起眼睛"
        draft = self.plan(shot="S11", patch=dict(lines=turns, sound=""))
        self.assertEqual((draft["lineProposals"], draft["blockers"]), ({}, 0))
        self.assertNotIn("voice_review", codes(draft))
        self.assertEqual(self.plan(), original)
        saved = self.save(draft)
        self.assertEqual(saved["state"], "draft")
        with self.assertRaises(ValueError):
            self.approve(original)
        self.approve(saved)
        self.app = Workspace(self.root / "workspace", live=False)
        query = dict(**self.route, shot="S11")
        context = call(self.app, "context", query)
        self.assertEqual(context["shot"]["origin"]["text"], text)
        direction = context["direction"]
        self.assertTrue(direction["confirmed"])
        self.assertFalse(direction["platformAuthorized"])
        self.assertEqual(direction["row"]["lines"], turns)
        self.assertEqual(direction["time"], self.plan()["timing"][-1])
        self.assertEqual(direction["time"]["minimumSeconds"], 7)
        prompt = direction["clip"]["prompt"]
        for cue, estimate in zip(turns, direction["time"]["lines"]):
            self.assertIn(performance.KINDS[cue["kind"]], prompt)
            self.assertIn(f"镜内 {cue['start']}–{cue['end']} 秒", prompt)
            self.assertEqual(prompt.count(cue["dialogue"]), 1)
            self.assertEqual(estimate["speaker"], cue["speaker"])
            self.assertGreater(estimate["speechSeconds"], 0)
            if cue["listener"]:
                self.assertEqual(prompt.count(cue["listener"]), 1)
        blob = self.app.change("export", {})
        validate_restore(blob)
        backup.restore(blob, self.root / "empty")
        recovered = Workspace(self.root / "empty", live=False)
        self.assertEqual(call(recovered, "context", query), context)

    def test_block_invalid_cues_allow_deliberate_overlap_and_review_each_change(self):
        turns = [line(start=0, end=2, listener="船长回头"),
                 line("船长", "好，我等你。", 1.8, 3.8, listener="邮差停步")]
        malformed = [turns[0], {**turns[1], "end": 5.1}]
        blocked = self.save(self.plan(shot="S03", patch=dict(lines=malformed)))
        self.assertIn("line_outside", codes(blocked, "block"))
        with self.assertRaises(ValueError):
            self.approve(blocked)
        mixed = self.plan(shot="S03", patch=dict(lines=turns, speaker="船长", dialogue="好，我等你。"))
        self.assertIn("mixed_lines", codes(mixed, "block"))
        for field in ("speaker", "listener", "dialogue"):
            wrong = self.plan(shot="S03", patch=dict(lines=[{**turns[0], field: "沿用 @图片3"}]))
            self.assertIn("manual_index", codes(wrong, "block"))
        accepted = self.save(self.plan(shot="S03", patch=dict(lines=turns)))
        self.assertIn("line_overlap", codes(accepted, "warning"))
        self.assertEqual(accepted["blockers"], 0)
        self.approve(accepted)
        timing = call(self.app, "context", dict(**self.route, shot="S03"))["direction"]["time"]
        self.assertEqual(len(timing["lines"]), 2)
        edited = self.save(self.plan(shot="S03", patch=dict(lines=[])))
        self.assertFalse(edited["confirmed"])
        self.assertNotIn("lines", edited["timing"][2])
        self.assertIn("分句对白", edited["revisions"][0]["change"]["shots"][0]["fields"])
        self.assertEqual(self.plan(version=2)["sheet"]["rows"][2]["lines"], turns)

    def test_director_preview_and_context_keep_line_targets(self):
        cues = [line(start=1, end=3), line(start=0, end=6)]
        args = dict(shot="S03", patch=dict(lines=cues))
        draft = directing.preview(self.app.view(), {**self.route, **args})
        self.assertEqual(draft, self.plan(**args))
        saved = self.save(draft)
        ctx = call(self.app, "context", dict(**self.route, shot="S03"))["direction"]
        for data in (draft, saved, ctx):
            targets = {i["code"]: (i.get("line"), i.get("input")) for i in data["issues"]
                       if i["code"].startswith("line_")}
            self.assertEqual(targets, {"line_outside": (2, "end"), "line_overlap": (2, "start"),
                                       "line_timing": (None, None)})

    def test_focus_metadata_does_not_invalidate_a_preexisting_approval(self):
        assess = performance.assess

        def old_assess(row):
            data = assess(row)
            for issue in data["issues"]:
                issue.pop("line", None)
                issue.pop("input", None)
            return data

        check = dict(id="example-001", result="pass", note="已核对停顿")
        with patch.object(performance, "assess", old_assess):
            draft = self.plan(shot="S03", patch=dict(lines=[line()], checks=[check]))
            saved = self.save(draft)
            self.approve(saved)
        current = self.plan()
        self.assertTrue(current["confirmed"])
        self.assertEqual(saved["signature"], current["signature"])
        self.assertEqual(saved["checkStamps"], current["checkStamps"])
        self.assertIn((1, "start"), [(i.get("line"), i.get("input")) for i in current["issues"]])
        edited = self.plan(shot="S03", patch=dict(lines=[line(dialogue="我会回来。")]))
        self.assertFalse(edited["confirmed"])
        self.assertIn("check_stale", codes(edited, "block"))

    def test_duplicate_speech_from_a_patch_must_be_resolved_without_dropping_sound(self):
        source = '邮差：『我在等你。』船长（画外音）：『回家吧。』'
        args = dict(**self.route, text=f'S11 | 中景 | 望向远处 | {source} | 固定 | 5秒')
        parsed = call(self.app, "breakdown", args)
        call(self.app, "shots_import", dict(**args, signature=parsed["signature"]))
        original = self.plan()
        self.assertIn("voice_review", codes(original))
        cues = original["lineProposals"]["S11"]
        cues[0].update(start=0, end=2, listener="船长摆手")
        cues[1].update(start=2, end=4, listener="邮差点头")
        draft = self.plan(shot="S11", patch=dict(lines=cues))
        self.assertEqual(codes(draft, "block"), ["duplicate_lines"])
        self.assertNotIn("voice_review", codes(draft))
        self.assertEqual(draft["sheet"]["rows"][-1]["sound"], source)
        for cue in cues:
            self.assertEqual(draft["clips"][-1]["prompt"].count(cue["dialogue"]), 1)
        blocked = self.save(draft)
        with self.assertRaises(ValueError):
            self.approve(blocked)
        for sound in ("海风声，" + source, source.replace("回家吧。", "回家啦。"), source.replace("画外音", "心声")):
            with self.subTest(sound=sound):
                mixed = self.plan(shot="S11", patch=dict(sound=sound))
                self.assertNotIn("duplicate_lines", codes(mixed))
                self.assertIn("voice_review", codes(mixed))
                self.assertIn(sound, mixed["clips"][-1]["prompt"])
        corrected = self.save(self.plan(shot="S11", patch=dict(sound="远方的汽笛")))
        self.assertEqual(corrected["blockers"], 0)
        self.approve(corrected)
        ctx = call(self.app, "context", dict(**self.route, shot="S11"))
        self.assertEqual(ctx["shot"]["origin"]["text"], args["text"])
        self.assertIn("远方的汽笛", ctx["direction"]["clip"]["prompt"])

    def test_image_hides_audio_without_losing_saved_cues(self):
        turn = line(dialogue="请把那封信交给我。", kind="off", start=0, end=6, listener="船长摇头")
        sheet = self.plan(shot="S03", patch=dict(lines=[turn]))["sheet"]
        sheet["goal"] = "image"
        image = self.save(self.plan(sheet=sheet))
        self.assertEqual((image["lineProposals"], image["timing"], image["blockers"]), ({}, [], 0))
        self.assertEqual(image["sheet"]["rows"][2]["lines"], [turn])
        self.assertNotIn("line_outside", codes(image))
        ctx = call(self.app, "context", dict(**self.route, shot="S03"))["direction"]
        self.assertIsNone(ctx["time"])
        for item in (turn["dialogue"], turn["listener"], "画外音", "镜内"):
            self.assertNotIn(item, ctx["clip"]["prompt"])
        video = self.plan(sheet={**image["sheet"], "goal": "video"})
        self.assertIn("line_outside", codes(video, "block"))
        self.assertIn(turn["dialogue"], video["clips"][1]["prompt"])
