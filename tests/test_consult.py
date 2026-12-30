"""Shot-specific method suggestions use inert local fixtures. No reference files are opened."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import call
from studio import methods, techniques
from studio.db import Workspace
from tests import test_integration

SHOT=dict(project="demo",episode="E01",shot="S03")


def item(key,title,action="检查",refs=(),usage="观察动作前后"):
    return dict(id=key,category="试排",title=title,action=action,usage=usage,reason="只用于当前试排",
                sources=["sample/test.md:8-10"],checks=list(refs))


class ConsultTests(TestCase):
    def setUp(self):
        sandbox=TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root=Path(sandbox.name)
        self.w=Workspace(self.root/"data",live=False)
        self.library=self.root/"examples"
        self.library.mkdir(mode=0o700)
        self.path=self.library/"methods.json"
        for change in (patch.object(methods,"LOCAL",self.path),
                       patch.object(techniques,"LOCAL",self.library/"absent.json")):
            change.start()
            self.addCleanup(change.stop)

    def load(self,*rows):
        self.path.write_text(json.dumps(dict(schema=1,label="合成样例",items=list(rows))),encoding="utf-8")
        self.path.chmod(0o600)

    def read(self,**opts):
        before=deepcopy(self.w.view())
        result=call(self.w,"consult",dict(SHOT,**opts))
        self.assertEqual(before,self.w.view())
        self.assertEqual(json.loads(json.dumps(result,ensure_ascii=False)),result)
        return result

    def test_index_limits_titles_details_and_scope(self):
        self.load(item("A", "先看明暗", refs=["example-001"]),
                  item("B", "手的接触", "验收"), item("C", "物件", "参考"),
                  item("D", "自动工具", "不照搬"), item("E", "未定", "暂缓"))
        before = self.w.view()
        probe = call(self.w, "consult_index", SHOT)
        self.assertEqual(probe["groups"]["方法/试排"], 3)
        self.assertNotIn("先看明暗", str(probe))
        self.assertNotIn("sheet", probe)
        query = dict(SHOT, version=0, base=probe["base"], group="方法/试排")
        names = call(self.w, "consult_index", query)
        self.assertEqual(names["titles"], {"A": "先看明暗", "B": "手的接触", "C": "物件"})
        self.assertNotIn("观察动作前后", str(names))
        method = call(self.w, "consult_index", dict(query, id="A"))
        self.assertEqual(set(method["item"]), {"id", "title", "action", "usage", "reason"})
        self.assertEqual(method["item"]["usage"], "观察动作前后")
        check = call(self.w, "consult_index", dict(query, group="视频/表演", id="example-001"))
        self.assertEqual(set(check["item"]), {"id", "title", "check", "boundary"})
        self.assertEqual(check["item"]["title"], "光束与视线")
        for reply in (probe, names, method, check):
            self.assertNotIn("sample/test", str(reply))
            self.assertNotIn("灯塔回望", str(reply))
            self.assertNotIn("sources", str(reply))
        self.assertEqual(self.w.view(), before)

    def test_index_rejects_wrong_scope_hidden_ids_and_draft_overrides(self):
        self.load(item("AA", "定稿"), item("BB", "未定", "暂缓"))
        for diff in (dict(shot="S00"), dict(project="missing"), dict(episode="E99"),
                     dict(version=True), dict(version=1), dict(base="old"), dict(group=[]),
                     dict(group="方法/未知"), dict(id="AA"), dict(group="方法/试排", id="A"),
                     dict(group="方法/试排", id="BB"), dict(group="视频/表演", id="AA"),
                     dict(sheet={}), dict(path="/"), dict(focus="标题"), dict(write=True)):
            with self.subTest(diff=diff), self.assertRaises(ValueError):
                call(self.w, "consult_index", dict(SHOT, **diff))

    def test_index_observes_saved_still_scope_and_rejects_old_questions(self):
        self.load(item("A", "视频", refs=["example-002"]), item("B", "图片", refs=["example-006"]))
        first = call(self.w, "consult_index", SHOT)
        sheet = call(self.w, "plan", SHOT)["sheet"]
        sheet.update(goal="image")
        preview = call(self.w, "plan", dict(SHOT, sheet=sheet))
        self.w.change("plan_save", dict(project="demo", episode="E01", sheet=sheet,
                                       base=first["base"], signature=preview["signature"]), "导演")
        for old in (dict(base=first["base"]), dict(version=0), dict(group="视频/对白")):
            with self.assertRaises(ValueError):
                call(self.w, "consult_index", dict(SHOT, **old))
        active = call(self.w, "consult_index", dict(SHOT, version=1))
        self.assertEqual(active["workflow"], "image")
        self.assertTrue(all(k.startswith(("图片/", "方法/")) for k in active["groups"]))
        self.assertEqual(call(self.w, "consult_index", dict(SHOT, group="方法/试排"))["titles"], {"B": "图片"})

    def test_index_distinguishes_missing_invalid_and_sample(self):
        data = call(self.w, "consult_index", SHOT)
        self.assertEqual(data["methodStatus"], "missing")
        self.assertEqual(data["checkSource"], "示例检查项")
        self.load(item("AA", "此项禁止显示"))
        self.path.chmod(0o644)
        data = call(self.w, "consult_index", SHOT)
        self.assertEqual(data["methodStatus"], "invalid")
        self.assertFalse(any(k.startswith("方法/") for k in data["groups"]))

    def test_query_by_content_explains_match_and_excludes_deferred_actions(self):
        self.load(item("DEMO1","视线遵循光束",refs=["example-001"]),
                  item("DEMO2","提醒",refs=["example-001"],usage="只读"),
                  item("DEMO3","光束视线","暂缓"),item("DEMO4","光束视线","不照搬"))
        data=self.read()
        self.assertEqual(data["methodStatus"],"ready")
        self.assertEqual([m["id"] for m in data["methods"]],["DEMO1","DEMO2"])
        self.assertIn("视线",data["methods"][0]["matched"])
        self.assertEqual(data["methods"][1]["via"],"关联专项")
        self.assertNotIn("sources",data["methods"][0])
        self.assertNotIn("usage",data["methods"][0])
        self.assertLessEqual(len(data["checks"]),5)
        self.assertTrue(all(c["matched"] and not c["selected"] for c in data["checks"]))
        self.assertNotIn("sample/test",str(data))

    def test_explicit_search_uses_only_the_question_and_expands_known_terms(self):
        self.load(item("DEMO1","光线与灯塔"),item("DEMO2","检查手部接触",refs=["example-004"]),
                  item("DEMO3","远处口型","验收"))
        for term in ("手指","握住","拇指"):
            result=self.read(focus=term)
            self.assertIn("example-004",[i["id"] for i in result["checks"]])
            self.assertIn("DEMO2",[m["id"] for m in result["methods"]])
            self.assertNotIn("DEMO1",[m["id"] for m in result["methods"]])
        self.assertEqual(self.read(focus="陌生词甲乙丙")["checks"],[])
        self.assertEqual(self.read(focus="陌生词甲乙丙")["methods"],[])

    def test_intent_prefers_actor_cues_and_can_switch_to_graphic_design(self):
        self.load(item("DEMO1","动效中光束和视线的先后",refs=["example-010"]),
                  item("DEMO2","人物的目光与视线",refs=["example-001"]))
        self.assertEqual(self.read()["methods"][0]["id"],"DEMO2")
        self.assertEqual(self.read(focus="光束 动效")["methods"][0]["id"],"DEMO1")
        self.assertEqual(self.read(focus="光束 回眸")["methods"][0]["id"],"DEMO2")
        self.assertIn("example-002",[c["id"] for c in self.read(focus="配音")["checks"]])

    def test_spoken_direction_prioritizes_the_event_and_preserves_the_default(self):
        self.load(item("A", "前后人物位置"),
                  item("B", "让视线解释反应的先后"),
                  item("C", "反应与视线", action="暂缓"))
        start = self.read()
        reply = self.read(focus="人物转过身比灯光还早，怎么调整？")
        self.assertEqual(reply["methods"][0]["id"], "B")
        self.assertIn("视线", reply["methods"][0]["matched"])
        self.assertEqual(reply["checks"][0]["id"], "example-001")
        self.assertFalse(any(c["selected"] for c in reply["checks"]))
        self.assertIn("常用说法", reply["notice"])
        self.assertEqual(start, self.read())

    def test_spoken_questions_distinguish_picture_sound_and_editing(self):
        self.load(item("A", "对照原件的音色参考与录音"),
                  item("B", "依照参考图提取或忽略外形"),
                  item("C", "上一段的尾帧与续拍"),
                  item("D", "手部持物与换手"),
                  item("E", "机位与运镜"),
                  item("F", "台词停顿与时长"),
                  item("G", "标题文字的阅读顺序"),
                  item("H", "连戏需要核对天气"))
        for question, expected in (
                ("只借音色，原声不跟着放", "A"),
                ("两张图只借姿态", "B"),
                ("从上段最后一帧接着演", "C"),
                ("本来用左手拿，后来怎么跑到右手了", "D"),
                ("手持摄影画面有点晃", "E"),
                ("三秒台词读不完", "F"),
                ("片头那行字根本读不完", "G"),
                ("雨后地面干了，连戏怎么查", "H")):
            with self.subTest(question=question):
                result = self.read(focus=question)
                self.assertEqual(result["methods"][0]["id"], expected)
                self.assertTrue(result["methods"][0]["matched"])

    def test_sound_does_not_trigger_picture_references_or_change_medium(self):
        self.load(item("M1", "登记音色参考与录音", refs=["example-002"]),
                  item("M2", "多图参考的提取与忽略", refs=["example-006"]))
        reply = self.read(focus="只借音色")
        self.assertEqual([m["id"] for m in reply["methods"]], ["M1"])
        sheet = call(self.w, "plan", SHOT)["sheet"]
        sheet.update(goal="image")
        still = self.read(focus="嘴唇没动，但听到了原声", sheet=sheet)
        self.assertFalse(still["methods"])
        self.assertTrue(all(c["type"] == "image" for c in still["checks"]))

    def test_conversational_filler_and_ambiguous_words_do_not_fill_empty_results(self):
        self.load(item("A", "持物与换手"), item("B", "手指接触"),
                  item("C", "表演指导"), item("D", "手机阅读"))
        for question in ("我换手机了，怎么迁移文件？", "已经掌握了", "导演的车到了吗", "……？！"):
            with self.subTest(question=question):
                reply = self.read(focus=question)
                self.assertFalse(reply["checks"])
                self.assertFalse(reply["methods"])
        self.assertEqual(self.read(focus="手机")["methods"][0]["id"], "D")

    def test_fullwidth_lookup_and_hidden_decisions_survive_expansion(self):
        self.load(item("M61", "本轮证据"),
                  item("M62", "助手交接", action="不照搬"),
                  item("M63", "派给谁", action="暂缓"))
        self.assertEqual(self.read(focus="Ｍ６１")["methods"][0]["matched"], ["M61"])
        self.assertEqual(self.read(focus="任务派给哪个助手")["methods"], [])
        self.assertFalse(self.read(focus="M62")["methods"])

    def test_direct_identifier_is_case_insensitive_and_never_bypasses_scope(self):
        self.load(item("DEMO1","动作",refs=["example-001"]),item("DEMO2","造型","暂缓"))
        self.assertEqual(self.read(focus="demo1")["methods"][0]["id"],"DEMO1")
        self.assertFalse(self.read(focus="DEMO2")["methods"])
        self.assertEqual(self.read(focus="EXAMPLE-006")["checks"][0]["id"],"example-006")
        still=call(self.w,"plan",SHOT)["sheet"]
        still.update(goal="image")
        self.assertFalse(self.read(focus="demo1",sheet=still)["methods"])
        self.assertFalse(self.read(focus="example-001",sheet=still)["checks"])

    def test_edited_text_and_selected_check_do_not_change_the_saved_plan(self):
        sheet=call(self.w,"plan",SHOT)["sheet"]
        r=sheet["rows"][2]
        r.update(action="手指拿起信封",checks=[dict(id="example-004",result="pending",note="")])
        data=self.read(sheet=sheet)
        self.assertTrue(next(c for c in data["checks"] if c["id"]=="example-004")["selected"])
        self.assertFalse(call(self.w,"plan",SHOT)["sheet"]["rows"][2]["checks"])
        r.update(action="退后一小步",intent="让观众看到人物",entry="",exit="",scene="",
                 camera="",scale="",sound="",refs=[],checks=[])
        self.assertFalse(self.read(sheet=sheet)["checks"])
        r.update(dialogue="到了",speaker="甲")
        self.assertIn("example-002",[c["id"] for c in self.read(sheet=sheet)["checks"]])

    def test_still_mode_never_suggests_video_checks_or_recites_hidden_audio(self):
        self.load(item("DEMO1","造型检查",refs=["example-006"]),
                  item("DEMO2","造型对白",refs=["example-002"]))
        sheet=call(self.w,"plan",SHOT)["sheet"]
        sheet.update(goal="image")
        sheet["rows"][2].update(dialogue="不应流出的原句",speaker="甲")
        result=self.read(sheet=sheet,focus="造型")
        self.assertEqual([m["id"] for m in result["methods"]],["DEMO1"])
        self.assertTrue(result["checks"])
        self.assertTrue(all(c["type"]=="image" for c in result["checks"]))
        self.assertNotIn("不应流出",str(result))
        self.assertEqual(self.read(sheet=sheet,focus="对白")["checks"],[])

    def test_no_method_pack_and_invalid_pack_remain_distinguishable(self):
        self.assertEqual(self.read()["methodStatus"],"missing")
        self.load(item("DEMO1","示例"))
        self.path.chmod(0o644)
        result=self.read(focus="对白")
        self.assertEqual(result["methodStatus"],"invalid")
        self.assertTrue(result["checks"])
        self.assertFalse(result["methods"])
        for bad in (dict(shot="S06"),dict(project="missing"),dict(focus=["a"]),dict(focus="\0"),
                    dict(focus="字"*121),dict(focus=0),dict(run=True),dict(episode=None),dict(shot="@unassigned")):
            with self.subTest(keys=list(bad)),self.assertRaises(ValueError):
                self.read(**bad)


class AdvisorIntegrationTests(TestCase):
    def test_index_cli_does_not_create_modify_or_seed_a_workspace(self):
        flow = test_integration.IntegrationTests()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        flow.cli("call", "consult_index", "-", payload=SHOT, ok=False)
        self.assertFalse(flow.data.exists())
        flow.data.mkdir()
        flow.cli("call", "consult_index", "-", payload=SHOT, ok=False)
        self.assertEqual(list(flow.data.iterdir()), [])
        plan = flow.call("plan", **SHOT)
        files = lambda: {f.name: (f.read_bytes(), f.stat().st_mtime_ns) for f in flow.data.iterdir()}
        before = files()
        info = flow.call("consult_index", **SHOT, version=0)
        self.assertEqual(info["base"], plan["base"])
        self.assertTrue(info["groups"])
        group = next(iter(info["groups"]))
        titles = flow.call("consult_index", **SHOT, group=group)["titles"]
        key = next(iter(titles))
        detail = flow.call("consult_index", **SHOT, group=group, id=key)["item"]
        self.assertEqual(detail["title"], titles[key])
        self.assertEqual(files(), before)

    def test_read_only_cli_http_parity_origin_restart_and_restore(self):
        flow=test_integration.IntegrationTests()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        example=dict(SHOT,focus="对白")
        recipe=dict(SHOT,notation="underscore")
        with flow.serve():
            plan=flow.request("/api/plan",msg=SHOT)
            flow.action("plan_save",dict(project="demo",episode="E01",sheet=plan["sheet"],
                                         base=plan["base"],signature=plan["signature"]))
            before=flow.request("/api/state")
            for name,query in (("consult",example),("consult",dict(SHOT,focus="她转身太早了")),
                               ("prepare",recipe)):
                route="/api/"+name
                self.assertEqual(flow.request(route,msg=query),flow.call(name,**query))
                flow.request(route,msg=query,headers={"Origin":"https://invalid.example"},status=403)
                flow.request(route,msg=dict(query,write=True),status=400)
            packet=flow.call("prepare",**recipe)["packet"]
            self.assertFalse(packet["platformAuthorized"])
            self.assertTrue(flow.request("/api/prepare",msg=dict(recipe,packet=packet))["comparison"]["same"])
            flow.request("/api/prepare",msg=dict(recipe,packet='{"a":1,"a":2}'),status=400)
            self.assertEqual(flow.request("/api/state"),before)
        with flow.serve():
            self.assertEqual(flow.request("/api/prepare",msg=recipe)["packet"],packet)
        archive=flow.root/"demo.json"
        flow.cli("export",str(archive))
        target=flow.root/"fresh"
        flow.cli("restore",str(archive),str(target))
        self.assertEqual(flow.call("prepare",directory=target,**recipe)["packet"],packet)
