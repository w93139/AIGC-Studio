"""Exercise editorial state transitions with synthetic records only."""
from copy import deepcopy
from unittest import TestCase

from studio import model


S1 = dict(project="demo", episode="E01", shot="S01")
S2 = dict(project="demo", episode="E01", shot="S02")
E2 = dict(project="demo", episode="E02", shot="S06")
OBSERVATION = dict(evidence="v2 的 00:02，人物在灯亮后才抬头。", intent="让灯光引导视线。",
                   keep="固定机位，保留人物站位。", fix="让灯光提前半拍。")


def remote(mode):
    """A snapshot has no mutable local lists until an annotation is made."""
    return dict(id="qj-" + mode, mode=mode, source="qijing", title="同一标题",
                budget=40, spent=7, total=18, reserved=5, available=28,
                episodes=[dict(id="E01", title="第一集", shots=[
                    dict(id="S01", title="第一镜", needs=[], reasons=[], jobs=["shot-1"])])],
                jobs=[dict(key="shot-1", phase="done", review=None, decision=None, revisionStamp="test-1")])


class EditorialTests(TestCase):
    def setUp(self):
        self.data = model.initial()
        self.snap = dict(status="本地测试快照", projects=[
            remote(mode) for mode in ("legacy", "unknown", "explore", "production")])

    def write(self, action, actor="Codex", **params):
        # Match the store's commit boundary. A failed command discards the working copy.
        working = deepcopy(self.data)
        result = model.mutate(working, self.snap, action, params, actor)
        self.data = working
        event = self.data["audit"][-1]
        self.assertEqual((event["action"], event["actor"], event["target"]),
                         (action, actor, result["id"]))
        return result["id"]

    def denied(self, action, **params):
        with self.assertRaises(ValueError):
            self.write(action, **params)

    def view(self):
        return model.present(deepcopy(self.data), deepcopy(self.snap))

    def project(self, pid="demo"):
        return model.find(self.view()["projects"], pid)

    def context(self, location, **params):
        return model.context(self.view(), {**location, **params})

    def nominate(self, kind="success", scope="episode", **params):
        feedback = self.write("feedback", **S1, job="shot-1", note="检查灯光触发的时间差。",
                              verdict="pass" if kind == "success" else "revise", **OBSERVATION)
        fields = dict(project="demo", feedback=feedback, kind=kind, scope=scope,
                      scene="雨夜 · 视线引导", boundary="仅固定机位的夜景。", **params)
        candidate = self.write("nominate", **fields)
        self.denied("nominate", **fields)
        return candidate

    def test_private_versions_restore_and_conflict(self):
        for kind in ("knowledge", "skill"):
            with self.subTest(kind=kind):
                original = next(d for d in self.data["docs"] if d["kind"] == kind)
                key = original["id"]
                text = original["versions"][0]["body"]
                self.write("doc_save", id=key, body="保留主光方向。", base=1)
                self.denied("doc_save", id=key, body="来自旧窗口", base=1)
                self.denied("doc_restore", id=key, n=1, base=1)
                self.denied("doc_restore", id=key, n=30, base=2)
                self.write("doc_restore", id=key, n=1, base=2)
                doc = model.find(self.view()["docs"], key)
                self.assertEqual(doc["source"], original["source"])
                self.assertEqual([(v["n"], v["body"]) for v in doc["versions"]],
                                 [(1, text), (2, "保留主光方向。"), (3, text)])
                private = self.write("doc_save", kind=kind, title="仅我可见", body="仅供测试")
                self.assertEqual(model.find(self.data["docs"], private)["kind"], kind)
                self.assertNotIn("仅供测试", str(model.initial()["docs"]))
        self.assertEqual(len(self.data["audit"]), 6)

    def test_local_budget_versions_and_exact_upstream(self):
        p = self.project()
        self.assertEqual((p["spent"], p["reserved"], p["available"], p["total"]), (180, 32, 288, None))
        self.denied("feedback", project="demo", episode="E01", shot="S05", job="shot-5",
                    verdict="pass", note="不能审核未完成的版本")
        self.denied("feedback", **S1, job="shot-2", verdict="pass", note="镜号不匹配")
        self.write("feedback", **S1, job="port", verdict="revise", note="雾层遮住了灯塔。")
        self.assertFalse(any(j["usable"] for j in self.context(S2)["jobs"] if j["key"] != "look"))
        self.assertIn("需返修", str(self.context(S2)["shot"]["reasons"]))
        self.write("job_add", **S1, key="port-2", label="港口修订", assetType="scene",
                   model="GPT Image 2.5", estimated=3.25, revisionOf="port")
        self.write("feedback", **S1, job="port-2", verdict="pass", note="灯塔可见。")
        jobs = {j["key"]: j for j in self.project()["jobs"]}
        self.assertFalse(jobs["port"]["active"])
        self.assertTrue(jobs["port-2"]["usable"])
        self.assertEqual(jobs["port-2"]["revisionOf"], "port")
        self.assertFalse(jobs["board-1"]["usable"])  # Old references never silently switch.
        self.assertEqual(jobs["board-1"]["refs"], ["port"])
        self.assertEqual(self.context(S1)["costs"]["available"], 284.75)
        for update in (dict(key="port-2"), dict(refs=["absent"]), dict(refs=["port", "port"]),
                       dict(revisionOf="shot-2"), dict(revisionOf="board-1"),
                       dict(revisionOf="port-2", refs=["port-2"])):
            fields = dict(**S1, key="invalid", label="不应保存", assetType="scene")
            self.denied("job_add", **(fields | update))
        self.write("job_add", **S2, key="unknown", label="费用待核实", assetType="video", refs=["board-2"])
        p = self.project()
        self.assertIsNone(p["spent"])
        self.assertIsNone(p["available"])
        self.assertEqual(p["reserved"], 32)

    def test_episode_and_project_identity(self):
        self.denied("project_create", title="旧版", mode="legacy", episode="第一集")
        for budget in (True, -1, float("inf"), "20"):
            self.denied("project_create", title="错误预算", mode="explore", episode="第一集", budget=budget)
        pid = self.write("project_create", mode="explore", title="雾港来信", episode="第一集")
        first = self.project(pid)["episodes"][0]["id"]
        second = self.write("episode_add", project=pid, title="第二集")
        self.denied("episode_add", project=pid, title="第一集")
        for episode in (first, second):
            loc = dict(project=pid, episode=episode, shot="S01")
            self.write("shot_add", **loc, title=episode)
            self.denied("shot_add", **loc, title="重复镜号")
            self.assertEqual(self.context(loc)["shot"]["title"], episode)
            self.denied("job_add", **loc, key="unrelated", assetType="image", label="引用其他项目", refs=["port"])
        self.assertEqual(self.project(pid)["mode"], "explore")
        self.assertIsNone(self.project(pid)["available"])
        self.assertEqual(self.project()["mode"], "production")

    def test_snapshot_structure_and_annotations_stay_separate(self):
        original = deepcopy(self.snap)
        for mode in ("legacy", "unknown", "production", "explore"):
            pid = "qj-" + mode
            loc = S1 | {"project": pid}
            self.denied("episode_add", project=pid, title="第二集")
            self.denied("shot_add", project=pid, episode="E01", shot="S02", title="新镜")
            self.denied("job_add", **loc, key="private", assetType="scene", label="新版本")
            params = dict(**loc, job="shot-1", note=mode, verdict="pass", revisionStamp="test-1")
            if mode in ("legacy", "unknown"):
                self.assertTrue(self.context(loc)["readonly"])
                self.denied("feedback", **params)
                self.denied("memory", project=pid, title="意见", body="仅供查阅")
                self.assertNotIn(pid, self.data["annotations"])
            else:
                self.write("feedback", **params)
                c = self.context(loc)
                self.assertEqual([r["note"] for r in c["reviews"]], [mode])
                self.assertIsNone(c["jobs"][0]["review"])
                self.assertIsNone(c["jobs"][0]["decision"])
                self.assertEqual(c["costs"]["total"], 18)
                self.assertNotIn("jobs", self.data["annotations"][pid])
        self.assertEqual(self.snap, original)
        self.assertEqual(self.context(S1)["reviews"], [])
        self.snap["projects"].clear()
        self.denied("memory", project="qj-production", title="快照已离线", body="不能修改")

    def test_external_feedback_requires_current_mode_and_an_identifiable_output(self):
        p = model.find(self.snap["projects"], "qj-explore")
        params = dict(**(S1 | {"project": p["id"]}), job="shot-1", note="保留取景",
                      verdict="pass", revisionStamp="test-1")
        item = p["jobs"][0]
        item.update(artifactKnown=False, usable=False)
        self.denied("feedback", **params)
        self.assertNotIn(p["id"], self.data["annotations"])
        item["artifactKnown"] = True
        self.denied("feedback", **params, workflowMode="production")
        self.assertNotIn(p["id"], self.data["annotations"])
        self.write("feedback", **params, workflowMode="explore")
        self.write("feedback", **params)
        notes = self.data["annotations"][p["id"]]["feedback"]
        self.assertEqual([note["workflowMode"] for note in notes], ["explore", "explore"])
        self.assertNotIn("artifactKnown", notes[0])

    def test_success_approval_episode_scope_reuse_and_revocation(self):
        cid = self.nominate()
        action = dict(project="demo", candidate=cid, state="approved")
        self.assertEqual(self.context(S1)["experience"], [])
        self.denied("decide", **action)
        self.denied("reuse", **S2, candidate=cid)
        self.write("decide", actor="导演", **action)
        self.denied("decide", actor="导演", **action)
        p = self.project()
        self.assertEqual(model.reuse_results(p, "", "雨夜"), [])
        self.assertEqual(model.reuse_results(p, "E01", "晴天"), [])
        self.assertEqual(self.context(E2, scene="雨夜")["experience"], [])
        self.assertEqual(self.context(S1 | {"project": "qj-explore"})["experience"], [])
        self.denied("reuse", **E2, candidate=cid)
        self.denied("reuse", **(S1 | {"project": "qj-production"}), candidate=cid)
        match, = self.context(S2, scene="视线")["experience"]
        self.assertEqual((match["id"], match["kind"], match["record"]["job"]), (cid, "success", "shot-1"))
        for key, value in OBSERVATION.items():
            self.assertEqual(match["record"][key], value)
        self.assertEqual(match["boundary"], "仅固定机位的夜景。")
        self.write("reuse", **S2, candidate=cid, note="检查亮灯后的反应")
        self.denied("decide", actor="导演", project="demo", candidate=cid, state="revoked")
        self.write("decide", actor="导演", project="demo", candidate=cid, state="revoked", reason="拍摄条件变化")
        self.assertEqual(self.context(S2)["experience"], [])
        self.denied("reuse", **S2, candidate=cid)
        self.denied("decide", actor="导演", **action)
        p = self.project()
        self.assertEqual([(u["candidate"], u["shot"]) for u in p["uses"]], [(cid, "S02")])
        self.assertEqual([h["state"] for h in model.find(p["candidates"], cid)["history"]], ["approved", "revoked"])

    def test_error_rejection_requires_reason_and_reproposal_starts_pending(self):
        cid = self.nominate(kind="error", scope="project")
        f = model.find(self.project()["candidates"], cid)["feedback"]
        args = dict(actor="导演", project="demo", candidate=cid)
        self.denied("decide", **args, state="rejected")
        self.write("decide", **args, state="rejected", reason="范围过宽")
        self.denied("decide", **args, state="approved")
        fields = dict(project="demo", feedback=f, scene="雨夜", kind="error", boundary="仅无对白的固定镜头")
        self.denied("nominate", **fields, scope="global")
        other = self.write("nominate", **fields, scope="project")
        self.assertNotEqual(other, cid)
        self.assertEqual(self.context(E2)["experience"], [])
        self.write("decide", actor="导演", project="demo", candidate=other, state="approved")
        hit, = self.context(E2, scene="雨夜")["experience"]
        self.assertEqual((hit["id"], hit["kind"], hit["scope"]), (other, "error", "project"))
        self.assertEqual(self.context(S1 | {"project": "qj-production"})["experience"], [])
        self.assertEqual(model.find(self.project()["candidates"], cid)["history"][0]["reason"], "范围过宽")

    def test_supplement_missing_evidence_without_changing_original_feedback(self):
        feedback = self.write("feedback", **S1, job="shot-1", verdict="pass", note="节奏合适。")
        args = dict(project="demo", feedback=feedback, scene="灯光", boundary="只适合夜景", scope="project", kind="success")
        self.denied("nominate", **args)
        cid = self.write("nominate", **args, **OBSERVATION)
        self.write("decide", actor="导演", project="demo", candidate=cid, state="approved")
        match, = self.context(E2)["experience"]
        self.assertEqual(match["supplement"], OBSERVATION)
        self.assertEqual(model.find(self.project()["feedback"], feedback)["evidence"], "")

    def test_preferences_memory_and_manual_experiment_are_project_specific(self):
        before = self.project("qj-production")["prefs"]
        self.assertEqual(before, {"video": "HappyWan", "image": "GPT Image 2.5", "executor": "Codex"})
        prefs = dict(video="Seedance 2.5", image="GPT Image 2.6", executor="Mira")
        self.denied("prefs", project="demo", **(prefs | {"executor": "unsupported"}))
        self.write("prefs", project="demo", **prefs)
        self.write("memory", project="demo", title="时间", body="第二天傍晚")
        self.denied("experiment", project="demo", title="节奏", a="早半拍", b="晚半拍")
        self.write("experiment", project="demo", title="节奏", a="早半拍", b="晚半拍", result="早半拍更清楚")
        c = self.context(S1)
        self.assertEqual(c["prefs"], prefs)
        self.assertEqual(c["memories"][0]["body"], "第二天傍晚")
        self.assertEqual(c["experiments"][0]["result"], "早半拍更清楚")
        other = self.context(S1 | {"project": "qj-production"})
        self.assertEqual((other["prefs"], other["memories"], other["experiments"]), (before, [], []))
        self.assertEqual([a["action"] for a in self.view()["audit"]], ["experiment", "memory", "prefs"])

    def test_local_choice_requires_human_and_recheck(self):
        params=dict(project='demo',job='port',choice='approve',reason='选用本版')
        self.denied('choice',**params)
        self.denied('choice',actor='导演',**(params | {'job':'shot-3-v2'}))
        self.denied('choice',actor='导演',**(params | {'project':'qj-production','job':'shot-1'}))
        self.write('choice',actor='导演',**params)
        selected=model.find(self.project()['jobs'],'port','key')
        self.assertIsNone(selected['decision'])
        self.assertEqual(selected['localChoice'],'approve')
        self.write('feedback',**S1,job='port',note='光线变化，重新核对',verdict='pass')
        checked=model.find(self.project()['jobs'],'port','key')
        self.assertIsNone(checked['localChoice'])
        self.assertEqual(checked['choices'][-1]['choice'],'reset')
        self.write('choice',actor='导演',**(params | {'choice':'reject'}))
        self.assertFalse(model.find(self.project()['jobs'],'board-2','key')['usable'])

    def test_local_approval_rechecks_direct_and_transitive_refs_but_allows_reconsideration(self):
        def choose(key, choice):
            self.write("choice", actor="导演", project="demo", job=key, choice=choice, reason="核对本版")

        def blocked(key):
            before = deepcopy(self.data)
            with self.assertRaisesRegex(ValueError, "上游"):
                choose(key, "approve")
            self.assertEqual(before, self.data)

        choose("port", "reject")
        blocked("board-1")
        blocked("shot-1")
        choose("shot-1", "reject")
        blocked("shot-1")
        choose("port", "approve")
        choose("shot-1", "approve")
        clip = model.find(self.project()["jobs"], "shot-1", "key")
        self.assertEqual([x["choice"] for x in clip["choices"]], ["reject", "approve"])
        self.assertTrue(clip["usable"])
        self.write("job_add", **S1, key="port-new", label="场景修改", assetType="scene", revisionOf="port")
        self.write("feedback", **S1, job="port-new", verdict="pass", note="已核对新版")
        choose("shot-1", "reject")
        blocked("board-1")
        blocked("shot-1")
        for j in model.find(self.data["projects"], "demo")["jobs"]:
            self.assertNotIn("usable", j)
            self.assertNotIn("reasons", j)

    def test_active_revision_dependencies_and_transitive_context(self):
        pid=self.write('project_create',mode='production',title='雨夜',episode='甲')
        eid=self.project(pid)['episodes'][0]['id']
        x=dict(project=pid,episode=eid,shot='一')
        y=x | {'shot':'二'}
        for loc in (x,y):self.write('shot_add',**loc,title='海岸')
        for key in ['old','new']:
            self.write('job_add',**x,key=key,assetType='scene',label='场景')
        params=dict(**y,assetType='storyboard',label='分镜')
        self.write('job_add',**params,key='board',refs=['old'])
        self.write('job_add',**params,key='corrected',refs=['new'],revisionOf='board')
        self.denied('job_add',**params,key='again',refs=['old'],revisionOf='board')
        self.assertEqual(self.context(y)['shot']['needs'],['new'])
        self.assertEqual({j['key'] for j in self.context(y)['jobs']},{'new','old','board','corrected'})
