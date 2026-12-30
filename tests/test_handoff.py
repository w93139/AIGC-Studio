"""A single text-only assignment, using temporary workspaces and synthetic shots."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from app import call
from studio import backup, handoff, model, snapshot, techniques
from studio.db import Workspace, validate_restore
from tests import test_integration, test_snapshot


SHOT = dict(project="demo", episode="E01", shot="S03")
TASK = dict(stage="revision", owner="Codex", goal="将转头推迟半拍", output="一份返修说明",
            criteria=["保留红衣和机位", "交代灯光如何触发反应"])
ANSWER = dict(result="灯光照到脚下时，停半拍再转头。", evidence=["原稿的红衣和背面机位未改", "灯光先出现，再移视线"])


class HandoffTests(TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.data = self.root / "本机"
        self.app = Workspace(self.data, live=False)
        self.read_fixture = snapshot.read
        for guard in (patch.object(techniques, "LOCAL", self.root / "absent.json"),
                      patch.object(snapshot, "read", side_effect=AssertionError("不读取真实项目"))):
            guard.start()
            self.addCleanup(guard.stop)
        self.where = SHOT.copy()

    def page(self):
        return call(self.app, "handoff", self.where)

    def write(self, action, **options):
        page = self.page()
        x = {**self.where, "base":page["base"], **options}
        if action == "review":
            x.setdefault("id",page["active"]["id"])
            self.app.change("handoff_review",x)
        else:
            call(self.app, "handoff_" + action, x)
        return self.page()["active"]

    def open(self, **options):
        return self.write("open", **{**TASK, **options})

    def material(self, task):
        return next(x for line in task["brief"].splitlines()
                    if line.startswith("{") and "bindings" in (x := json.loads(line)))

    def save_sheet(self, **patch):
        page = call(self.app, "plan", dict(SHOT, patch=patch))
        call(self.app, "plan_save", dict(SHOT, base=page["base"], signature=page["signature"], sheet=page["sheet"]))

    def test_only_unresolved_checks_are_offered_and_the_director_chooses_what_to_send(self):
        self.save_sheet(checks=[dict(id="example-001", result="pending"),
                                dict(id="example-002", result="revise", note="核听者"),
                                dict(id="example-003", result="skip", note="没有跟拍"),
                                dict(id="example-004", result="pass", note="纸面有形变"),
                                dict(id="video-999", result="pending")])
        offered = [v for v in self.page()["suggestions"] if v["id"] != "join"]
        self.assertEqual([v["id"] for v in offered], ["example-001", "example-002"])
        text = offered[0]["text"]
        check = techniques.EXAMPLES[0]
        self.assertIn(check["check"], text)
        self.assertIn(check["boundary"], text)
        self.assertNotIn(check["source"], text)
        task = self.open(criteria=[*TASK["criteria"], text])
        self.assertEqual(self.page()["suggestions"], [])
        self.assertIn(text, task["brief"])
        self.assertNotIn(techniques.EXAMPLES[1]["check"], task["brief"])
        self.assertNotIn(techniques.EXAMPLES[2]["check"], task["brief"])
        self.assertEqual(task["template"]["evidence"], ["", "", ""])
        with self.assertRaises(ValueError):
            self.write("report", report=dict(task["template"], **ANSWER))
        self.write("report", report=dict(task["template"], result="待看片", evidence=["a", "b", "未见原片"]))
        self.write("review", decision="accept")
        self.assertEqual(call(self.app,"plan",SHOT)["sheet"]["rows"][2]["checks"][0]["result"],"pending")
        self.where = dict(SHOT,shot="S04")
        self.assertFalse(any(i["id"].startswith("example") for i in self.page()["suggestions"]))

    def test_reviewed_check_only_resurfaces_after_a_change_in_its_evidence(self):
        self.save_sheet(checks=[dict(id="example-001",result="pass",note="转头滞后")])
        self.assertFalse(any(i["id"]=="example-001" for i in self.page()["suggestions"]))
        self.save_sheet(action="邮差看到灯光，随后转头。")
        self.assertTrue(any(i["id"]=="example-001" for i in self.page()["suggestions"]))

    def test_still_only_offers_visible_image_checks_and_omits_seam_timing(self):
        page = call(self.app,"plan",SHOT)
        page["sheet"]["goal"]="image"
        page["sheet"]["rows"][2].update(intent="续拍",checks=[dict(id=k) for k in ("example-001","example-006","example-010")])
        draft = call(self.app,"plan",dict(SHOT,sheet=page["sheet"]))
        call(self.app,"plan_save",dict(SHOT,base=draft["base"],signature=draft["signature"],sheet=draft["sheet"]))
        self.assertEqual([v["id"] for v in self.page()["suggestions"]],["example-006"])

    def test_seam_is_offered_for_source_footage_but_not_for_a_camera_reference(self):
        call(self.app,"job_add",dict(SHOT,key="roll",label="原件",assetType="video_ref",sourceSeconds=5))
        for role in ("camera","source"):
            self.save_sheet(join="cut",media=[dict(kind="video",key="roll",role=role,extract="动作",ignore="造型")])
            seams = [i for i in self.page()["suggestions"] if i["id"]=="join"]
            self.assertEqual(len(seams), int(role=="source"))
            if seams:
                for word in ("动作","尾句","底噪","新增内容","不预扣"):
                    self.assertIn(word,seams[0]["text"])

    def test_skipped_repair_is_history_even_if_its_lesson_was_previously_used(self):
        p = self.app.view()["projects"][0]
        note, candidate = p["feedback"][0], p["candidates"][0]["id"]
        self.app.change("decide", dict(project="demo", candidate=candidate, state="approved"))
        self.app.change("reuse", dict(SHOT, candidate=candidate))
        patch = dict(decision="skip", reason="已拒绝的旧做法", target=note["job"], feedbackId=note["id"],
                     keep=note["keep"], evidence=note["evidence"], fix=note["fix"])
        draft = call(self.app, "plan", dict(SHOT, patch=patch))
        call(self.app, "plan_save", dict(SHOT, base=draft["base"], signature=draft["signature"], sheet=draft["sheet"]))
        stage = self.page()["defaultStage"]
        self.assertNotEqual(stage, "revision")
        task = self.open(stage=stage, goal="只复查新稿", output="复查意见", criteria=["核对原意"])
        data = self.material(task)
        self.assertEqual(data["shot"]["decision"], "skip")
        self.assertFalse({"target","feedbackId","keep","fix","evidence","reason"} & data["shot"].keys())
        self.assertIsNone(data["feedback"])
        self.assertEqual(data["applied"], [])
        self.assertIn("不采纳", task["brief"])
        self.assertNotIn(note["fix"], task["brief"])
        self.assertEqual(call(self.app, "plan", SHOT)["sheet"]["rows"][2]["fix"], note["fix"])

    def test_explicit_lesson_supplies_keep_and_fix_only_and_revocation_expires_receipt(self):
        p = self.app.view()["projects"][0]
        note, candidate = p["feedback"][0], p["candidates"][0]["id"]
        self.where["shot"] = "S02"
        with self.assertRaises(ValueError):
            self.app.change("reuse", dict(self.where, candidate=candidate))
        self.app.change("decide", dict(project="demo", candidate=candidate, state="approved"))
        other = self.open(stage="outline")
        self.assertEqual(self.material(other)["applied"], [])
        self.write("review", decision="withdraw", reason="补充经验")
        self.app.change("reuse", dict(self.where, candidate=candidate))
        task = self.open(stage="outline")
        use, = self.material(task)["applied"]
        for key in ("keep","fix"):
            self.assertEqual(use[key], note[key])
        for key in ("note","evidence","intent"):
            self.assertNotIn(note[key], task["brief"])
        self.write("report", report=dict(task["template"], **ANSWER))
        self.write("review", decision="accept")
        blob = self.app.change("export", {})
        validate_restore(blob)
        backup.restore(blob, self.root / "fresh")
        self.app = Workspace(self.root / "fresh", live=False)
        self.assertEqual(call(self.app, "context", self.where)["acceptedHandoff"]["id"], task["id"])
        self.app.change("decide", dict(project="demo", candidate=candidate, state="revoked", reason="范围有误"))
        self.assertTrue(self.page()["history"][0]["stale"])
        self.assertNotIn("acceptedHandoff", call(self.app, "context", self.where))
        self.assertEqual(self.material(self.open())["applied"], [])

    def test_project_lesson_uses_approved_supplement_without_exporting_source_review(self):
        source = dict(SHOT, shot="S01")
        f = call(self.app, "feedback", dict(source, job="shot-1", verdict="pass", note="仅原镜可见的备注"))
        c = call(self.app, "nominate", dict(project="demo", feedback=f["id"], scope="project", kind="success",
                 scene="港口", boundary="仅适用同一地点", keep="固定灯塔位置", fix="缩短空镜",
                 evidence="原片私人时点", intent="原镜动机"))["id"]
        self.app.change("decide", dict(project="demo", candidate=c, state="approved"))
        self.where.update(episode="E02", shot="S06")
        self.app.change("reuse", dict(self.where, candidate=c, note="对照上一集"))
        task = self.open()
        use, = self.material(task)["applied"]
        self.assertEqual((use["keep"], use["fix"], use["note"]), ("固定灯塔位置","缩短空镜","对照上一集"))
        self.assertNotRegex(task["brief"], "原镜可见|私人时点|原镜动机")
        self.write("review", decision="withdraw", reason="改静帧")
        sheet = call(self.app, "plan", self.where)["sheet"]
        draft = call(self.app, "plan", dict(self.where, sheet=dict(sheet, goal="image")))
        call(self.app, "plan_save", dict(self.where, base=draft["base"], signature=draft["signature"], sheet=draft["sheet"]))
        self.assertNotIn("缩短空镜", self.open(stage="prompt")["brief"])

    def test_unreferenced_same_shot_audio_cannot_expire_still_receipt(self):
        sheet = call(self.app, "plan", SHOT)["sheet"]
        draft = call(self.app, "plan", dict(SHOT, sheet=dict(sheet, goal="image")))
        call(self.app, "plan_save", dict(SHOT, base=draft["base"], signature=draft["signature"], sheet=draft["sheet"]))
        task = self.open(stage="prompt")
        self.write("report", report=dict(task["template"], **ANSWER))
        self.write("review", decision="accept")
        self.app.change("job_add", dict(SHOT,key="record",label="风声",assetType="audio",estimated=0))
        self.assertFalse(self.page()["history"][0]["stale"])
        self.assertEqual(call(self.app, "context", SHOT)["acceptedHandoff"]["id"], task["id"])

    def test_single_shot_scope_and_accepted_text_never_edits_or_approves_the_art(self):
        before = self.app.view()["projects"][0]
        p = self.page()
        self.assertTrue(p["canOpen"])
        self.assertFalse(p["platformAuthorized"])
        self.assertEqual({v["id"] for v in p["stageOptions"]},
                         {"outline","analysis","adapt","storyboard","assets","prompt","review","revision"})
        task = self.open(owner="创作助手甲")
        self.assertEqual(json.loads(task["brief"].splitlines()[-1]),task["template"])
        self.assertIn("先亮灯", task["brief"])
        self.assertIn("S04", task["brief"])
        self.assertIn('"index":2',task["brief"])
        self.assertNotIn("S06",task["brief"])
        self.assertNotIn("拇指抚过封口",task["brief"])
        self.assertNotIn("低饱和青色海面",task["brief"])
        self.assertEqual(task["state"],"waiting")
        self.assertFalse(task["reportValid"])
        self.assertEqual(call(self.app,"context",SHOT)["handoff"]["id"],task["id"])
        compact = model.overview(self.app.view())["projects"][0]
        self.assertNotIn("handoffs",compact)
        self.assertEqual(compact["activeHandoffs"][0]["id"],task["id"])
        self.assertNotIn("goal",compact["activeHandoffs"][0])
        report = dict(task["template"], **ANSWER)
        ready = self.write("report",report=json.dumps(report,ensure_ascii=False))
        self.assertTrue(ready["reportValid"] and ready["canAccept"] and ready["canRevise"])
        self.assertFalse(ready["accepted"] or ready["canReport"])
        self.assertIsNone(ready["template"])
        self.assertNotIn(ANSWER["result"], json.dumps(model.overview(self.app.view()),ensure_ascii=False))
        with self.assertRaises(ValueError):
            call(self.app, "handoff_review",dict(self.where, base=self.page()["base"],id=task["id"],decision="accept"))
        with self.assertRaises(ValueError):
            self.app.change("handoff_review",dict(self.where, base=self.page()["base"],id=task["id"],decision="accept"),"Codex")
        self.assertIsNone(self.write("review",decision="accept"))
        saved = self.page()["history"][0]
        self.assertTrue(saved["accepted"])
        self.assertEqual(saved["report"],report)
        after = self.app.view()["projects"][0]
        self.assertFalse(handoff.overview(after))
        self.assertEqual({k:v for k,v in after.items() if k not in ("handoffs","updated")},
                         {k:v for k,v in before.items() if k != "updated"})
        self.assertEqual([x["actor"] for x in self.app.view()["audit"]],["导演","Codex","Codex"])

    def test_report_needs_matching_identity_and_explicit_evidence(self):
        task = self.open()
        report = dict(task["template"],**ANSWER)
        bad = [None, "{}", True, [], {}, "…", task["template"], "["*2000 + "]"*2000,
               '{"x":' * 2000 + '0' + '}' * 2000, "0"*260000,
               '{"attempt":4,'+json.dumps(report)[1:],
               json.dumps(report)+" extra", {**report, "result": {"path": "/not-read"}}]
        bad.extend([{key:v for key,v in report.items() if key != k} for k in report])
        bad.extend(dict(report, **delta) for delta in [
            {"stage":"prompt"}, {"owner":"别人"}, {"basis":"0"*32}, {"project":"other"},
            {"episode":"E02"}, {"shot":"S04"}, {"id":"0"*32}, {"version":True}, {"version":1},
            {"schema":True}, {"attempt":True}, {"attempt":1.0}, {"attempt":0},
            {"status":"accepted"}, {"status":"failed"}, {"status":"partial"}, {"status":"blocked"},
            {"status":{}}, {"result":" \u200b "}, {"result":"x"*16001}, {"result":"\ud800"},
            {"result":"\x01bad"}, {"evidence":[]}, {"evidence":["证据一",""]},
            {"evidence":["好","好", "多余"]}, {"evidence":["好","\n\t"]}, {"evidence":["依据",False]},
            {"errors":["缺剧本"]}, {"remaining":["待听"]}, {"remaining":False},
            {"path":"/not-read"},{"decision":"accept"},{"criteria":["已改"]}])
        before = self.app.path.read_bytes()
        base = self.page()["base"]
        for i,r in enumerate(bad):
            with self.subTest(index=i), self.assertRaises(ValueError):
                call(self.app,"handoff_report",dict(self.where,base=base,report=r))
        self.assertEqual(self.app.path.read_bytes(),before)
        self.assertEqual(self.page()["active"],task)

    def test_picture_brief_excludes_its_hidden_script_and_time_based_media(self):
        loc = dict(project="demo",episode="E01")
        text = ("镜号 | 景别角度 | 画面描述 | 声音 | 运镜 | 时长\n"
                "S07 | 全景 | 海鸥飞过 | 旧原稿暗号 | 推远 | 4秒")
        draft = call(self.app,"breakdown",dict(loc,text=text))
        self.assertTrue(draft["canImport"])
        call(self.app,"shots_import",dict(loc,text=text,signature=draft["signature"]))
        self.where["shot"]="S07"
        for key, role in (("sound-private","audio"),("video-private","video_ref")):
            call(self.app,"job_add",dict(self.where,key=key,label="海边私有音画",assetType=role,sourceSeconds=15))
            self.app.change("feedback",dict(self.where,job=key,verdict="pass",note="仅视频审核"))
        sheet=call(self.app,"plan",loc)["sheet"]
        row=sheet["rows"][-1]
        row.update(sound="藏起的潮声",camera="藏起的运镜",exit="藏起的落幅",lines=[
                   dict(speaker="旁白",kind="narration",dialogue="藏起的台词",start=.1,end=2)])
        row["media"] = [dict(key=k,kind=t,role=role,start=1,end=2,offset=1.2,
                           extract="隐藏的用法",ignore="隐藏的忽略",owner="原片中的人")
                        for k,t,role in (("sound-private","audio","sound"),("video-private","video","camera"))]
        row["refs"] = [dict(key="port",role="place",owner="灯塔",start=1,end=2,extract="海面",ignore="人物")]
        sheet["goal"]="image"
        draft=call(self.app,"plan",dict(loc,sheet=sheet))
        call(self.app,"plan_save",dict(loc,base=draft["base"],signature=draft["signature"],sheet=sheet))
        task = self.open(stage="prompt",goal="只整理这张图的描述")
        self.assertNotRegex(task["brief"],r"private|旧原稿|私有音画|仅视频|隐藏的|藏起的|原片中的人|推远")
        self.assertNotRegex(task["brief"],r'"(offset|start|end|seconds|sourceSeconds|media|original|dialogue|sound)"')
        self.assertIn("海鸥飞过",task["brief"])
        self.assertIn("灯塔",task["brief"])
        self.assertIn("旧原稿暗号",call(self.app,"context",self.where)["shot"]["origin"]["text"])

    def test_media_bindings_have_independent_indices_and_source_duration_evidence(self):
        loc = dict(project="demo",episode="E01")
        for key, role in (("sound-b","audio"),("video-b","video_ref")):
            call(self.app,"job_add",dict(self.where,key=key,label="本镜参考",assetType=role,sourceSeconds=9.5))
            self.app.change("feedback",dict(self.where,job=key,verdict="pass",note="参考可用"))
        media = [dict(key=k,kind=t,role=role,start=1,end=2,offset=1.2,
                      extract="核对节奏",ignore="颜色",owner="邮差")
                 for k,t,role in (("sound-b","audio","sound"),("video-b","video","camera"))]
        draft=call(self.app,"plan",dict(self.where,patch={"media":media}))
        call(self.app,"plan_save",dict(loc,base=draft["base"],signature=draft["signature"],sheet=draft["sheet"]))
        task=self.open(stage="assets")
        shot=next(x for line in task["brief"].splitlines() if line.startswith("{")
                  and "bindings" in (x := json.loads(line)))
        self.assertEqual([b["index"] for b in shot["bindings"]],[1,2,1,1])
        self.assertEqual([b["offset"] for b in shot["bindings"] if "offset" in b],[1.2,1.2])
        self.assertEqual([v["sourceSeconds"] for v in shot["versions"] if "sourceSeconds" in v],[9.5,9.5])
        view = self.app.view()
        job = next(j for j in view["projects"][0]["jobs"] if j["key"]=="video-b")
        job["sourceSeconds"] = 9
        self.assertTrue(handoff.preview(view,self.where)["active"]["stale"])
        self.assertFalse(self.page()["active"]["stale"])

    def test_only_one_current_assignment_and_no_foreign_fields(self):
        page = self.page()
        before = self.app.path.read_bytes()
        for bad in [{"criteria":[]},{"criteria":[1]}, {"criteria":["同一 项", "同一    项"]},
                    {"criteria":["x"]*9}, {"stage":"dispatch"}, {"stage":[]},
                    {"owner":"\n"}, {"owner":"两\n人"}, {"owner":"x"*81}, {"goal":{}},
                    {"goal":" "},{"output":" "},{"attempt":2},{"platformAuthorized":True},
                    {"actor":"导演"},{"base":"舊"},{"id":"人填编号"}]:
            with self.subTest(list(bad)), self.assertRaises(ValueError):
                self.open(**bad)
        self.assertEqual(before,self.app.path.read_bytes())
        for bad in ({"shot":""},{"shot":"@unassigned"},{"shot":"S06"},{"version":0},{"episode":"E02"}):
            with self.assertRaises(ValueError):
                call(self.app,"handoff",{**self.where, **bad})
        first = self.open()
        with self.assertRaises(ValueError):
            self.open(stage="assets")
        with self.assertRaises(ValueError):
            self.write("review",decision="withdraw")
        self.write("review",decision="withdraw",reason="换阶段")
        with self.assertRaises(ValueError):
            self.open(base=page["base"])
        second = self.open()
        self.assertNotEqual(first["id"],second["id"])
        with self.assertRaises(ValueError):
            self.write("report",report=dict(first["template"],**ANSWER))
        self.assertEqual(self.page()["history"][0]["state"],"withdrawn")

    def test_partial_resume_revision_limits_and_obsolete_rounds(self):
        a = self.open()
        reply = dict(a["template"],status="partial",result="已核对机位",remaining=["需要核对光束位置"])
        p = self.write("report",report=reply)
        self.assertTrue(p["canResume"] and p["reportValid"])
        self.assertFalse(p["canAccept"] or p["canRevise"])
        for decision in ("accept","revise","resume"):
            with self.assertRaises(ValueError):
                self.write("review",decision=decision)
        second = self.write("review",decision="resume",reason="已定位光束")
        self.assertIn("已核对机位",second["brief"])
        self.assertIn("已定位光束",second["brief"])
        self.assertEqual(second["attempt"],2)
        self.assertEqual(second["id"],a["id"])
        with self.assertRaises(ValueError):
            self.write("report",report=dict(a["template"],**ANSWER))
        self.write("report",report=dict(second["template"],**ANSWER))
        third = self.write("review",decision="revise",reason="明确第一次可见的时间")
        self.assertEqual(third["attempt"],3)
        failed = self.write("report",report=dict(third["template"],status="failed",errors=["依据不足"]))
        self.assertFalse(failed["canResume"] or failed["canAccept"])
        with self.assertRaises(ValueError):
            self.write("review",decision="resume",reason="第四轮")
        self.write("review",decision="withdraw",reason="重定范围")
        final=self.page()["history"][0]
        self.assertEqual([r["decision"] for r in final["rounds"]],["resume","revise","withdraw"])
        self.assertEqual(final["rounds"][0]["report"],reply)
        self.assertEqual(final["state"],"withdrawn")
        validate_restore(self.app.change("export",{}))

    def test_blocked_can_resume_with_new_information_and_keeps_the_owner(self):
        first = self.open()
        blocked = self.write("report",report=dict(first["template"],status="blocked",remaining=["需澄清目标"]))
        self.assertTrue(blocked["canResume"])
        for bad in ({"id":"wrong"},{"owner":"替换者"},{"attempt":3}):
            with self.assertRaises(ValueError):
                self.write("review",decision="resume",reason="保持镜长",**bad)
        task = self.write("review",decision="resume",reason="保持镜长")
        self.assertEqual((task["owner"],task["rounds"][1]["note"]),("Codex","保持镜长"))
        self.assertEqual(self.app.view()["audit"][0]["target"],task["id"])

    def test_old_ready_result_cannot_apply_after_new_sheet_or_decision(self):
        draft = call(self.app,"plan",{k:SHOT[k] for k in ("project","episode")})
        a = self.open()
        ready = self.write("report",report=dict(a["template"],**ANSWER))
        self.assertTrue(ready["canAccept"])
        call(self.app,"plan_save",dict(project="demo",episode="E01",base=draft["base"],
                                      signature=draft["signature"],sheet=draft["sheet"]))
        stale = self.page()["active"]
        self.assertTrue(stale["stale"] and stale["canWithdraw"])
        for decision in ("accept","revise","resume"):
            with self.assertRaises(ValueError):
                self.write("review",decision=decision,reason="旧任务")
        self.write("review",decision="withdraw",reason="已保存底稿")
        b = self.open()
        self.assertEqual(b["version"],1)
        plan=call(self.app,"plan",dict(project="demo",episode="E01"))
        self.app.change("plan_confirm",{k:plan[k] for k in ("project","episode","base","signature")})
        self.assertTrue(self.page()["active"]["stale"])
        with self.assertRaises(ValueError):
            self.write("report",report=dict(b["template"],**ANSWER))

    def test_foreign_episode_and_unrelated_reviews_do_not_stale_a_handoff(self):
        a=self.open()
        self.app.change("shot_add",dict(project="demo",episode="E02",shot="S03",title="同名镜头"))
        self.where["episode"]="E02"
        b=self.open()
        self.assertNotEqual(b["id"],a["id"])
        with self.assertRaises(ValueError):
            self.write("report",report=dict(a["template"],**ANSWER))
        self.where["episode"]="E01"
        self.app.change("feedback",dict(project="demo",episode="E02",shot="S06",job="board-6",
                                         note="另一集仍有意见",verdict="revise"))
        self.assertFalse(self.page()["active"]["stale"])
        self.assertNotIn("另一集",self.page()["active"]["brief"])
        self.app.change("feedback",dict(self.where,job="look",note="保持原造型",verdict="pass"))
        self.assertTrue(self.page()["active"]["stale"])
        self.where["episode"]="E02"
        self.assertFalse(self.page()["active"]["stale"])

    def test_tail_lineage_checks_assets_and_repair_bases_without_exposing_other_shots(self):
        loc = dict(project="demo", episode="E01")
        source = dict(loc, shot="S01")
        call(self.app, "job_add", dict(source, key="audio-1", label="前段配音", assetType="audio", sourceSeconds=4))
        self.app.change("feedback", dict(source, job="audio-1", note="前段配音可用", verdict="pass"))
        sheet = call(self.app, "plan", loc)["sheet"]
        first, second, _, _, last = sheet["rows"]
        first["refs"].append(dict(key="board-1", role="style", extract="前段私有要求", ignore="无"))
        first["media"] = [dict(key="audio-1", kind="audio", role="sound", extract="前段节奏", ignore="无")]
        second.update(target="shot-2", decision="adopt", keep="前段保留", fix="前段修改", evidence="前段证据")
        last["join"] = "tail"
        draft = call(self.app, "plan", dict(loc, sheet=sheet))
        call(self.app, "plan_save", dict(loc, base=draft["base"], signature=draft["signature"], sheet=sheet))
        self.where["shot"] = "S05"
        self.assertTrue(any(i["id"]=="join" for i in self.page()["suggestions"]))
        task = self.open(stage="prompt")
        self.assertNotRegex(task["brief"], r"前段|board-1|shot-2|audio-1|拇指抚过封口")
        for key in ("board-1", "shot-2", "audio-1"):
            with self.subTest(upstream=key):
                view = self.app.view()
                project = view["projects"][0]
                next(j for j in project["jobs"] if j["key"] == key)["review"] = "revise"
                model.summarize(project)
                self.assertTrue(handoff.preview(view, self.where)["active"]["stale"])
        self.app.change("feedback", dict(loc, shot="S01", job="board-1", note="前段暂不可用", verdict="revise"))
        current = self.page()["active"]
        self.assertTrue(current["stale"])
        self.assertFalse(current["canReport"] or current["brief"])
        with self.assertRaises(ValueError):
            self.write("report", report=dict(task["template"], **ANSWER))
        self.write("review", decision="withdraw", reason="检查前段")
        reopened = self.open(stage="assets")
        self.assertIn("上游片段 C01", reopened["brief"])
        self.assertNotRegex(reopened["brief"], r"前段|board-1|shot-2")

    def test_unlinked_clip_does_not_invalidate_a_draft_handoff(self):
        loc = dict(project="demo", episode="E01")
        sheet = call(self.app, "plan", loc)["sheet"]
        sheet["rows"][0]["refs"].append(dict(key="board-1", role="style", extract="前段风格", ignore="无"))
        sheet["rows"][2]["join"] = "separate"
        draft = call(self.app, "plan", dict(loc, sheet=sheet))
        call(self.app, "plan_save", dict(loc, base=draft["base"], signature=draft["signature"], sheet=draft["sheet"]))
        task = self.open(stage="prompt")
        self.app.change("feedback", dict(loc, shot="S01", job="board-1", note="对照另段", verdict="revise"))
        self.assertEqual(self.page()["active"], task)

    def test_only_matching_model_preference_matters_and_it_grants_no_permissions(self):
        def update(**values):
            prefs = self.app.view()["projects"][0]["prefs"]
            self.app.change("prefs", dict(prefs, project="demo", **values))
        task = self.open(stage="prompt")
        self.assertIn('"modelPreference":"HappyWan"', task["brief"])
        self.assertIn("仅为型号偏好", task["brief"])
        self.assertNotIn("GPT Image", task["brief"])
        update(image="GPT Image 2.6")
        self.assertEqual(self.page()["active"], task)
        ready = self.write("report", report=dict(task["template"], **ANSWER))
        self.assertTrue(ready["canAccept"])
        update(video="Seedance 2.5")
        self.assertTrue(self.page()["active"]["stale"])
        with self.assertRaises(ValueError):
            self.write("review", decision="accept")
        self.write("review", decision="withdraw", reason="改为静帧")
        loc = dict(project="demo", episode="E01")
        sheet = call(self.app, "plan", loc)["sheet"]
        sheet["goal"] = "image"
        draft = call(self.app, "plan", dict(loc, sheet=sheet))
        call(self.app, "plan_save", dict(loc, base=draft["base"], signature=draft["signature"], sheet=sheet))
        still = self.open(stage="prompt")
        self.assertIn('"modelPreference":"GPT Image 2.6"', still["brief"])
        self.assertNotIn("Seedance", still["brief"])
        update(video="HappyWan")
        self.assertEqual(self.page()["active"], still)
        update(image="GPT Image 2.5")
        self.assertTrue(self.page()["active"]["stale"])
        self.assertFalse(self.page()["platformAuthorized"])

    def test_editorial_swap_invalidates_old_assignments_and_only_supplies_matching_shot_edits(self):
        where=dict(project="demo",episode="E01")
        def save(camera):
            draft=call(self.app,"plan",dict(self.where,patch={"camera":camera}))
            call(self.app,"plan_save",dict(where,base=draft["base"],signature=draft["signature"],sheet=draft["sheet"]))
        def select(winner,current):
            report = call(self.app,"selection",where)
            edit = dict(shot="S03",priority="must",keep="机位",evidence="第 2 秒",fix=current)
            edits = [edit,dict(edit,shot="S04",fix="另镜修正意见")] if winner else []
            self.app.change("selection_decide",dict(where,signature=report["signature"],edits=edits,
                                                    winner=winner,reason="选稿理由不进入任务书"))
        save("俯视")
        save("缓慢推近")
        select(1,"仅旧稿的意见")
        self.assertEqual(self.page()["selection"]["state"],"earlier")
        old = self.open()
        self.assertIn("v1",old["brief"])
        self.assertIn("v2",old["brief"])
        self.assertNotRegex(old["brief"],"仅旧稿|另镜修正|选稿理由不进入")
        select(2,"本镜最新修改")
        page = self.page()
        self.assertTrue(page["active"]["stale"])
        self.assertEqual((page["selection"]["state"],page["defaultStage"]),("active","revision"))
        self.write("review",decision="withdraw",reason="选稿变化")
        new = self.open()
        self.assertIn("本镜最新修改",new["brief"])
        self.assertNotRegex(new["brief"],"仅旧稿|另镜修正|选稿理由不进入")
        select(None,"无")
        self.assertTrue(self.page()["active"]["stale"])
        self.write("review",decision="withdraw",reason="重定目标")
        self.assertEqual(self.page()["selection"]["state"],"returned")
        self.assertNotIn("本镜最新修改",self.open()["brief"])
        save("再缓一步")
        self.assertEqual(self.page()["selection"]["state"],"stale")
        self.assertFalse(self.page()["selection"]["edits"])

    def test_external_snapshot_feedback_and_version_drift_never_copy_source_data(self):
        source = test_snapshot.SnapshotTests()
        source.setUp()
        self.addCleanup(source.doCleanups)
        items = [test_snapshot.job("base"),test_snapshot.job("board",refs=["base"],shot="S03")]
        def save(mode="production"):
            source.save(test_snapshot.run(items,workflowMode=mode))
        save()
        self.app.external=lambda: self.read_fixture(source.db)
        p=self.app.external()["projects"][0]
        self.where=dict(project=p["id"],episode=p["episodes"][0]["id"],shot="S03")
        stamp=p["jobs"][1]["revisionStamp"]
        original=source.db.read_bytes()
        self.app.change("feedback",dict(self.where,job="board",revisionStamp=stamp,note="回看灯塔",verdict="revise"))
        task=self.open()
        self.assertIn("回看灯塔",task["brief"])
        self.assertNotRegex(task["brief"],"hidden|internal|outputHash|revisionStamp")
        self.write("report",report=dict(task["template"],**ANSWER))
        self.assertEqual(source.db.read_bytes(),original)
        items[0]["outputHash"]="new-hidden-value"
        save()
        self.assertTrue(self.page()["active"]["stale"])
        with self.assertRaises(ValueError):
            self.write("review",decision="accept")
        save("legacy")
        with self.assertRaises(ValueError):
            self.page()
        self.assertNotIn("handoff",call(self.app,"context",self.where))
        save("explore")
        self.assertTrue(self.page()["active"]["stale"])
        self.write("review",decision="withdraw",reason="原片更换")
        data=self.app.change("export",{})
        validate_restore(data)
        self.assertNotRegex(data.decode(),"hidden|internal-|outputHash|revisionStamp.*hidden")

    def test_temporarily_missing_shot_allows_withdrawing_only(self):
        fixture = test_snapshot.SnapshotTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.save(test_snapshot.run([test_snapshot.job("seed",shot="S03")],workflowMode="explore"))
        self.app.external = lambda: self.read_fixture(fixture.db)
        p = self.app.external()["projects"][0]
        self.where = dict(project=p["id"],episode=p["episodes"][0]["id"],shot="S03")
        original = self.open()
        fixture.save(test_snapshot.run([test_snapshot.job("seed",shot="S04")],workflowMode="explore"))
        page = self.page()
        self.assertTrue(page["writeBlock"] and page["active"]["stale"])
        self.assertFalse(page["active"]["canReport"])
        with self.assertRaises(ValueError):
            self.write("report",report=dict(original["template"],**ANSWER))
        self.app.change("handoff_review",dict(self.where,id=original["id"],base=page["base"],
                                              decision="withdraw",reason="原镜头已移除"))
        fixture.save(test_snapshot.run([test_snapshot.job("seed",shot="S03")],workflowMode="explore"))
        self.assertEqual(self.page()["history"][0]["state"],"withdrawn")

    def test_two_writers_record_one_return_and_one_decision(self):
        task=self.open()
        second=Workspace(self.data, live=False)
        def race(action,opts):
            page = self.page()
            sync=Barrier(2)
            def commit(i):
                sync.wait(timeout=4)
                try:
                    (self.app,second)[i].change(action,dict(self.where,base=page["base"],**opts[i]))
                    return True
                except ValueError:
                    return False
            with ThreadPoolExecutor(2) as pool:
                self.assertEqual(sum(pool.map(commit,range(2))),1)
        race("handoff_report",[dict(report=dict(task["template"],**ANSWER))]*2)
        race("handoff_review",[dict(id=task["id"],decision=v,reason="核对位置") for v in ("accept","revise")])
        self.assertEqual(len(self.app.view()["audit"]),3)
        validate_restore(self.app.change("export",{}))

    def test_bad_restored_identity_round_and_decision_are_refused(self):
        task=self.open()
        self.write("report",report=dict(task["template"],**ANSWER))
        payload=self.app.change("export",{})
        validate_restore(payload)
        for field,value in (("stage","wrong"),("project","else"),("episode","E02"),("shot","other"),
                            ("version",9),("id","0"*32),("rounds",[]),("basis",None)):
            state=backup.decode(payload)
            state["projects"][0]["handoffs"][0][field]=value
            with self.subTest(field),self.assertRaises(ValueError):
                validate_restore(backup.encode(state))
        for field,value in (("attempt",True),("decision","accept"),("report",{}),("note","skip"),("path","x")):
            state=backup.decode(payload)
            state["projects"][0]["handoffs"][0]["rounds"][0][field]=value
            with self.subTest(field),self.assertRaises(ValueError):
                validate_restore(backup.encode(state))

    def test_http_cli_restart_and_empty_restore(self):
        flow=test_integration.IntegrationTests()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        with flow.serve():
            first=flow.request("/api/handoff",msg=SHOT)
            registered=flow.call("handoff_open",**SHOT,base=first["base"],**TASK)
            current=flow.request("/api/handoff",msg=SHOT)
            self.assertEqual(current,flow.call("handoff",**SHOT))
            a=current["active"]
            self.assertEqual(registered["id"],a["id"])
            payload=dict(SHOT,base=current["base"],report=dict(a["template"],**ANSWER))
            flow.call("handoff_report",**payload)
            flow.action("handoff_report",payload,status=400)
            ready=flow.request("/api/handoff",msg=SHOT)
            decision=dict(SHOT,id=a["id"],base=ready["base"],decision="accept")
            flow.cli("call","handoff_review","-",ok=False,payload=decision)
        with flow.serve():
            self.assertEqual(flow.request("/api/handoff",msg=SHOT),ready)
            flow.action("handoff_review",decision)
            saved=flow.request("/api/handoff",msg=SHOT)
            self.assertFalse(saved["active"])
            self.assertTrue(saved["history"][0]["accepted"])
        path=flow.root/"local.backup"
        restored=flow.root/"restored"
        flow.cli("export",str(path))
        flow.cli("restore",str(path),str(restored))
        self.assertEqual(flow.call("handoff",restored,**SHOT),saved)
