"""Synthetic v2 fixtures and an optional, strictly read-only local cross-check."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from studio import delivery, snapshot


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

    def test_quoted_secrets_and_absolute_paths_are_not_display_names(self):
        for text in ('{"api_key": "hidden"}', "{'access-key' : 'hidden'}", '“令牌”：hidden',
                     '配置 {"token":"hidden"}', '{"client_secret":"hidden"}', "'password'=hidden", '“账号” ：hidden',
                     "~/Library/hidden", "素材：/private/var/folders/hidden", "路径 '/tmp/hidden'",
                     "/var/folders/hidden", '文件 "/private/tmp/hidden"'):
            with self.subTest(text=text):
                project = self.project(run([job("cut", label=text)], title=text))
                self.assertEqual((project["title"], project["jobs"][0]["label"]), ("已隐藏", "已隐藏"))
                self.assertNotIn("hidden", json.dumps(project))
        for text in ("雾港来信 · S03", "《口令》：第二幕", "灯塔 / 海岸", "Token 与画幅", "The Secret: A Letter",
                     "references/private/var/shot.md:7-12", "example/tmp/shot.md:3", "人物/灯塔.md:7"):
            with self.subTest(text=text):
                self.assertIsNone(snapshot.SENSITIVE.search(text))
                project = self.project(run([job("cut", label=text)], title=text))
                self.assertEqual((project["title"], project["jobs"][0]["label"]), (text, text))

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

    def test_progress_receipts_charge_and_keep_unsaved_assets_blocked(self):
        items = [
            job("finished", phase="saving", settlement={"phase": "done"}, estimated=11,
                checkedAt="2026-12-30T01:22:33Z"),
            job("failed", phase="saving", settlement={"phase": "failed"}, estimated=7),
            job("charged", phase="failed", settlement={"phase": "failed"}, chargedCancellation=True, estimated=13),
            job("upscale", phase="failed", sourceHash="hidden-source", settlement={"phase": "failed"},
                estimated=16, upscaleEstimate=4),
            job("old", phase="failed", reserve=17, estimated=10),
            job("downstream", refs=["finished"], estimated=3)]
        p = self.project(run(items, lastChecked="2026-12-30T01:22:33Z", workflowMode="explore"))
        self.assertEqual((p["spent"], p["reserved"], p["available"], p["settled"]), (39, 17, 44, 39))
        self.assertEqual(p["costSource"], "snapshot")
        self.assertEqual(p["lastChecked"], p["jobs"][0]["checkedAt"])
        self.assertEqual([j["progress"] for j in p["jobs"]], ["done", "failed", "failed", "failed", "failed", "done"])
        self.assertEqual([j["reserve"] for j in p["jobs"]], [0, 0, 0, 0, 17, 0])
        self.assertEqual([j["needsWriteBack"] for j in p["jobs"]], [True, True, False, False, False, False])
        self.assertEqual(p["jobs"][0]["phase"], "saving")
        self.assertFalse(any(j["usable"] for j in p["jobs"]))
        self.assertIn("等待画布回填", p["jobs"][0]["reasons"][0])
        self.assertNotIn("hidden", json.dumps(p))

    def test_failed_revision_does_not_displace_parent_and_invalid_settlement_stays_unknown(self):
        p = self.project(run([job("v1"), job("v2", phase="saving", revisionOf="v1",
                                              settlement={"phase": "failed"})]))
        self.assertTrue(p["jobs"][0]["active"])
        for receipt in ({"phase": "failed"}, {}, {"phase": "future"}, "bad"):
            p = self.project(run([job("mismatch", settlement=receipt)]))
            self.assertEqual(p["costSource"], "unknown")
            self.assertIsNone(p["spent"])
            self.assertIsNone(p["reserved"])
            self.assertIsNone(p["available"])
            self.assertFalse(p["jobs"][0]["usable"])

    def test_non_default_sources_never_launch_connector(self):
        with patch("studio.connector.discover", side_effect=AssertionError("custom paths stay offline")):
            self.save(run([job("private")]))
            self.assertEqual(snapshot.read(self.db)["connector"]["status"], "offline")
            self.assertEqual(snapshot.read(self.db.parent / "absent")["connector"]["status"], "offline")

    def test_projection_leaves_all_work_and_personal_identifiers_in_python(self):
        src = run([job("hidden-version", phase="saving", settlement={"phase": "done", "notes": "hidden"},
                       sourceHash="hidden-hash", revisionOf="hidden-prior", shotId="hidden-shot",
                       checkedAt="hidden-date", spec={"model": "hidden-choice"})],
                  owner="hidden-user", account="hidden-label", task="hidden-task", url="hidden-url")
        data = snapshot._projection(src, "legacy", 1)
        self.assertNotRegex(json.dumps(data), r"hidden|internal|nodeId|review|prompt|payment|approval|url")
        self.assertEqual(data["id"], "p1")
        self.assertEqual(data["jobs"][0]["key"], "v0")
        self.assertEqual(data["jobs"][0]["sourceHash"], "present")

    def test_serialized_probe_input_contains_only_temporary_ids_numbers_and_fixed_states(self):
        self.save(run([
            job("hidden-base", phase="failed", sourceHash="hidden-hash", upscaleEstimate=2,
                settlement={"phase": "failed", "notes": "hidden"}, chargedCancellation=True,
                checkedAt="2026-12-29T08:30:00Z", spec={"model": "hidden-choice", "prompt": "hidden-prompt"}),
            job("hidden-cut", phase="hidden-phase", refs=["hidden-base"], shot="hidden-shot",
                payment={"authorization": "hidden-payment"}, url="hidden-url", task="hidden-task")],
            workflowMode="hidden-mode", title="hidden-title", owner="hidden-user", episodeId="hidden-episode",
            account="hidden-label", usage={"totalCredits": 11, "raw": "hidden-bill"}))
        expected = [{"id": "p0", "workflowMode": "unknown", "initial": 9, "budget": 100,
                     "usage": {"totalCredits": 11}, "jobs": [
                         {"key": "v0", "phase": "failed", "reserve": 6, "estimated": 5, "sourceHash": "present",
                          "settlement": {"phase": "failed"}, "upscaleEstimate": 2, "chargedCancellation": True},
                         {"key": "v1", "phase": "unknown", "reserve": 6, "estimated": 5}]}]
        with patch.object(snapshot, "DEFAULT_DB", self.db), patch.object(snapshot.connector, "_cache", {}), \
                patch.object(snapshot.connector, "_installed", return_value=("fake",)), \
                patch.object(snapshot.connector, "_probe", return_value=(snapshot.connector.offline(), [])) as probe:
            snapshot.read()
        probe.assert_called_once()
        _, payload, rows = probe.call_args.args
        self.assertEqual(rows, expected)
        self.assertEqual(json.loads(payload), expected)
        self.assertNotIn(b"hidden", payload)

    def test_native_cost_preference_and_denied_downgrade(self):
        p, row = snapshot._project("hidden-identity", run([job("A", kind="video")]))
        report = snapshot.connector._report("ready", "ok")
        report["models"]["video"].append("Synthetic 3")
        with patch("studio.connector.discover", return_value=(report, [[7, 12]])):
            result = snapshot._link([row], [p], [(p["jobs"][0], snapshot._digest("Synthetic 3"))])
        self.assertEqual(result["costs"], {"checked": 1, "adjusted": 1, "matches": 0})
        self.assertEqual((p["spent"], p["reserved"], p["available"], p["costSource"]), (7, 12, 81, "mcp"))
        self.assertTrue(p["costMismatch"])
        self.assertEqual(p["jobs"][0]["model"], "Synthetic 3")
        for total, expected in [(11, "snapshot"), (None, "unknown")]:
            p, row = snapshot._project("hidden-identity", run([job("A")], usage={"totalCredits": total}))
            report = snapshot.connector._report("ready", "ok")
            with patch("studio.connector.discover", return_value=(report, [[1, 0]])):
                snapshot._link([row], [p], [])
            self.assertEqual(p["costSource"], expected)
            self.assertEqual(p["spent"], 5 if total else None)

    def test_native_costs_cannot_erase_charges_or_holds_on_individual_projects(self):
        source = run([job("paid", estimated=8), job("waiting", phase="pending", reserve=11)],
                     initial=4, usage={"totalCredits": 6})
        charges = [[2, 0], [2, 11], [8, 0], [20, 10], [8, 11], [9, 12]]
        projects, rows = zip(*(snapshot._project("hidden-identity", source, i) for i in range(len(charges))))
        report = snapshot.connector._report("ready", "ok")
        with patch("studio.connector.discover", return_value=(report, charges)):
            result = snapshot._link(rows, projects, [])
        self.assertEqual(result["status"], "limited")
        self.assertIn("未结预留", result["message"])
        self.assertEqual(result["costs"], {"checked": 6, "adjusted": 1, "matches": 1})
        self.assertEqual([(p["spent"], p["reserved"], p["available"], p["costSource"], p["costMismatch"])
                          for p in projects], [(8, 11, 81, "snapshot", False)] * 4 +
                         [(8, 11, 81, "mcp", False), (9, 12, 79, "mcp", True)])

    def test_native_low_costs_survive_receipts_refunds_and_rounding(self):
        cases = [
            ([job("free", source="upload", estimated=0, reserve=0), job("unused", phase="retired"),
              job("released", phase="failed", settlement={"phase": "failed"})], [0, 0]),
            ([job("legacy-failure", phase="failed", reserve=3), job("unresolved", phase="unknown", reserve=1)],
             [0, 4]),
            ([job("waiting", phase="saving", settlement={"phase": "done"}, estimated=1),
              job("cancelled", phase="failed", settlement={"phase": "failed"}, chargedCancellation=True, estimated=2),
              job("source", phase="failed", settlement={"phase": "failed"}, sourceHash="hidden",
                  estimated=7, upscaleEstimate=6)], [4, 0]),
            ([job("one", estimated=0.1), job("two", estimated=0.2), job("three", phase="planned", reserve=0.1),
              job("four", phase="pending", reserve=0.2)], [0.3, 0.3]),
        ]
        for jobs, charge in cases:
            with self.subTest(charge=charge):
                item = run(jobs, initial=11, usage={"totalCredits": 2})
                p, row = snapshot._project("hidden-identity", item)
                report = snapshot.connector._report("ready", "ok")
                with patch("studio.connector.discover", return_value=(report, [charge])):
                    result = snapshot._link([row], [p], [])
                self.assertEqual((result["status"], result["costs"]["matches"]), ("ready", 1))
                self.assertEqual((p["costSource"], p["costMismatch"]), ("mcp", False))
                self.assertEqual([p["spent"], p["reserved"]], charge)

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

    def test_artifact_identity_only_exposes_presence_and_blocks_invalid_outputs(self):
        for output in (None, "", "   ", True, 17, ["internal-hash"]):
            with self.subTest(output=output):
                item = job("cut", shot="S1", kind="video", outputHash=output)
                item["userDecision"]["outputHash"] = output
                p = self.project(run([item], workflowMode="explore"))
                projected, = p["jobs"]
                self.assertIs(projected["artifactKnown"], False)
                self.assertEqual((projected["review"], projected["decision"], projected["usable"]),
                                 (None, None, False))
                self.assertIn("缺少产物校验记录", projected["reasons"])
                self.assertNotRegex(json.dumps(p), "outputHash|internal-")

    def test_inconsistent_review_hash_and_unknown_decision_cannot_approve_delivery(self):
        plan = dict(assets=[dict(id="pier", type="scene")], shots=[dict(id="S1", needs=["pier"])])
        jobs = [job("place", asset="scene", asset_id="pier"),
                job("board", asset="storyboard", shot="S1", refs=["place"]),
                job("cut", kind="video", shot="S1", refs=["board"])]
        for target, section, field, value, reason in (
                ("cut", "review", "outputHash", "internal-old", "审核与当前产物不匹配"),
                ("place", "review", "outputHash", "internal-old", "审核与当前产物不匹配"),
                ("cut", "userDecision", "outputHash", "internal-old", "选版与当前审核或产物不匹配"),
                ("cut", "userDecision", "decision", "internal-new-status", "选版状态未知"),
                ("cut", "review", "decision", "internal-new-status", "画面审核状态未知")):
            with self.subTest(target=target, section=section, field=field):
                altered = deepcopy(jobs)
                next(j for j in altered if j["key"] == target)[section][field] = value
                p = self.project(run(altered, workflowMode="production", plan=plan))
                changed = next(j for j in p["jobs"] if j["key"] == target)
                self.assertIn(reason, str(changed["reasons"]))
                self.assertIsNone(changed["decision"])
                if section == "review":
                    self.assertIsNone(changed["review"])
                self.assertFalse(p["jobs"][-1]["usable"])
                self.assertEqual(delivery.summarize(p, "unassigned")["shots"][0]["state"], "check")
                self.assertNotRegex(json.dumps(p), "internal-|outputHash|userDecision")
        for current in (False, True):
            if current:
                jobs[-1]["review"]["outputHash"] = jobs[-1]["outputHash"]
            p = self.project(run(jobs, workflowMode="production", plan=plan))
            self.assertTrue(all(j["artifactKnown"] and j["usable"] for j in p["jobs"]))
            self.assertEqual(delivery.summarize(p, "unassigned")["shots"][0]["state"], "passed")

    def test_revision_stamps_follow_real_artifacts_reviews_and_ordered_ancestors(self):
        jobs = [job("base"), job("other"), job("middle", refs=["base", "other"]),
                job("cut", kind="video", refs=["middle"])]
        def stamps(items):
            projected = self.project(run(items))["jobs"]
            self.assertNotRegex(json.dumps(projected), "internal-|hidden-|outputHash|decisionId|reviewId")
            for item in projected:
                self.assertRegex(item["revisionStamp"], "^[0-9a-f]{20}$")
            return [item["revisionStamp"] for item in projected]
        original = stamps(jobs)
        for section, field in ((None, "outputHash"), (None, "sourceHash"), (None, "refHash"),
                               (None, "signature"), (None, "requestId"), (None, "task"),
                               ("review", "reviewId"), ("userDecision", "reviewId"),
                               ("userDecision", "decisionId"), ("userDecision", "outputHash")):
            with self.subTest(section=section, field=field):
                changed = deepcopy(jobs)
                (changed[0][section] if section else changed[0])[field] = "hidden-change"
                current = stamps(changed)
                self.assertEqual([a != b for a, b in zip(original, current)], [True, False, True, True])
        changed = deepcopy(jobs)
        changed[2]["refs"].reverse()
        self.assertEqual([a != b for a, b in zip(original, stamps(changed))], [False, False, True, True])
        jobs[0].update(estimated=27, reserve=35, checkedAt="2026-12-30T01:22:33Z")
        jobs[0]["review"]["notes"] = "hidden-comment"
        jobs[0]["userDecision"]["userQuote"] = "hidden-quote"
        self.assertEqual(stamps(jobs), original)

    def test_imported_reference_does_not_claim_a_generation_model(self):
        self.save(run([job("reference", source="upload", estimated=0, reserve=0),
                       job("generated", refs=["reference"]),
                       job("mismatch", kind="video", estimated=0)], workflowMode="explore"))
        report = snapshot.connector._report("ready", "ok")
        report["models"]["image"].append("GPT-Image-2.5 Flare")
        with patch.object(snapshot, "DEFAULT_DB", self.db), \
                patch.object(snapshot.connector, "discover", return_value=(report, [[5, 0]])):
            project = snapshot.read()["projects"][0]
        source, generated, mismatch = project["jobs"]
        self.assertTrue(source["imported"])
        self.assertIsNone(source["model"])
        self.assertFalse(generated["imported"])
        self.assertEqual(generated["model"], "GPT-Image-2.5 Flare")
        self.assertIsNone(mismatch["model"])
        self.assertEqual((project["spent"], project["reserved"]), (5, 0))

    def test_explicit_scope_and_shared_asset_provenance_do_not_restrict_reuse(self):
        plan = {"assets": [{"id": "pier", "type": "scene"}], "shots": [{"id": "S1", "needs": ["pier"]}]}
        jobs = [job("place", asset="scene", asset_id="pier", episodeId="hidden-first"),
                job("board", asset="storyboard", shot="S1", refs=["place"], episodeId="hidden-second"),
                job("take", kind="video", shot="S1", refs=["board"], episodeId="hidden-second")]
        item = run(jobs, plan=plan, workflowMode="production", episodeId="hidden-second")
        p = self.project(item)
        ep = p["episodes"][0]
        self.assertNotIn("hidden-", json.dumps(p))
        self.assertRegex(ep["id"], "^ep-[0-9a-f]{20}$")
        self.assertEqual(ep["id"], p["jobs"][1]["episodeScope"])
        self.assertNotEqual(ep["id"], p["jobs"][0]["episodeScope"])
        self.assertEqual(ep["id"], self.project(item)["episodes"][0]["id"])
        self.assertEqual(ep["shots"][0]["jobs"], ["place", "board", "take"])
        self.assertEqual(ep["shots"][0]["reasons"], [])
        self.assertTrue(all(j["usable"] for j in p["jobs"]))
        for episode in (None, "", "https://private", 123):
            item["episodeId"] = episode
            unscoped = self.project(item)["episodes"][0]
            self.assertEqual((unscoped["id"], unscoped["title"]), ("unassigned", "未标剧集"))

    def test_historical_shot_tags_preserve_references_without_inventing_production_requirements(self):
        p = self.project(run([job("scene"), job("view", shot="S2", refs=["scene"]),
                              job("cut", shot="S3", phase="pending"), job("untagged")]))
        self.assertEqual(p["mode"], "legacy")
        first, second, other = p["episodes"][0]["shots"]
        self.assertEqual((first["id"], first["jobs"], first["reasons"]), ("S2", ["scene", "view"], []))
        self.assertEqual((second["id"], second["reasons"]), ("S3", ["等待原任务结果"]))
        self.assertEqual((other["id"], other["jobs"]), ("@unassigned", ["untagged"]))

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
            held = sum(j["reserve"] for j in jobs if j["phase"] not in ("done", "retired") and not j.get("settlement"))
            def settled(j):
                terminal = (j.get("settlement") or {}).get("phase")
                if terminal == "failed":
                    if j.get("chargedCancellation"):
                        return j["estimated"]
                    return max(0, j["estimated"] - j.get("upscaleEstimate", 0)) if j.get("sourceHash") else 0
                return j["estimated"] if terminal == "done" or j["phase"] == "done" else 0
            used = max(0, src["usage"]["totalCredits"] - src["initial"],
                       sum(settled(j) for j in jobs))
            self.assertEqual((project["spent"], project["reserved"]), (snapshot._display(used), snapshot._display(held)))
        self.assertEqual(before, stamp())


if __name__ == "__main__":
    unittest.main()
