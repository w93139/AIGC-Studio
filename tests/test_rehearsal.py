"""Only fictional sheet rows. Never open the local library or production services."""
from copy import deepcopy
from unittest import TestCase

from studio.rehearsal import notes


def take(name="邮差", start=2, end=4):
    return dict(kind="audio", role="speech", key="录音", owner=name, start=start, end=end)


def line(name="邮差", start=0, end=1, kind="on"):
    return dict(kind=kind, speaker=name, dialogue="对白原文不应进入提示", start=start, end=end)


def source(offset, start=None, end=None):
    return dict(kind="video", role="source", key="渡轮", offset=offset, start=start, end=end)


def shot(sid):
    return dict(id=sid, scene="港口", action=sid + " 的动作", camera="固定", scale="全景",
                join="cut", seconds=5, refs=[], media=[])


class RehearsalTests(TestCase):
    def setUp(self):
        self.a, self.b, self.c = rows = [shot(s) for s in ("S11", "S08", "S19")]
        self.plan = {"sheet": {"goal": "story", "rows": rows}}

    def check(self, *codes):
        before = deepcopy(self.plan)
        result = notes(self.plan, "S08")
        self.assertEqual([x["code"] for x in result], list(codes))
        self.assertEqual(before, self.plan)
        for item in result:
            self.assertEqual(set(item), {"code", "shot", "field", "message"})
            self.assertEqual(item["shot"], "S08")
            self.assertEqual(item["field"], "frame" if item["code"] in {"same_beat","return_scene"} else "refs")
            self.assertNotIn("对白原文", item["message"])
        return [x["message"] for x in result]

    def test_check_only_the_named_speaker_and_nearest_explicit_cue(self):
        self.b.update(lines=[line(), line("水手", 2, 4), line("邮差", 4, 5)], media=[take()])
        msg, = self.check("speech_window")
        for part in ("邮差", "录音", "第 3 句", "4–5 秒", "2–4 秒"):
            self.assertIn(part, msg)
        self.b["lines"][2]["start"] = 3.99
        self.check()
        self.assertEqual(notes(self.plan, "S11"), [])

    def test_source_tags_and_unnamed_narrator(self):
        self.b.update(lines=[line("邮差（画外）", kind="off")], media=[take("画外·邮差")])
        self.check("speech_window")
        self.b["media"] = [take("画内·邮差")]
        self.check()
        self.b.update(lines=[line("", kind="narration")], media=[take("旁白")])
        self.check("speech_window")
        self.b["lines"] = [line("邮差", kind="narration")]
        self.check("speech_window")

    def test_untimed_or_ambiguous_dialogue_does_not_guess(self):
        self.b.update(lines=[line()])
        for item in (take(""), take("水手"), take(start=None), take(end=None), take(start=4),
                     take(end=6), dict(take(), role="voice"), dict(take(), role="sound")):
            self.b["media"] = [item]
            self.check()
        self.b["media"] = [take()]
        for cue in (line(end=None), line(end=0), line(end=6), line(""), dict(line(), dialogue=""),
                    line("邮差（画外）", kind="on")):
            self.b["lines"] = [line(), cue]
            self.check()

    def test_use_original_in_points_and_on_screen_durations(self):
        self.a["media"] = [source(8, 1, 5)]
        self.b["media"] = [source(3, 0, 4)]
        msg, = self.check("source_jump")
        for part in ("S11", "8–12 秒", "3–7 秒", "原速"):
            self.assertIn(part, msg)
        self.b["media"] = [source(11)]
        self.assertIn("重复取用 11–12 秒", self.check("source_overlap")[0])
        self.b["media"] = [source(13.5)]
        self.assertIn("跳过 12–13.5 秒", self.check("source_gap")[0])
        self.b["media"] = [source(12)]
        self.check()
        self.a["media"], self.b["media"] = [source(0.1, 0.1, 0.3)], [source(0.3)]
        self.check()

    def test_no_source_guess_across_missing_or_incompatible_cues(self):
        self.a["media"] = [source(0)]
        for item in (source(None), source(1, 2), source(1, 2, 2), source(1, 3, 6),
                     dict(source(0), role="acting"), dict(source(0), key="另一条")):
            self.b["media"] = [item]
            self.check()
        self.b.update(media=[source(0)], seconds=None)
        self.check()
        self.c["media"] = [source(0)]
        self.assertEqual(notes(self.plan, "S19"), [])

    def test_anchor_requires_unambiguous_same_name_role_and_version_on_both_sides(self):
        ref = dict(owner="邮差", key="红风衣", role="look")
        self.a["refs"] = self.c["refs"] = [ref]
        self.b.update(action="邮差伸手", dialogue="对白原文")
        msg, = self.check("anchor_gap")
        for part in ("邮差", "造型", "红风衣", "S11", "S19"):
            self.assertIn(part, msg)
        for other in ([], [dict(ref, owner="水手")], [dict(ref, role="subject")],
                      [dict(ref, key="另一套")], [ref, dict(ref, key="另一套")]):
            self.c["refs"] = other
            self.check()
        self.c["refs"] = [ref]
        for current in ([dict(ref, owner="")], [dict(ref, key="另一套")]):
            self.b["refs"] = current
            self.check()
        self.b.update(refs=[], action="只闻画外喊“邮差”", sound="邮差", intent="邮差")
        self.check()
        self.b.update(action="邮差伸手")
        self.c.update(join="separate")
        self.check()
        self.c.update(join="cut", scene="码头")
        self.check()

    def test_only_repeated_filled_beats_in_the_same_scene(self):
        self.b.update(self.a, id="S08")
        self.check("same_beat")
        for key, value in (("scene", "船头"), ("join", "separate"), ("camera", ""),
                           ("intent", "延时揭晓"), ("exit", "人物离场"), ("lines", [line()]),
                           ("sound", "雷声"), ("media", [source(0)])):
            self.b.clear()
            self.b.update(self.a, id="S08")
            self.b[key] = value
            self.check()
        self.a.update(action="")
        self.b.clear()
        self.b.update(self.a, id="S08")
        self.check()

    def test_missing_shot_and_still_image_hide_all_temporal_fields(self):
        self.a.update(media=[source(0), take()], lines=[line()])
        self.b.update(self.a, id="S08")
        self.check("speech_window", "mixed_speech", "source_overlap", "same_beat")
        self.assertEqual(notes(self.plan, "不可用"), [])
        self.plan["sheet"]["goal"] = "image"
        self.check()

    def test_only_a_dialogue_take_overlapping_source_footage_needs_mix_review(self):
        self.b.update(media=[source(3, 1, 2), take()])
        self.check()
        self.b["media"][0]["end"] = 2.01
        self.check("mixed_speech")
        self.b["media"][1]["role"] = "voice"
        self.check()
        self.b.update(media=[dict(source(1), role="acting"), take()])
        self.check()

    def test_parallel_cut_returns_to_the_latest_matching_location_without_forcing_a_match(self):
        self.a["exit"]="手放下"
        self.b.update(scene="船上", exit="不相关")
        self.c.update(entry="手抬起")
        result=notes(self.plan, "S19")
        self.assertEqual([x["code"] for x in result], ["return_scene"])
        self.assertIn("S11", result[0]["message"])
        self.assertNotIn("不相关", result[0]["message"])
        self.c.update(entry="手放下")
        self.assertFalse(notes(self.plan, "S19"))
        self.c.update(scene="",entry="")
        self.assertFalse(notes(self.plan, "S19"))
