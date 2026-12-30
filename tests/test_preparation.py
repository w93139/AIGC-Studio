"""Editor-only tests. Synthetic workspaces, no live account or media."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import call
from studio import backup, bindings, directing, model, performance, sequence
from studio.db import Workspace, validate_restore

WHERE = {"project":"demo","episode":"E01"}
SHOT = {**WHERE,"shot":"S03"}


def ref(key,kind="video",role="acting",**attrs):
    return dict(dict(key=key,kind=kind,role=role,owner="邮差",extract="转头",ignore="背景",offset=0),**attrs)


class PreparationTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.w=Workspace(self.root/"work",live=False)

    def add(self,key="演练",role="video_ref",**props):
        self.w.change("job_add",dict(SHOT,key=key,assetType=role,label=key,estimated=0,**props))

    def approve(self,key):
        self.w.change("feedback",dict(SHOT,job=key,verdict="pass",note="片段已核对"))

    def prepare(self,**opts):
        return call(self.w,"prepare",dict(SHOT,**opts))

    def plan(self,**opts):
        return call(self.w,"plan",dict(SHOT,**opts))

    def save(self,**opts):
        report=self.plan(**opts)
        call(self.w,"plan_save",dict(WHERE,base=report["base"],signature=report["signature"],sheet=report["sheet"]))
        return self.plan()

    def test_pace_is_explicit_per_line_and_default_is_compatible(self):
        base=self.plan()
        self.assertEqual(self.plan(patch={"pace":"normal","media":[]})["signature"],base["signature"])
        line=dict(speaker="甲",dialogue="今天我们坐船去看灯塔呢呀呀呀")
        self.assertEqual(14,len(line["dialogue"]))
        for name,expected in (("normal",4),("slow",5),("quick",3.33)):
            cue=dict(line,pace=name)
            self.assertEqual(sequence._timing(dict(cue,id="one"),None,[])["speechSeconds"],expected)
            self.assertEqual(performance.assess(dict(id="one",lines=[cue]))["speechSeconds"],expected)
        self.save(patch=dict(lines=[dict(line,pace="slow")]))
        newer=self.save(patch=dict(lines=[line]))
        self.assertNotIn("pace",newer["sheet"]["rows"][2]["lines"][0])
        diff=call(self.w,"comparison",dict(WHERE,version=1))
        self.assertTrue(diff["singleVariable"])
        self.assertIn("迟缓",diff["rows"][0]["fields"][0]["before"])
        for r in ({"pace":4},{"pace":[]},{"pace":"fast"},{"lines":[dict(line,pace="fast")]},
                  {"lines":[line],"pace":"quick"}):
            with self.subTest(r=r),self.assertRaises(ValueError):
                self.plan(patch=r)

    def test_source_audio_and_reference_footage_are_not_deliveries(self):
        initial=call(self.w,"delivery",WHERE)
        self.add(sourceSeconds=2)
        self.add("甲","audio",sourceSeconds=8)
        self.approve("甲")
        self.approve("演练")
        self.assertEqual(initial,call(self.w,"delivery",WHERE))
        for v in (-1,0,False,86401,"1",float("inf")):
            with self.subTest(v=v),self.assertRaises(ValueError):
                self.add("错",sourceSeconds=v)
        with self.assertRaises(ValueError):
            self.add("错图","image",sourceSeconds=3)

    def test_windows_and_binding_identity(self):
        self.add(sourceSeconds=4)
        self.add("配音","audio")
        voice=ref("配音","audio","voice")
        aim=ref("演练",role="source",start=1,end=5)
        def codes(**patch):
            return {i["code"] for i in self.plan(patch=patch)["issues"]}
        self.assertIn("media_wait",codes(media=[aim]))
        self.approve("演练")
        self.approve("配音")
        self.assertEqual(codes(media=[aim]),set())
        self.assertIn("voice_owner",codes(media=[dict(voice,owner="")]))
        self.assertIn("source_unknown",codes(media=[voice]))
        self.assertIn("voice_check",codes(media=[voice],speaker="海员",dialogue="再见"))
        self.assertIn("source_duration",codes(media=[dict(aim,offset=0.01)]))
        self.assertIn("ref_window",codes(media=[dict(aim,start=3,end=2)]))
        self.assertIn("ref_window",codes(media=[dict(aim,end=None)]))
        self.assertIn("media_usage",codes(media=[dict(aim,extract="")]))
        for invalid in ([aim,aim],[dict(aim,key="port")],[dict(voice,kind="video")],
                        [dict(voice,link="file")],[dict(voice,offset=False)],[ref("missing")]):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                self.plan(patch={"media":invalid})
        for marker in ["@video_3","@音频1","＠图片３","@ audio 4".replace("@ ","@"),"@图 2"]:
            self.assertIn("manual_index",codes(media=[dict(aim,owner=marker)]))

    def test_order_time_roles_and_mixed_prompts_round_trip(self):
        for name,role in (("示范","video_ref"),("声音","audio"),("走位","video_ref")):
            self.add(name,role,sourceSeconds=12)
            self.approve(name)
        sheet=self.plan()["sheet"]
        a,b=sheet["rows"][2:4]
        a["refs"][0].update(start=0,end=1.25,owner="码头")
        a["media"]=[ref("声音","audio","voice"),ref("示范",start=1,end=4,offset=3)]
        b["media"]=[ref("走位"),ref("示范"),ref("声音","audio","voice")]
        saved=self.save(sheet=sheet)
        packet=self.prepare()["packet"]
        self.assertTrue(self.prepare()["mappingValid"])
        self.assertEqual(packet["images"],["port","look","post"])
        self.assertEqual(packet["videos"],["示范","走位"])
        self.assertEqual(packet["audio"],["声音"])
        self.assertIn("@视频2",packet["prompt"])
        self.assertIn("原件从 3 秒起",packet["prompt"])
        self.assertIn("镜内 0–1.25 秒",packet["prompt"])
        self.assertEqual(self.prepare(shot="S01")["packet"]["videos"],[])
        self.assertIn("走位",{j["key"] for j in call(self.w,"context",SHOT)["jobs"]})
        self.assertTrue(any(s["shot"]=="S04" for s in saved["shared"]["示范"]))
        self.assertNotIn("asset_url",json.dumps(saved))
        alt=self.prepare(notation="underscore")
        self.assertIn("@音频_1",alt["packet"]["prompt"])
        self.assertTrue(alt["mappingValid"])
        self.assertTrue(self.prepare(packet=packet)["comparison"]["same"])
        p=self.prepare(packet=alt["packet"])["comparison"]
        self.assertFalse(p["same"])
        self.assertTrue(any("编号格式" in x for x in p["differences"]))
        report=self.prepare(sheet=dict(sheet,goal="image"))
        self.assertEqual(report["packet"]["audio"],[])
        self.assertNotIn("@视频",report["packet"]["prompt"])
        self.assertNotIn("start",report["packet"]["usage"][0])
        changed=deepcopy(sheet)
        changed["rows"][2]["media"].append(ref("走位"))
        changed["rows"][2]["media"].reverse()
        self.save(sheet=changed)
        diff=call(self.w,"comparison",dict(WHERE,version=1))
        self.assertFalse(diff["singleVariable"])
        self.assertIn("走位",diff["rows"][0]["fields"][0]["after"])
        self.assertIn("视频",diff["effects"][0]["after"])
        blob=self.w.change("export",{})
        validate_restore(blob)
        backup.restore(blob,self.root/"fresh")
        reopened=Workspace(self.root/"fresh",live=False)
        self.assertEqual(call(reopened,"prepare",SHOT),self.prepare())


    def test_packet_round_trip_handles_json_numbers_and_rejects_false_approval(self):
        self.add(sourceSeconds=10)
        self.approve("演练")
        self.save(patch=dict(media=[ref("演练", start=1.0, end=4.0, offset=0.0)]))
        packet=self.prepare()["packet"]
        before=self.w.view()
        via_web=json.loads(json.dumps(packet), parse_float=lambda x: int(float(x)) if float(x).is_integer() else float(x))
        self.assertTrue(self.prepare(packet=via_web)["comparison"]["same"])
        self.assertTrue(self.prepare(packet=json.dumps(via_web))["comparison"]["same"])
        for field,changed,phrase in (("project","test","项目"),("episode","E02","剧集"),
                                      ("clip","C01","片段"),("schema",True,"格式"),
                                      ("platformAuthorized",0,"执行边界"),("platformAuthorized",True,"执行边界"),
                                      ("confirmed",True,"本地确认"),("shots",packet["shots"][::-1],"镜号"),
                                      ("version",2,"底稿版本"),("images",packet["images"][::-1],"第 1 项"),
                                      ("audio",["sample"],"音频顺序"),("model","虚构模型","模型"),
                                      ("prompt",packet["prompt"]+" ","正文"),("fromClip",[],"尾帧"),
                                      ("placement",[],"调度"),("selection",{},"选稿"),("basis","更改","依据")):
            with self.subTest(field=field):
                result=self.prepare(packet=dict(packet,**{field:changed}))
                self.assertFalse(result["comparison"]["same"])
                self.assertIn(phrase,result["comparison"]["differences"][0])
                self.assertIs(result["platformAuthorized"],False)
        changed=deepcopy(packet)
        next(u for u in changed["usage"] if "offset" in u)["offset"]=False
        self.assertFalse(self.prepare(packet=changed)["comparison"]["same"])
        changed.pop("model")
        changed["extra"]="不可见的额外信息"
        diff=self.prepare(packet=changed)["comparison"]["differences"]
        self.assertEqual(len(diff),3)
        self.assertNotIn(changed["extra"],str(diff))
        self.assertEqual(before,self.w.view())

    def test_invalid_packet_cannot_be_compared_to_callers_own_draft(self):
        with self.assertRaises(ValueError):
            self.prepare(packet={})
        self.save()
        for opts in (dict(packet='{"extra":1,"extra":2}'),dict(packet=["wrong"]),
                     dict(packet="```json\n{}\n```"),dict(packet="x"*1700001),dict(intent="run"),
                     dict(notation="copy"),dict(shot="S06"),dict(episode="E02"),dict(shot="@unassigned"),
                     dict(version=1),dict(shot=True),dict(model="other"),dict(intent=[]),
                     dict(project="other"),dict(authorization=True),dict(shot="")):
            with self.subTest(keys=list(opts)),self.assertRaises(ValueError):
                self.prepare(**opts)
        packet=self.prepare()["packet"]
        for key,val in (("rechecks",[]),("observedChecks",{}),("sheet",self.plan()["sheet"])):
            with self.subTest(key=key),self.assertRaises(ValueError):
                self.prepare(packet=packet,**{key:val})
        self.save(patch={"camera":"固定"})
        self.assertFalse(self.prepare(packet=packet)["comparison"]["same"])

    def test_audio_window_coverage_unions_takes_without_counting_reference_voices(self):
        for k in ("甲","乙","旁白"):
            self.add(k,"audio",sourceSeconds=10 if k!="旁白" else 0.5)
            self.approve(k)
        self.add(sourceSeconds=10)
        self.approve("演练")
        sheet=self.plan()["sheet"]
        a,b=sheet["rows"][2:4]
        a["media"]=[ref("甲","audio","speech",owner="角色甲",start=0,end=3,offset=5),
                    ref("乙","audio","speech",owner="角色乙",start=2,end=5,offset=2),
                    ref("旁白","audio","voice",owner="旁白"),
                    ref("演练",role="source",start=1,end=4,offset=3)]
        b["media"]=[ref("甲","audio","speech",owner="角色甲",start=1.25,end=2,offset=8)]
        result=self.prepare(sheet=sheet)
        self.assertFalse(result["blockers"])
        self.assertEqual([v["code"] for v in result["notes"]],["mixed_speech"])
        tracks=result["trackMap"]
        self.assertEqual(tracks["coverage"],{"speech":dict(seconds=5.75,gaps=[[5,6.25],[7,8]]),
                                            "source":dict(seconds=3,gaps=[[0,1],[4,8]])})
        self.assertTrue(tracks["rows"][2]["draftOnly"])
        self.assertIsNone(tracks["rows"][2]["sourceOut"])
        self.assertNotIn("source_review",[i["code"] for i in self.plan(sheet=sheet)["issues"]])
        last=tracks["rows"][-1]
        self.assertEqual((last["sourceIn"],last["sourceOut"],last["start"],last["clipIn"],last["index"]),(8,8.75,1.25,6.25,1))
        self.assertIsNone(self.prepare(sheet=sheet,shot="S05")["trackMap"])
        self.assertIsNone(self.prepare(sheet=dict(sheet,goal="image"))["trackMap"])
        b["media"][0]["offset"]=9.9
        bad=self.prepare(sheet=sheet)
        self.assertIs(bad["trackMap"]["rows"][-1]["fits"],False)
        self.assertFalse(bad["complete"])
        b["media"][0]["end"]=None
        self.assertEqual(self.prepare(sheet=sheet)["trackMap"]["unresolved"],["S04"])
        self.assertEqual(self.prepare(sheet=sheet)["trackMap"]["coverage"],{})

    def test_media_aliases_boundaries_and_corrupt_restore(self):
        self.add("录音","audio",sourceSeconds=1.5)
        self.approve("录音")
        cue=dict(speaker="船长（画外）",kind="off",dialogue="到了",start=3,end=4)
        use=ref("录音","audio","speech",owner="画外·船长",start=0,end=1.25,offset=0.25)
        sheet=self.plan(patch=dict(lines=[cue],media=[use]))["sheet"]
        self.assertFalse(self.prepare(sheet=sheet)["blockers"])
        self.assertNotIn("voice_check",{i["code"] for i in self.plan(sheet=sheet)["issues"]})
        self.assertIn("speech_window",{i["code"] for i in self.prepare(sheet=sheet)["notes"]})
        use["role"]="voice"
        self.assertFalse(self.prepare(sheet=self.plan(patch=dict(lines=[cue],media=[use]))["sheet"])["notes"])
        state=backup.decode(self.w.change("export",{}))
        for bad in (dict(kind="video"),dict(assetType="video_ref"),dict(sourceSeconds=True),
                    dict(sourceSeconds=-2),dict(assetType="postcard"),dict(sourceSeconds="1")):
            broken=deepcopy(state)
            broken["projects"][0]["jobs"][-1].update(bad)
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                validate_restore(backup.encode(broken))

    def test_balance_is_a_preview_and_preserves_segment_duration(self):
        sheet=self.plan()["sheet"]
        a,b=sheet["rows"][2:4]
        a["actionSeconds"]=5.2
        before=deepcopy(sheet)
        self.assertIsNone(self.prepare(sheet=sheet)["balance"])
        self.assertEqual(sheet,before)
        b["actionSeconds"]=1.7
        candidate=self.prepare(sheet=sheet)["balance"]
        self.assertEqual((candidate["shot"],candidate["fromShot"],candidate["extra"]),("S03","S04",1))
        self.assertEqual(candidate["fromSeconds"],candidate["floor"])
        self.assertEqual(candidate["seconds"]+candidate["fromSeconds"],a["seconds"]+b["seconds"])
        self.assertEqual(self.plan()["version"],0)
        simulated=deepcopy(sheet)
        for i,k in ((2,"seconds"),(3,"fromSeconds")):
            simulated["rows"][i]["seconds"]=candidate[k]
        after=self.plan(sheet=simulated)
        self.assertNotIn("timing_short",[i["code"] for i in after["issues"]])
        self.assertEqual(after["totalSeconds"],self.plan()["totalSeconds"])
        b["seconds"]=2.99
        self.assertIsNone(self.prepare(sheet=sheet)["balance"])
        b.update(seconds=3,join="separate")
        self.assertIsNone(self.prepare(sheet=sheet)["balance"])
        b.update(join="cut")
        a["lines"]=[dict(speaker="邮差",dialogue="这一句只排了很短的时间",start=0,end=0.2)]
        self.assertIsNone(self.prepare(sheet=sheet)["balance"])
        a.pop("lines")
        a["refs"][0].update(start=1,end=2)
        self.assertIsNone(self.prepare(sheet=sheet)["balance"])
        self.assertIsNone(self.prepare(sheet=dict(sheet,goal="image"))["balance"])

    def test_intent_and_actual_episode_evidence_control_the_next_step(self):
        for intent in ["analysis","adapt","outline","assets","storyboard"]:
            item=self.prepare(intent=intent)
            self.assertEqual(item["route"]["stage"],intent)
            self.assertEqual(item["route"]["action"],"handoff")
            self.assertIs(item["platformAuthorized"],False)
        self.assertEqual(self.prepare(shot="S04")["route"]["action"],"revision")
        self.assertEqual(self.prepare(shot="S05")["route"]["waiting"],["shot-5"])
        self.assertEqual(self.prepare(shot="S05")["route"]["action"],"shot")
        self.assertIn("核对当前样片", self.prepare(shot="S05",intent="review")["route"]["title"])
        self.assertIn("shot-3-v2",self.prepare(intent="review")["route"]["title"])
        self.assertIn("核对当前样片",self.prepare(episode="E02",shot="S06",intent="review")["route"]["title"])
        self.assertEqual(self.prepare()["route"]["action"],"save")
        sheet=self.plan()["sheet"]
        sheet["rows"][2]["refs"]=[]
        self.assertEqual(self.prepare(sheet=sheet,intent="analysis")["route"]["action"],"refs")
        self.assertEqual(self.prepare(sheet=sheet,intent="storyboard")["route"]["action"],"save")

    def test_tail_chain_blocks_only_related_groups(self):
        sheet=self.plan()["sheet"]
        sheet["rows"][0]["action"]=""
        result=self.prepare(sheet=sheet)
        self.assertFalse(result["complete"])
        self.assertEqual(result["route"]["shot"],"S01")
        self.assertEqual(result["route"]["action"],"issue")
        self.assertEqual([s["state"] for s in result["group"]],["missing","upstream","independent"])
        self.assertEqual([s["group"] for s in result["group"]],[1,2,1])
        self.assertEqual(result["upstream"][0]["shot"],"S01")
        self.assertTrue(self.prepare(shot="S05",sheet=sheet)["complete"])
        sheet["rows"][4]["join"]="tail"
        result=self.prepare(shot="S05",sheet=sheet,intent="prompt")
        self.assertTrue(result["upstream"])
        self.assertEqual(result["route"]["shot"],"S01")

    def decision(self, winner, edits=()):
        choice=call(self.w,"selection",WHERE)
        self.w.change("selection_decide",dict(WHERE,signature=choice["signature"],winner=winner,
                                            reason="核对叙事变化",edits=list(edits)))

    def test_confirming_the_plan_does_not_overrule_returned_or_earlier_selection(self):
        self.save()
        self.save(patch=dict(camera="固定正面"))
        self.decision(1)
        self.assertEqual(self.prepare()["route"]["action"],"selection")
        self.decision(None)
        self.assertEqual(self.prepare()["selection"]["state"],"returned")
        v=self.plan()
        self.w.change("plan_confirm",dict(WHERE,signature=v["signature"],base=v["base"]))
        self.assertEqual(self.plan()["stage"],"selection")
        self.assertEqual(call(self.w,"context",SHOT)["direction"]["stage"],"selection")
        self.assertNotIn("selection",self.plan(version=1))
        for intent in ("continue","prompt","revision"):
            result=self.prepare(intent=intent)
            self.assertEqual(result["selection"]["state"],"returned")
            self.assertFalse(result["complete"])
            self.assertEqual(result["route"]["action"],"selection")

    def test_selected_text_revision_does_not_invent_a_production_base(self):
        self.save()
        self.save(patch=dict(camera="固定正面"))
        note=dict(shot="S03",evidence="初稿转头太早",keep="原衣服",fix="延迟回身",priority="must")
        self.decision(2,[note])
        for action in ("plan_confirm","plan_revoke"):
            v=self.plan()
            self.w.change(action,dict(WHERE,signature=v["signature"],base=v["base"],reason="复查样稿"))
            self.assertEqual(self.plan()["selection"]["edits"],[note])
            self.assertNotIn("selection",self.plan(patch={"scale":"新构图"}))
            self.assertEqual(call(self.w,"context",SHOT)["selection"]["edits"],[note])
            self.assertEqual(call(self.w,"context",dict(SHOT,shot="S02"))["selection"]["edits"],[])
        result=self.prepare(intent="revision")
        self.assertFalse(result["packet"]["revisions"])
        self.assertEqual(result["route"]["action"],"handoff")
        self.assertEqual(result["selection"]["edits"],[note])
        self.assertEqual(self.prepare(shot="S02")["selection"]["edits"],[])
        self.save(patch=dict(action="看到光再回头。"))
        after=self.prepare()
        self.assertEqual(after["route"]["action"],"selection")
        self.assertTrue(after["selection"]["review"][0]["changed"])
        self.assertFalse(after["selection"]["edits"])

    def test_open_and_accepted_tasks_are_bound_to_their_original_evidence(self):
        self.save()
        query=dict(SHOT,shot="S02")
        read=lambda:call(self.w,"handoff",query)
        page=read()
        spec=next(i for i in page["stageOptions"] if i["id"]=="storyboard")
        call(self.w,"handoff_open",dict(query,base=page["base"],owner="Codex",stage=spec["id"],
                                        **{k:spec[k] for k in ("goal","criteria","output")}))
        active=self.prepare(shot="S02")
        self.assertEqual(active["route"]["action"],"handoff")
        conflict=self.prepare(shot="S02",intent="adapt")["route"]
        self.assertEqual((conflict["action"],conflict["stage"]),("handoff","storyboard"))
        self.assertIn("改编方案",conflict["reason"])
        self.assertIn("撤回",conflict["reason"])
        page=read()
        result="栏杆的反光逐渐增强。"
        call(self.w,"handoff_report",dict(query,base=page["base"],report=dict(page["active"]["template"],
              result=result,evidence=["已确认"]*len(spec["criteria"]))))
        page=read()
        self.w.change("handoff_review",dict(query,base=page["base"],id=page["active"]["id"],decision="accept"))
        current=self.prepare(shot="S02")
        self.assertEqual(current["accepted"]["state"],"accepted")
        self.assertEqual(current["route"]["action"],"handoff")
        self.assertNotIn(result,json.dumps(current,ensure_ascii=False))
        self.assertFalse(self.prepare()["accepted"])
        sheet=self.plan()["sheet"]
        sheet["rows"][1]["action"]=result
        self.save(sheet=sheet)
        self.assertFalse(self.prepare(shot="S02")["accepted"])
        self.assertTrue(read()["history"][0]["stale"])

    def test_snapshot_rejection_ambiguity_and_local_feedback_must_be_resolved(self):
        sheet=self.plan()["sheet"]
        remote=deepcopy(self.w.view()["projects"][0])
        remote.update(source="qijing",id="qj-synthetic",feedback=[],candidates=[],uses=[])
        for job in remote["jobs"]:
            job.update(revisionStamp="sample"+job["key"],artifactKnown=job["phase"]=="done",progress=job["phase"])
        self.w.external=lambda: dict(projects=[deepcopy(remote)],status="模拟快照")
        query=dict(SHOT,project=remote["id"],shot="S02")
        preview=lambda:self.prepare(project=query["project"],shot=query["shot"])
        plan=call(self.w,"plan",dict(query,sheet=sheet))
        call(self.w,"plan_save",dict(query,sheet=plan["sheet"],base=plan["base"],signature=plan["signature"]))
        plan=call(self.w,"plan",query)
        self.w.change("plan_confirm",dict(query,base=plan["base"],signature=plan["signature"]))
        original=deepcopy(remote)
        v=next(j for j in remote["jobs"] if j["key"]=="shot-2")
        self.assertEqual(preview()["route"]["stage"],"prompt")
        for changes in (dict(decision="reject",usable=False),dict(needsWriteBack=True),
                        dict(progress="saving"),dict(artifactKnown=False),dict(phase="failed")):
            prior=deepcopy(v)
            v.update(changes)
            self.assertEqual(preview()["route"]["action"],"shot",changes)
            v.clear()
            v.update(prior)
        remote["jobs"].append(dict(v,key="other"))
        shot=remote["episodes"][0]["shots"][1]
        shot["jobs"].append("other")
        self.assertEqual(preview()["route"]["action"],"shot")
        shot["jobs"].pop()
        remote["jobs"].pop()
        call(self.w,"feedback",dict(query,job=v["key"],verdict="revise",note="光线太亮",revisionStamp=v["revisionStamp"]))
        self.assertEqual(preview()["route"]["action"],"revision")
        self.assertEqual(remote,original)
