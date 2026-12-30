"""Episode and revision guards, exercised with disposable local and v2 databases."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import call
from studio import backup, drafts, snapshot, techniques
from studio.db import Workspace
from tests import test_snapshot


DEMO = dict(project="demo", episode="E01")


def stamp(plan, **extra):
    return {k:plan[k] for k in ("project", "episode", "base", "signature")} | extra


class PlanGuardTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = Workspace(self.root / "studio", live=False)
        self.fixture_reader = snapshot.read
        for guard in (patch.object(snapshot, "read", side_effect=AssertionError("不能读取真实快照")),
                      patch.object(techniques, "LOCAL", self.root / "absent.json")):
            guard.start()
            self.addCleanup(guard.stop)

    def plan(self, loc=DEMO, **fields):
        return call(self.app, "plan", {**loc, **fields})

    def write(self, action, p, **fields):
        self.app.change(action, stamp(p, **fields))
        return self.plan(dict(project=p["project"], episode=p["episode"]))

    def save(self, p):
        return self.write("plan_save", p, sheet=p["sheet"])

    def test_history_cannot_confirm_or_revoke_an_identical_restored_revision(self):
        first = self.write("plan_confirm", self.save(self.plan()))
        self.save(self.plan(shot="S03", patch={"action":"灯塔熄灭"}))
        restored = self.write("plan_restore", self.plan(version=1), version=1)
        self.assertEqual(restored["signature"], first["signature"])
        self.assertEqual((restored["version"], restored["confirmed"], restored["outdated"]), (3, False, False))
        for action in ("plan_confirm", "plan_revoke"):
            current = self.plan()
            history = self.plan(version=1)
            self.assertEqual(history["sheet"], current["sheet"])
            self.assertEqual(history["base"], current["base"])
            self.assertNotEqual(history["signature"], current["signature"])
            before = self.app.path.read_bytes()
            for preview, fields in ((history, {}), (history, {"version":1}), (current, {"version":1}),
                                    (current, {"version":True}), (history, {"version":3})):
                with self.subTest(action=action, fields=fields), self.assertRaises(ValueError):
                    self.write(action, preview, reason="错误的版本", **fields)
            self.assertEqual(self.app.path.read_bytes(), before)
            next_plan = self.write(action, current, version=3, reason="核对过当前版本")
            self.assertEqual(next_plan["confirmed"], action == "plan_confirm")
        self.assertEqual(self.plan()["state"], "revoked")
        self.assertFalse(self.plan(version=1)["confirmed"])
        # Distinct historical targets with the same content cannot be swapped either.
        self.save(self.plan(shot="S02", patch={"camera":"固定镜头"}))
        with self.assertRaises(ValueError):
            self.write("plan_restore", self.plan(version=1), version=3)
        latest = self.write("plan_restore", self.plan(version=3), version=3)
        self.assertEqual((latest["version"], latest["state"], latest["sheet"]), (5, "draft", first["sheet"]))

    def test_repeated_shot_ids_across_episodes_keep_separate_history_and_decisions(self):
        pid = self.app.change("project_create", dict(title="双集", mode="production", episode="上集"))["id"]
        first = call(self.app, "context", dict(project=pid))["episodes"][0]["id"]
        second = self.app.change("episode_add", dict(project=pid, title="下集"))["id"]
        where = [dict(project=pid, episode=e) for e in (first, second)]
        for loc in where:
            self.app.change("shot_add", dict(**loc, shot="S03", title="靠岸"))
            p = self.plan(loc, shot="S03", patch=dict(scale="中景", camera="固定", seconds=3,
                                                       action="渡轮靠岸", sound="海浪声"))
            self.write("plan_confirm", self.save(p))
            self.save(self.plan(loc, shot="S03", patch=dict(action="渡轮离港")))
        a, b = where
        other = self.plan(b)
        wrong, right = self.plan(a, version=1), self.plan(b, version=1)
        self.assertEqual(wrong["sheet"], right["sheet"])
        self.assertNotEqual(wrong["signature"], right["signature"])
        with self.assertRaises(ValueError):
            self.write("plan_restore", right, version=1, signature=wrong["signature"])
        self.write("plan_restore", wrong, version=1)
        self.assertEqual(self.plan(b), other)
        self.assertFalse(call(self.app, "comparison", dict(**a, version=1))["rows"])
        self.assertTrue(call(self.app, "comparison", dict(**b, version=1))["singleVariable"])

    def test_partial_external_roster_blocks_destructive_operations_until_source_recovers(self):
        source = test_snapshot.SnapshotTests()
        source.setUp()
        self.addCleanup(source.doCleanups)
        jobs = [test_snapshot.job("v"+str(n), shot=f"S{n:02}") for n in (1, 2, 3)]

        def fixture(items):
            source.save(test_snapshot.run(items, workflowMode="explore", episodeId="synthetic"))

        fixture(jobs)
        self.app.external = lambda: self.fixture_reader(source.db)
        project = self.app.external()["projects"][0]
        loc = dict(project=project["id"], episode=project["episodes"][0]["id"])
        sheet = self.plan(loc)["sheet"]
        for row in sheet["rows"]:
            row.update(action=row["id"]+" 手写动作", scale="远景", camera="固定", sound="风声", seconds=2)
        sheet["rows"][1]["lines"] = [dict(speaker="邮差", dialogue="等一等。", kind="on")]
        first = self.save(self.plan(loc, sheet=sheet))
        locked = self.write("plan_confirm", self.save(self.plan(loc, shot="S03", patch={"camera":"缓慢推近"})))
        original = call(self.app, "comparison", dict(**loc, version=1))
        point = drafts.manage(self.app, dict(**loc, op="keep", base=locked["base"], sheet=locked["sheet"], etag=None))
        fixture([jobs[0], jobs[2]])
        before = self.app.path.read_bytes(), source.db.read_bytes()
        partial = self.plan(loc)
        self.assertEqual(partial["missingShots"], ["S02"])
        with self.assertRaisesRegex(ValueError, "暂缺"):
            drafts.manage(self.app, dict(**loc, op="keep", base=partial["base"], sheet=partial["sheet"], etag=point["etag"]))
        held = drafts.manage(self.app, dict(**loc, op="read", etag=point["etag"]))
        self.assertFalse(held["canRestore"])
        self.assertEqual(held["sheet"], locked["sheet"])
        self.assertIn("暂缺", partial["writeBlock"])
        self.assertEqual((partial["confirmed"], partial["stage"]), (False, "complete"))
        self.assertEqual(partial["issues"][0]["code"], "snapshot_missing_shots")
        context = call(self.app, "context", dict(**loc, shot="S03"))["direction"]
        self.assertEqual(context["writeBlock"], partial["writeBlock"])
        self.assertEqual(context["missingShots"], ["S02"])
        edit = dict(shot="S03", patch={"camera":"跟拍"})
        draft = self.plan(loc, **edit)
        for op, preview, args in (("plan_save", draft, dict(sheet=draft["sheet"])), ("plan_patch", draft, edit),
                                  ("plan_confirm", partial, {}), ("plan_restore", self.plan(loc, version=1), {"version":1})):
            with self.subTest(op=op), self.assertRaisesRegex(ValueError, "暂缺"):
                self.write(op, preview, **args)
        self.assertEqual((self.app.path.read_bytes(), source.db.read_bytes()), before)
        self.assertEqual(call(self.app, "comparison", dict(**loc, version=1))["rows"], original["rows"])
        revoked = self.write("plan_revoke", partial, reason="来源正在更新")
        self.assertEqual(revoked["state"], "revoked")
        saved = backup.decode(self.app.change("export", {}))["annotations"][loc["project"]]
        self.assertEqual(saved["plans"][loc["episode"]][-1]["sheet"], locked["sheet"])
        fixture([])
        with self.assertRaisesRegex(ValueError, "暂缺"):
            self.plan(loc)
        fixture(jobs)
        recovered = self.plan(loc)
        self.assertEqual((recovered["writeBlock"], recovered["missingShots"], recovered["state"]), ("", [], "revoked"))
        self.assertEqual(recovered["sheet"], locked["sheet"])
        current = self.save(self.plan(loc, **edit))
        self.assertEqual(current["sheet"]["rows"][1], first["sheet"]["rows"][1])
        restored = self.write("plan_restore", self.plan(loc, version=1), version=1)
        self.assertEqual(restored["sheet"], first["sheet"])
        self.assertEqual((restored["version"], restored["state"]), (4, "draft"))
        self.assertTrue(self.write("plan_confirm", restored)["confirmed"])
