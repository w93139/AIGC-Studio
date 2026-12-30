"""Only fictional revisions and an isolated loopback process. No media or platforms."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from studio import comparison, directing, model, techniques
from tests import test_integration


ROUTE = dict(project="demo", episode="E01")


def cue(**edits):
    return dict(dict(speaker="邮差", kind="on", dialogue="  你说「等等」……？\n好。  ",
                     listener="船长轻轻转头", start=0, end=2.25), **edits)


def by_key(report, shot="S03"):
    row = next(r for r in report["rows"] if r["shot"] == shot)
    return {f["key"]: f for f in row["fields"]}


class ComparisonTests(TestCase):
    def setUp(self):
        self.project = model.initial()["projects"][0]
        model.summarize(self.project)
        self.view = dict(projects=[self.project])
        local = patch.object(techniques, "index", return_value={
            "example-001": dict(id="example-001", title="测试专项", check="不会随对比结果输出")})
        local.start()
        self.addCleanup(local.stop)

    def build(self, **edits):
        return directing.build(self.project, {**ROUTE, **edits})

    def save(self, **edits):
        draft = self.build(**edits)
        args = dict(**ROUTE, sheet=draft["sheet"], base=draft["base"], signature=draft["signature"])
        directing.write(self.project, self.project, "plan_save", args, "导演", f't{draft["latest"]+1}')
        return self.build()

    def report(self, version=1, shot=None):
        current = self.build()
        target = self.build(version=version)
        old = deepcopy((current, target, self.view))
        query = dict(**ROUTE, version=version)
        if shot is not None:
            query["shot"] = shot
        with patch.object(techniques, "index", side_effect=AssertionError("对比不应查询专项")):
            actual = comparison.preview(self.view, query)
            self.assertEqual(actual, comparison.compare(current, target, shot))
        self.assertEqual((current, target, self.view), old)
        self.assertEqual(actual, json.loads(json.dumps(actual, ensure_ascii=False, allow_nan=False)))
        self.assertEqual(actual["base"], current["base"])
        self.assertEqual((actual["fromVersion"], actual["toVersion"], actual["shot"]),
                         (version, current["version"], shot))
        for field in [*actual["settings"], *actual["effects"], *(f for r in actual["rows"] for f in r["fields"])]:
            self.assertIsInstance(field["before"], str)
            self.assertIsInstance(field["after"], str)
            self.assertNotEqual(field["before"], field["after"])
        return actual

    def test_one_duration_change_moves_neighbor_without_changing_its_authored_values(self):
        self.save()
        self.save(shot="S03", patch={"seconds": 6})
        report = self.report()
        self.assertTrue(report["singleVariable"])
        self.assertIn("不证明因果", report["notice"])
        self.assertEqual(report["settings"], [])
        self.assertEqual(report["rows"], [dict(shot="S03", fields=[
            dict(key="seconds", label="时长", before="5 秒", after="6 秒")])])
        self.assertEqual([e["shot"] for e in report["effects"]], ["S03", "S04"])
        self.assertIn("C02 · S03、S04", report["effects"][0]["before"])
        self.assertIn("接 C01 的 S02 尾帧", report["effects"][0]["after"])
        self.assertIn("段内 5–8 秒", report["effects"][1]["before"])
        self.assertIn("段内 6–9 秒", report["effects"][1]["after"])
        neighbor = self.report(shot="S04")
        self.assertEqual(neighbor["rows"], [])
        self.assertEqual(neighbor["effects"], [report["effects"][1]])
        self.assertTrue(neighbor["singleVariable"])

    def test_focus_still_checks_whole_episode_and_settings_without_leaking_other_text(self):
        sheet = self.save()["sheet"]
        sheet["rows"][0]["action"] = "仅第一镜可见的局部原文"
        sheet["rows"][2]["intent"] = "延后转身"
        self.save(sheet=sheet)
        report = self.report(shot="S03")
        self.assertEqual(set(by_key(report)), {"intent"})
        self.assertFalse(report["singleVariable"])
        self.assertNotIn("仅第一镜可见", json.dumps(report, ensure_ascii=False))
        sheet.update(ratio="2.39:1", targetSeconds=22, brief="灯亮以后才动。")
        self.save(sheet=sheet)
        scoped = self.report(version=2, shot="S03")
        self.assertEqual(scoped["rows"], [])
        self.assertEqual({x["key"]: x["after"] for x in scoped["settings"]},
                         {"ratio":"2.39:1", "targetSeconds":"22 秒", "brief":"灯亮以后才动。"})
        self.assertFalse(scoped["singleVariable"])

    def test_reference_role_order_extraction_exclusions_and_segment_local_numbers(self):
        first = self.save()
        refs = first["sheet"]["rows"][2]["refs"]
        self.save(shot="S03", patch=dict(refs=refs[::-1]))
        report = self.report()
        self.assertFalse(report["singleVariable"])
        text = by_key(report)["refs"]
        self.assertLess(text["before"].index("port"), text["before"].index("look"))
        self.assertLess(text["after"].index("look"), text["after"].index("port"))
        for item in refs:
            for value in (directing.ROLES[item["role"]], item["extract"], item["ignore"]):
                self.assertIn(value, text["after"])
        neighbor = self.report(shot="S04")["effects"][0]
        self.assertIn("@图片1 port → @图片2 look → @图片3 post", neighbor["before"])
        self.assertIn("@图片1 look → @图片2 port → @图片3 post", neighbor["after"])
        self.assertIn("本镜引用　@图片3 post → @图片1 look", neighbor["after"])
        refs = refs[::-1]
        refs[0]["extract"] = "只看侧光"
        self.save(shot="S03", patch=dict(refs=refs))
        self.assertTrue(self.report(version=2)["singleVariable"])
        refs[0].update(role="light", ignore="忽略背景与衣服")
        self.save(shot="S03", patch=dict(refs=refs))
        self.assertFalse(self.report(version=3)["singleVariable"])

    def test_single_line_leaf_vs_multiple_changes_and_deleted_dialogue(self):
        lines = [cue(), cue(kind="off", speaker="船长", dialogue="回来。", listener="邮差停步", start=2.25, end=4)]
        self.save()
        self.save(shot="S03", patch=dict(lines=lines))
        report = self.report()
        self.assertFalse(report["singleVariable"])
        rendered = by_key(report)["lines"]["after"]
        for value in ("第 1 句", "第 2 句", "画内对白", "画外音", "镜内 0–2.25 秒", "镜内 2.25–4 秒",
                      *(row[key] for row in lines for key in ("speaker", "dialogue", "listener"))):
            self.assertIn(value, rendered)
        self.assertIn("第 2 句 2.25–4 秒", report["effects"][0]["after"])
        lines[0]["dialogue"] = "好！"
        self.save(shot="S03", patch=dict(lines=lines))
        only_words = self.report(version=2)
        self.assertTrue(only_words["singleVariable"])
        self.assertEqual(only_words["effects"], [])
        lines[1].update(start=None, end=4.5)
        self.save(shot="S03", patch=dict(lines=lines))
        windows = self.report(version=3)
        self.assertFalse(windows["singleVariable"])
        self.assertIn("未定–4.5 秒", by_key(windows)["lines"]["after"])
        self.assertIn("未定–4.5 秒", windows["effects"][0]["after"])
        self.save(shot="S03", patch=dict(lines=[]))
        deleted = self.report(version=4)
        self.assertFalse(deleted["singleVariable"])
        self.assertEqual(by_key(deleted)["lines"]["after"], "未填写")

    def test_revision_evidence_without_lookup_of_code_or_specialty_text(self):
        first = self.save()
        feedback = self.project["feedback"][0]
        values = dict(target=feedback["job"], feedbackId=feedback["id"], decision="adopt", priority="must",
                      keep="构图与曝光\n保留信封", fix="灯亮后再回头", evidence="初剪 00:02", reason="留足反应",
                      checks=[dict(id="example-001", result="pass", note="核对灯光扫过顺序")])
        self.save(shot="S03", patch=values)
        report = self.report()
        fields = by_key(report)
        self.assertEqual(set(fields), set(values))
        for k in ("keep", "fix", "evidence", "target", "feedbackId", "reason"):
            self.assertEqual(fields[k]["after"], values[k])
        self.assertEqual(fields["priority"]["after"], "硬性要求")
        self.assertEqual(fields["decision"]["after"], "采纳返修")
        self.assertIn("example-001 · 符合", fields["checks"]["after"])
        self.assertIn("核对灯光扫过顺序", fields["checks"]["after"])
        serialized = json.dumps(report, ensure_ascii=False)
        for item in ("不会随对比结果输出", first["signature"], feedback["note"], first["clips"][0]["prompt"]):
            self.assertNotIn(item, serialized)
        self.assertFalse(report["singleVariable"])

    def test_new_shot_import_is_not_hidden_by_restore_preview_carry_forward(self):
        first = self.save()
        args = dict(**ROUTE, text="S09 | 近景 | 渡轮靠岸 | 脚步 | 固定 | 3秒")
        args["signature"] = directing.import_preview(self.view, args)["signature"]
        directing.import_text(self.project, args, "导演", "t2")
        self.assertEqual(len(self.build(version=1)["sheet"]["rows"]), 6)
        report = self.report(shot="S09")
        self.assertEqual(report, comparison.compare(self.build(), first, "S09"))
        self.assertFalse(report["singleVariable"])
        self.assertEqual(by_key(report, "S09")["position"]["before"], "该版无此镜")
        self.assertEqual(by_key(report, "S09")["action"]["after"], "渡轮靠岸")
        self.assertEqual(report["effects"][0]["before"], "该版无此镜")
        self.assertFalse(self.report(shot="S03")["singleVariable"])

    def test_mode_change_and_unknown_times_do_not_invent_image_timings(self):
        first = self.save(shot="S03", patch=dict(seconds=None, lines=[cue()]))
        sheet = first["sheet"]
        sheet["goal"] = "image"
        self.save(sheet=sheet)
        report = self.report(shot="S03")
        self.assertTrue(report["singleVariable"])
        self.assertEqual(report["settings"], [
            dict(key="goal", label="交付物", before="故事分镜", after="画面设计")])
        self.assertIn("段内 0–未定 秒", report["effects"][0]["before"])
        self.assertNotRegex(report["effects"][0]["after"], "秒|尾帧|对白")
        self.assertEqual(report["rows"], [])

    def test_rollback_to_identical_authored_content_has_no_experimental_claim(self):
        self.save()
        self.save(shot="S03", patch=dict(reactionSeconds=0))
        self.assertEqual(by_key(self.report())["reactionSeconds"]["after"], "0 秒")
        old = self.build(version=1)
        args = dict(**ROUTE, version=1, signature=old["signature"], base=old["base"])
        directing.write(self.project, self.project, "plan_restore", args, "导演", "t3")
        report = self.report()
        self.assertEqual((report["rows"], report["settings"], report["effects"]), ([], [], []))
        self.assertFalse(report["singleVariable"])

    def test_reject_wrong_scope_bad_ids_and_unsaved_or_injected_edits(self):
        unsaved = self.build()
        first = self.save()
        second = self.save(shot="S03", patch=dict(camera="固定"))
        draft = self.build(shot="S03", patch=dict(camera="向后拉"))
        for bad in (None, {}, unsaved, draft, first, dict(second, project="other"), dict(second, episode="E02"),
                    dict(second, version=True), dict(second, savedAt=None), dict(second, revisions=[])):
            with self.subTest(invalid=type(bad)), self.assertRaises(ValueError):
                comparison.compare(bad, first)
        with self.assertRaises(ValueError):
            comparison.compare(second, draft)
        for extra in ({"project":"absent"}, {"episode":"E02"}, {"version":1.0}, {"version":False},
                      {"version":0}, {"version":-1}, {"version":2}, {"version":9}, {"version":"1"},
                      {"shot":"S06"}, {"shot":[]}, {"shot":""}, {"shot":"S03\n"}, {"shot":"@unassigned"},
                      {"patch":dict(seconds=0)}, {"sheet":first["sheet"]}, {"rechecks":[]}, {"target":"other"}):
            with self.subTest(keys=list(extra)), self.assertRaises(ValueError):
                comparison.preview(self.view, {**ROUTE, "version":1, **extra})
        self.project["mode"] = "legacy"
        with self.assertRaises(ValueError):
            comparison.preview(self.view, dict(**ROUTE, version=1))

    def test_long_episode_still_counts_the_last_edit_when_focused_on_the_first(self):
        args = dict(**ROUTE, text="\n".join(f'S{n:03} | 中景 | 渡轮入港 | 海浪 | 固定 | 4秒'
                                            for n in range(6, 501)))
        args["signature"] = directing.import_preview(self.view, args)["signature"]
        directing.import_text(self.project, args, "导演", "t1")
        sheet = self.build()["sheet"]
        self.assertEqual(len(sheet["rows"]), 500)
        sheet["rows"][0]["action"] = "灯塔亮起"
        sheet["rows"][-1]["action"] = "最后一镜收缆"
        self.save(sheet=sheet)
        full = comparison.preview(self.view, dict(**ROUTE, version=1))
        focused = comparison.preview(self.view, dict(**ROUTE, version=1, shot="S01"))
        self.assertEqual([r["shot"] for r in full["rows"]], ["S01", "S500"])
        self.assertEqual(focused["rows"], full["rows"][:1])
        self.assertFalse(focused["singleVariable"])
        self.assertNotIn("最后一镜收缆", json.dumps(focused, ensure_ascii=False))

    def test_http_cli_restart_and_restored_results_are_equal_and_read_only(self):
        web = test_integration.IntegrationTests()
        web.setUp()
        self.addCleanup(web.doCleanups)
        query = dict(**ROUTE, version=1, shot="S03")
        path = "/api/comparison"
        archive = web.root / "revision-test.json"
        with web.serve():
            web.request(path, msg=query, status=400)
            for seconds in (5, 6):
                draft = web.request("/api/plan", msg=dict(**ROUTE, shot="S03", patch=dict(seconds=seconds)))
                web.action("plan_save", dict(**ROUTE, signature=draft["signature"], base=draft["base"], sheet=draft["sheet"]))
            before = web.request("/api/state")
            expected = web.call("comparison", **query)
            self.assertEqual(web.request(path, msg=query), expected)
            self.assertEqual(by_key(expected)["seconds"]["after"], "6 秒")
            web.request(path, msg=query, headers={"X-Studio":""}, status=403)
            web.request(path, msg=query, headers={"Origin":"https://invalid.example"}, status=403)
            for wrong in (["bad"], dict(query, version=2), dict(query, shot="S06"), dict(query, sheet=draft["sheet"])):
                web.request(path, msg=wrong, status=400)
            self.assertEqual(before, web.request("/api/state"))
            web.cli("export", str(archive))
        restored = web.root / "empty"
        web.cli("restore", str(archive), str(restored))
        self.assertEqual(web.call("comparison", directory=restored, **query), expected)
        with web.serve(restored):
            self.assertEqual(web.request(path, msg=query), expected)
