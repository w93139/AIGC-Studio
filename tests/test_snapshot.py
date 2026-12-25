"""Synthetic v2 fixtures and an optional, strictly read-only local cross-check."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from studio import snapshot


def job(key, *, refs=(), phase="done", asset=None, asset_id=None, shot=None, **extra):
    return {
        "key": key, "kind": "image", "nodeId": "internal-" + key, "refs": ["internal-" + k for k in refs],
        "phase": phase, "assetId": asset_id, "assetType": asset, "shotId": shot,
        "review": {"decision": "pass", "reviewId": "internal-review", "notes": "hidden-notes"},
        "userDecision": {"decision": "approve", "reviewId": "internal-review",
                         "outputHash": "internal-hash", "userQuote": "hidden-quote"},
        "outputHash": "internal-hash", "estimated": 5, "reserve": 6,
        "spec": {"model": "GPT-Image-2.5 Flare", "prompt": "hidden-prompt"},
        **extra,
    }


def run(jobs, **extra):
    return {"id": "hidden-identity", "title": "试验", "state": "open", "budget": 100, "initial": 9,
            "usage": {"totalCredits": 11}, "jobs": jobs, **extra}


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "本地 ?#%.sqlite"

    def save(self, *runs):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, seq INTEGER NOT NULL, data TEXT NOT NULL)")
            db.execute("DELETE FROM runs")
            for i, item in enumerate(runs):
                db.execute("INSERT INTO runs VALUES (?,?,?)", (item["id"], i, json.dumps(item)))

    def project(self, src):
        self.save(src)
        return snapshot.read(self.db)["projects"][0]

    def test_no_write_and_no_sensitive_columns(self):
        items = [job("base", label="https://hidden.example.net/1"),
                 job("cut", refs=["base", "hidden-node"], payment={"authorization": "hidden-payment"},
                     task="hidden-task", notice="hidden-error", signature="hidden-signature")]
        self.save(run(items, owner="hidden-owner", url="hidden-url", title="user@hidden.test"))
        self.db.chmod(0o400)
        before = (self.db.stat().st_mtime_ns, self.db.read_bytes())
        with patch.object(sqlite3, "connect", wraps=sqlite3.connect) as connect:
            result = snapshot.read(self.db)
            self.assertTrue(connect.call_args.kwargs["uri"])
            self.assertTrue(connect.call_args.args[0].endswith("?mode=ro&immutable=1"))
        self.assertEqual(before, (self.db.stat().st_mtime_ns, self.db.read_bytes()))
        self.assertEqual(list(self.db.parent.iterdir()), [self.db])
        self.assertNotRegex(json.dumps(result), r"hidden|internal|nodeId|outputHash|authorization|payment")
        project = result["projects"][0]
        self.assertEqual(project["mode"], "legacy")
        self.assertEqual(project["episodes"][0]["shots"][0]["title"], "未标镜号")
        self.assertEqual(project["jobs"][1]["refs"], ["base", "（未匹配引用）"])
        self.assertFalse(project["jobs"][1]["usable"])
        self.assertEqual(project["id"], snapshot.read(self.db)["projects"][0]["id"])

    def test_budget_usage_matches_v2(self):
        items = [job("A", estimated=8, otherReserve=200), job("B", phase="pending", reserve=7.12345),
                 job("C", phase="failed", reserve=3), job("D", phase="retired", reserve=9),
                 job("E", phase="unknown", reserve=4), job("F", phase="planned", reserve=15)]
        p = self.project(run(items, workflowMode="explore"))
        self.assertEqual((p["spent"], p["reserved"], p["available"], p["total"], p["sinceOpen"]),
                         (8, 29.1234, 62.8766, 11, 2))
        self.assertEqual(self.project(run([job("tie", estimated=3.03125)]))["spent"], 3.0313)
        self.assertEqual(p["mode"], "explore")
        p = self.project(run(items, usage={"totalCredits": 45}))
        self.assertEqual(p["spent"], 36)
        p = self.project(run([job("none", estimated=None), job("x", phase="pending", reserve=None)],
                             workflowMode="future", budget=False))
        self.assertEqual(p["mode"], "unknown")
        for k in ("spent", "reserved", "available", "budget"):
            self.assertIsNone(p[k])
        self.assertIsNone(self.project(run(items, initial=None))["spent"])

    def test_version_and_reference_order(self):
        old = job("old", review={"decision": "revise"}, userDecision={"decision": "reject"})
        new = job("new", revisionOf="old")
        jobs = [old, new, job("cut", refs=["new", "old"]), job("end", refs=["cut"])]
        rows = self.project(run(jobs))["jobs"]
        self.assertEqual([r["usable"] for r in rows], [False, True, False, False])
        self.assertFalse(rows[0]["active"])
        self.assertEqual(rows[1]["revisionOf"], "old")
        self.assertEqual(rows[2]["refs"], ["new", "old"])
        self.assertIn("上游 cut 未就绪", rows[3]["reasons"])
        cycle = self.project(run([job("a", refs=["b"]), job("b", refs=["a"])]))
        self.assertFalse(any(j["usable"] for j in cycle["jobs"]))

    def test_formal_plan_gates_and_transitive_links(self):
        plan = {"pilotShot": "S1", "assets": [{"id": "coat", "type": "character", "faceId": "person"}],
                "shots": [{"id": s, "needs": ["coat"]} for s in ("S1", "S2")]}
        items = [job("face", asset="face", asset_id="person"),
                 job("look", asset="character", asset_id="coat", refs=["face"]),
                 job("views", asset="turnaround", asset_id="coat", refs=["look"]),
                 job("board", asset="storyboard", shot="S1", refs=["views"]),
                 job("sample", kind="video", shot="S1", refs=["board"]),
                 job("wrong", asset="storyboard", shot="S2", refs=["look"])]
        data = run(items, plan=plan, workflowMode="production")
        p = self.project(data)
        s1, s2 = p["episodes"][0]["shots"]
        self.assertEqual(s1["jobs"], ["face", "look", "views", "board", "sample"])
        self.assertEqual(s1["reasons"], [])
        self.assertFalse(p["jobs"][-1]["usable"])
        self.assertIn("本镜分镜尚未就绪", s2["reasons"])
        items[0]["userDecision"]["reviewId"] = "obsolete"
        p = self.project(data)
        self.assertFalse(any(j["usable"] for j in p["jobs"]))
        self.assertIn("样片 S1 待审核或选版", p["episodes"][0]["shots"][1]["reasons"])

    def test_absent_changing_invalid_or_busy_database(self):
        self.assertEqual(snapshot.read(self.db)["projects"], [])
        self.assertFalse(self.db.exists())
        self.db.write_bytes(b"broken")
        self.assertEqual(snapshot.read(self.db)["projects"], [])
        self.db.unlink()
        self.save(run([]), run([], id="second"), run([job("a"), job("a")], id="invalid"))
        result = snapshot.read(self.db)
        self.assertEqual(len(result["projects"]), 2)
        self.assertIn("跳过 1", result["status"])
        self.assertNotEqual(result["projects"][0]["id"], result["projects"][1]["id"])
        with patch.object(snapshot, "_stamp", side_effect=["before", "after"]):
            self.assertEqual(snapshot.read(self.db)["projects"], [])
        for ext in ("-journal", "-wal", "-shm"):
            sidecar = Path(str(self.db) + ext)
            sidecar.touch()
            with patch.object(sqlite3, "connect") as connect:
                self.assertEqual(snapshot.read(self.db)["projects"], [])
                connect.assert_not_called()
            sidecar.unlink()

    def test_live_read_only_if_available(self):
        path = snapshot.DEFAULT_DB
        if not path.is_file() or any(Path(str(path) + suffix).exists() for suffix in ("-journal", "-wal", "-shm")):
            self.skipTest("没有静态本机快照")
        def stamp():
            return (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).digest(),
                    set(p.name for p in path.parent.iterdir()))
        before = stamp()
        result = snapshot.read()
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            rows = [json.loads(s) for (s,) in db.execute("SELECT data FROM runs ORDER BY seq DESC")]
        self.assertEqual(len(rows), len(result["projects"]))
        for project, src in zip(result["projects"], rows):
            jobs = src["jobs"]
            self.assertEqual(project["mode"], src.get("workflowMode", "legacy"))
            self.assertEqual([j["phase"] for j in project["jobs"]], [j["phase"] for j in jobs])
            self.assertEqual([len(j["refs"]) for j in project["jobs"]], [len(j["refs"]) for j in jobs])
            held = sum(j["reserve"] for j in jobs if j["phase"] not in ("done", "retired"))
            used = max(0, src["usage"]["totalCredits"] - src["initial"],
                       sum(j["estimated"] for j in jobs if j["phase"] == "done"))
            self.assertEqual((project["spent"], project["reserved"]), (round(used, 4), round(held, 4)))
        self.assertEqual(before, stamp())


if __name__ == "__main__":
    unittest.main()
