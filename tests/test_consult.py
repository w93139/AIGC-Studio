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
            for name,query in (("consult",example),("prepare",recipe)):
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
