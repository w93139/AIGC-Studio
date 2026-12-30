"""Explicit notebook recovery using disposable data only. Never read a live store."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from app import call
from studio import backup, directing, drafts, model, snapshot, techniques
from studio.db import Workspace
from tests import test_integration, test_snapshot


DEMO = dict(project="demo", episode="E01")
PRIVATE = "本机暂存，不应出现在底稿、导出或换机包里。"


class DraftTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "离线测试"
        self.app = Workspace(self.data, live=False)
        self.folder = self.data / "drafts"
        self.read_fixture = snapshot.read
        for guard in (patch.object(techniques, "LOCAL", self.root / "absent.json"),
                      patch.object(snapshot, "read", side_effect=AssertionError("不能打开真实库"))):
            guard.start()
            self.addCleanup(guard.stop)
        self.plan = call(self.app, "plan", DEMO)
        self.sheet = deepcopy(self.plan["sheet"])
        self.sheet["brief"] = PRIVATE
        row = self.sheet["rows"][2]
        row["refs"].reverse()
        row["lines"] = [dict(speaker="邮差", kind="thought", start=0, end=1.2,
                             dialogue="  他没来……\n真的吗？  ", listener="船长回头")]

    def send(self, op, where=DEMO, app=None, **fields):
        return drafts.manage(app or self.app, dict(**where, op=op, **fields))

    def keep(self, **edits):
        opts = dict(base=self.plan["base"], sheet=self.sheet)
        return self.send("keep", **{**opts, **edits})

    def path(self):
        path, = self.folder.iterdir()
        return path

    def test_only_explicit_read_returns_clean_sheet_and_restart_preserves_order(self):
        empty = dict(exists=False, etag=None, base=None, currentBase=self.plan["base"], version=None,
                     savedAt=None, shots=0, stale=False, canRestore=False)
        before = self.app.path.read_bytes()
        with patch.object(self.app, "external", side_effect=AssertionError("本地项目不读取快照")):
            self.assertEqual(self.send("status"), empty)
            for op in ("read", "remove"):
                with self.assertRaises(ValueError):
                    self.send(op)
            self.assertFalse(self.folder.exists())
            original = deepcopy(self.sheet)
            self.sheet["brief"] = "\n  " + PRIVATE + "\t"
            saved = self.keep(etag=None)
            self.assertEqual(self.send("status"), saved)
        self.assertEqual(set(saved), set(empty))
        self.assertEqual((saved["shots"], saved["version"], saved["base"], saved["currentBase"]),
                         (5, 0, self.plan["base"], self.plan["base"]))
        self.assertTrue(saved["exists"] and saved["canRestore"] and not saved["stale"])
        self.assertRegex(saved["etag"], r"^[0-9a-f]{64}$")
        self.assertRegex(saved["savedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        self.assertNotIn(PRIVATE, json.dumps(saved, ensure_ascii=False))
        self.assertEqual(stat.S_IMODE(self.folder.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.path().stat().st_mode), 0o600)
        self.assertRegex(self.path().name, r"^[0-9a-f]{64}\.json$")
        self.sheet.clear()
        restarted = Workspace(self.data, live=False)
        read = self.send("read", app=restarted, etag=saved["etag"])
        self.assertEqual(read, {**saved, "sheet":original})
        read["sheet"].clear()
        self.assertEqual(self.send("read")["sheet"], original)
        self.assertEqual(self.send("remove", app=restarted, etag=saved["etag"]), empty)
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(before, self.app.path.read_bytes())

    def test_status_does_not_write_with_absent_empty_or_populated_directory(self):
        def fingerprint():
            files = [self.data, *self.data.rglob("*")]
            return {p: (p.stat().st_ino, p.stat().st_mtime_ns, p.stat().st_ctime_ns,
                        p.read_bytes() if p.is_file() else None) for p in files}

        for kind in ("absent", "empty", "populated"):
            if kind == "empty":
                self.folder.mkdir(mode=0o700)
            if kind == "populated":
                self.keep()
            before = fingerprint()
            with self.subTest(kind=kind), patch.object(os, "mkdir") as mkdir, \
                    patch.object(os, "replace") as replace, patch.object(os, "unlink") as unlink, \
                    patch.object(self.app, "connect", wraps=self.app.connect) as connect:
                self.assertEqual(self.send("status")["exists"], kind == "populated")
                mkdir.assert_not_called()
                replace.assert_not_called()
                unlink.assert_not_called()
                connect.assert_called_once_with(write=False)
            self.assertEqual(before, fingerprint())

    def test_export_state_context_and_restored_workspace_exclude_recovery_point(self):
        before = self.app.view()
        self.keep()
        self.assertEqual(self.app.view(), before)
        self.assertNotIn(PRIVATE, json.dumps(call(self.app, "context", DEMO), ensure_ascii=False))
        blob = self.app.change("export", {})
        self.assertNotIn(PRIVATE.encode(), blob)
        path = backup.restore(blob, self.root / "恢复")
        restored = Workspace(path.parent, live=False)
        self.assertFalse(self.send("status", app=restored)["exists"])
        self.assertEqual(self.send("read")["sheet"], self.sheet)

    def test_encrypted_transfer_reads_no_recovery_points(self):
        try:
            from cryptography.fernet import Fernet
        except ImportError:
            self.skipTest("加密换机测试需要 requirements-sync.txt")
        from studio import vault
        box = Fernet(Fernet.generate_key())
        baseline = vault.snapshot(self.data, box)
        self.keep()
        token = vault.seal(box, "studio.personal", vault.snapshot(self.data, box))
        self.assertEqual(vault.unpack(box, token), baseline)
        self.assertNotIn(PRIVATE.encode(), box.decrypt(token))

    def test_projects_and_episodes_isolated_even_when_shot_numbers_match(self):
        where = [DEMO, dict(project="demo", episode="E02")]
        for mode in ("production", "explore"):
            pid = self.app.change("project_create", dict(title="临时", episode="第一集", mode=mode))["id"]
            ep = call(self.app, "context", dict(project=pid))["episodes"][0]["id"]
            self.app.change("shot_add", dict(project=pid, episode=ep, shot="S03", title="同名镜头"))
            where.append(dict(project=pid, episode=ep))
        tags = []
        for i, loc in enumerate(where):
            self.assertFalse(self.send("status", loc)["exists"])
            plan = call(self.app, "plan", loc)
            sheet = {**plan["sheet"], "brief": PRIVATE + str(i)}
            saved = self.send("keep", loc, base=plan["base"], sheet=sheet)
            tags.append(saved["etag"])
        self.assertEqual(len(list(self.folder.iterdir())), len(where))
        for i, loc in enumerate(where):
            with self.assertRaises(ValueError):
                self.send("remove", loc, etag=tags[i-1])
            self.assertEqual(self.send("read", loc)["sheet"]["brief"], PRIVATE + str(i))
        self.send("remove", where[-1], etag=tags[-1])
        self.assertTrue(self.send("status")["exists"])

    def test_no_blind_overwrite_or_delete_and_recreation_invalidates_old_etags(self):
        with self.assertRaisesRegex(ValueError, "窗口"):
            self.keep(etag="0" * 64)
        self.assertFalse(self.folder.exists())
        first = self.keep()["etag"]
        with patch.object(model, "now", return_value=self.send("status")["savedAt"]):
            second = self.keep(etag=first)["etag"]
        self.assertNotEqual(first, second)
        for etag in (None, "", first, "0" * 64, False, {}, []):
            for op in ("keep", "remove", "read"):
                if op == "read" and etag is None:
                    continue
                with self.subTest(op=op, etag=etag), self.assertRaisesRegex(ValueError, "窗口"):
                    self.keep(etag=etag) if op == "keep" else self.send(op, etag=etag)
        self.assertEqual(self.send("status")["etag"], second)
        self.send("remove", etag=second)
        with self.assertRaises(ValueError):
            self.keep(etag=second)
        third = self.keep()["etag"]
        self.assertNotIn(third, (first, second))
        with self.assertRaises(ValueError):
            self.send("remove", etag=second)

    def test_saves_confirmations_revocations_and_roster_edits_only_allow_manual_retrieval(self):
        current = self.plan
        etag = None
        for op in ("plan_save", "plan_confirm", "plan_revoke", "shot_add"):
            version = current["latest"]
            edited = {**current["sheet"], "brief": PRIVATE + op}
            item = self.keep(base=current["base"], sheet=edited, etag=etag)
            self.assertEqual(item["version"], version)
            self.assertTrue(item["canRestore"])
            etag = item["etag"]
            if op == "shot_add":
                self.app.change(op, dict(**DEMO, shot="S09", title="渡轮离开"))
            else:
                self.app.change(op, dict(**DEMO, base=current["base"], signature=current["signature"],
                                         sheet=current["sheet"], reason="核对镜长"))
            prev = current
            current = call(self.app, "plan", DEMO)
            self.assertNotEqual(current["base"], prev["base"])
            with self.subTest(op=op), self.assertRaisesRegex(ValueError, "底稿"):
                self.keep(base=prev["base"], sheet=edited, etag=etag)
            expected = {**item, "currentBase":current["base"], "stale":True, "canRestore":False}
            self.assertEqual(self.send("status"), expected)
            self.assertEqual(self.send("read", etag=etag), dict(**expected, sheet=edited))
        with self.assertRaisesRegex(ValueError, "镜号"):
            self.keep(base=current["base"], sheet=edited, etag=etag)
        self.assertFalse(self.send("remove", etag=etag)["exists"])

    def test_two_workspaces_serialize_create_replace_and_delete(self):
        left, right = self.app, Workspace(self.data, live=False)
        before = left.path.read_bytes()
        for ops in (("keep", "keep"), ("keep", "keep"), ("remove", "keep"), ("remove", "remove")):
            if ops[0] == "remove" and not self.send("status")["exists"]:
                self.keep()
            etag = self.send("status")["etag"]
            gate = Barrier(2, timeout=5)

            def edit(i):
                app = [left, right][i]
                gate.wait()
                try:
                    if ops[i] == "keep":
                        return self.keep(app=app, sheet={**self.sheet, "brief": str(i)}, etag=etag)
                    return self.send("remove", app=app, etag=etag)
                except ValueError as exc:
                    self.assertIn("其他窗口", str(exc))
                    return None

            with ThreadPoolExecutor(max_workers=2) as pool:
                result = list(pool.map(edit, [0, 1]))
            self.assertEqual(result.count(None), 1)
            winner = 1 - result.index(None)
            self.assertEqual(self.send("status"), result[winner])
            if ops[winner] == "keep":
                self.assertEqual(self.send("read")["sheet"]["brief"], str(winner))
            else:
                self.assertFalse(self.send("status")["exists"])
        self.assertEqual(before, self.app.path.read_bytes())

    def test_reject_invalid_request_or_sheet_without_overwriting_prior_recovery(self):
        etag = self.keep()["etag"]
        before = self.path().read_bytes()
        invalid = [None, [], {}, {"op":"keep"}, dict(**DEMO, op="stage"),
                   dict(**DEMO, op=[]), dict(**DEMO, op="status", path="/tmp"),
                   dict(**DEMO, op="remove", etag=etag, base=self.plan["base"]),
                   dict(project="..", episode="E01", op="status"),
                   dict(project="demo", episode="../E01", op="status")]
        for msg in invalid:
            with self.subTest(request=msg), self.assertRaises(ValueError):
                drafts.manage(self.app, msg)
        rows = self.sheet["rows"]
        sheets = [None, [], {}, {**self.sheet, "path": "elsewhere"},
                  {**self.sheet, "brief": "\udfff"}, {**self.sheet, "rows": []},
                  {**self.sheet, "rows": rows[::-1]}, {**self.sheet, "rows": rows[:-1]},
                  {**self.sheet, "brief": "海" * (drafts.MAX_BYTES // 3 + 1)}]
        for invalid_row in [dict(seconds=True), dict(seconds=float("nan")), dict(script="unauthorized"),
                            dict(lines=[dict(kind="run")]), dict(action="波涛\0"),
                            dict(refs=[dict(key="missing", role="other")]),
                            dict(refs=[dict(key="look", role="look", url="invalid")])]:
            sheets.append({**self.sheet, "rows": [{**rows[0], **invalid_row}, *rows[1:]]})
        for i, sheet in enumerate(sheets):
            with self.subTest(sheet=i), self.assertRaises(ValueError) as error:
                self.keep(sheet=sheet, etag=etag)
            self.assertNotIn(PRIVATE, str(error.exception))
            self.assertEqual(before, self.path().read_bytes())
        with self.assertRaises(ValueError):
            self.send("keep", etag=etag, sheet=self.sheet)
        self.assertEqual(self.send("read")["sheet"], self.sheet)

    def test_symbolic_and_hard_links_fifo_and_insecure_permissions_fail_closed(self):
        outside = self.root / "其他目录"
        outside.mkdir(mode=0o700)
        self.folder.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.keep()
        self.assertEqual(list(outside.iterdir()), [])
        self.folder.unlink()
        etag = self.keep()["etag"]
        path = self.path()
        victim = outside / "无关文件"
        path.rename(victim)
        before = victim.read_bytes()
        for create in (lambda: path.symlink_to(victim), lambda: os.link(victim, path),
                       lambda: os.mkfifo(path, 0o600), lambda: path.write_bytes(before)):
            create()
            if path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1:
                path.chmod(0o644)
            for op in ("read", "remove", "keep", "status"):
                with self.subTest(op=op), self.assertRaises(ValueError) as error:
                    if op == "keep":
                        self.keep(etag=etag)
                    elif op == "status":
                        self.send(op)
                    else:
                        self.send(op, etag=etag)
                self.assertNotIn(str(self.root), str(error.exception))
            self.assertEqual(victim.read_bytes(), before)
            path.unlink()
        victim.rename(path)
        self.folder.chmod(0o755)
        with self.assertRaises(ValueError):
            self.keep(etag=etag)
        self.folder.chmod(0o700)
        self.assertEqual(self.send("status")["etag"], etag)
        old = self.root / "移走的工作台"
        self.data.rename(old)
        self.data.symlink_to(old, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.keep(etag=etag)
        self.assertEqual((old / "drafts" / path.name).read_bytes(), before)

    def test_corrupt_oversize_duplicate_or_misbound_files_cannot_be_exposed_or_replaced(self):
        tag = self.keep()["etag"]
        path = self.path()
        before = path.read_bytes()
        record = json.loads(before)
        bad = [b"{", b"null", b"\xff", b'{"etag": "tamper",' + before[1:],
               b"x" * (drafts.MAX_BYTES + 1), before.replace(tag.encode(), b"0" * 64)]
        for invalid in (dict(scope="other"), dict(savedAt="yesterday"), dict(schema=True),
                        dict(version=True), dict(sheet={**self.sheet, "path": "../elsewhere"}),
                        dict(sheet={**self.sheet, "rows": []}), dict(unstable=True)):
            modified = {**record, **invalid}
            del modified["etag"]
            modified["etag"] = drafts._digest(modified)
            bad.append(json.dumps(modified).encode())
        for i, data in enumerate(bad):
            path.write_bytes(data)
            for op in ("read", "status", "keep", "remove"):
                with self.subTest(i=i, op=op), self.assertRaisesRegex(ValueError, "损坏"):
                    if op == "keep":
                        self.keep(etag=tag)
                    elif op == "remove":
                        self.send(op, etag=tag)
                    else:
                        self.send(op)
                self.assertEqual(data, path.read_bytes())
        path.write_bytes(before)
        self.assertEqual(self.send("read")["sheet"], self.sheet)

    def test_io_failure_before_publication_keeps_original_and_cleans_up_only_own_tempfile(self):
        tag = self.keep()["etag"]
        path = self.path()
        before = path.read_bytes()
        unrelated = self.folder / ".other.tmp"
        unrelated.write_bytes(b"untouched")
        for operation in ("fsync", "replace"):
            with patch.object(os, operation, side_effect=OSError(PRIVATE)), self.assertRaises(ValueError) as err:
                self.keep(etag=tag)
            self.assertNotIn(PRIVATE, str(err.exception))
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(set(self.folder.iterdir()), {path, unrelated})
            self.assertEqual(unrelated.read_bytes(), b"untouched")

    def test_project_snapshot_is_only_read_missing_image_becomes_stale_and_legacy_is_blocked(self):
        project = model.initial()["projects"][0]
        project.update(id="qj-test", source="qijing")
        loc = dict(project=project["id"], episode="E01")
        ep = project["episodes"][0]
        base = directing._basis(project, ep, [])
        sheet = directing._start(project, ep)
        sheet["rows"][0]["refs"] = [dict(key="port", role="place", extract="地平线", ignore="船")]
        original = deepcopy(project)
        before = self.app.path.read_bytes()
        with patch.object(self.app, "external", return_value={"projects":[project]}):
            saved = self.send("keep", loc, sheet=sheet, base=base)
            self.assertTrue(saved["canRestore"])
            self.assertEqual(project, original)
            project["jobs"] = [j for j in project["jobs"] if j["key"] != "port"]
            stale = self.send("read", loc)
            self.assertEqual(stale["base"], stale["currentBase"])
            self.assertFalse(stale["canRestore"])
            self.assertTrue(stale["stale"])
            self.assertEqual(stale["sheet"], sheet)
            with self.assertRaisesRegex(ValueError, "图片"):
                self.send("keep", loc, etag=saved["etag"], base=base, sheet=sheet)
            for mode in ("legacy", "unknown"):
                project["mode"] = mode
                with self.assertRaisesRegex(ValueError, "只供查阅"):
                    self.send("read", loc)
        with self.assertRaises(ValueError):
            self.send("read", loc)
        self.assertFalse(self.send("status")["exists"])
        self.assertEqual(before, self.app.path.read_bytes())

    def test_synthetic_external_sqlite_is_never_modified_or_copied(self):
        source = test_snapshot.SnapshotTests()
        source.setUp()
        self.addCleanup(source.doCleanups)
        source.save(test_snapshot.run([test_snapshot.job("port", shot="S03")], workflowMode="explore"))
        source.db.chmod(0o400)
        before = source.db.stat(), source.db.read_bytes()
        with patch.object(self.app, "external", side_effect=lambda: self.read_fixture(source.db)):
            project = self.app.external()["projects"][0]
            loc = dict(project=project["id"], episode=project["episodes"][0]["id"])
            plan = call(self.app, "plan", loc)
            self.app.change("plan_save", dict(**loc, base=plan["base"], signature=plan["signature"],
                                              sheet=plan["sheet"]))
            latest = call(self.app, "plan", loc)
            saved = self.send("keep", loc, base=latest["base"], sheet={**latest["sheet"], "brief": PRIVATE})
            self.assertEqual(saved["version"], 1)
            self.assertTrue(saved["canRestore"])
            self.assertNotRegex(self.path().read_text("utf8"), r"hidden|internal|prompt|authorization")
            self.assertEqual(self.send("read", loc, etag=saved["etag"])["sheet"]["brief"], PRIVATE)
        self.assertEqual(before[0].st_mtime_ns, source.db.stat().st_mtime_ns)
        self.assertEqual(before[0].st_ctime_ns, source.db.stat().st_ctime_ns)
        self.assertEqual(before[1], source.db.read_bytes())
        self.assertEqual(list(source.db.parent.iterdir()), [source.db])

    def test_http_requires_same_origin_and_survives_server_restart_without_export(self):
        web = test_integration.IntegrationTests()
        web.setUp()
        self.addCleanup(web.doCleanups)
        route = "/api/draft"
        self.sheet["rows"][0]["checks"] = [dict(id="example-001", result="pass", note="对过原镜")]
        clean = directing.sheet_clean(self.sheet)
        msg = dict(**DEMO, op="keep", sheet=self.sheet, base=self.plan["base"], etag=None)
        with web.serve(directory=self.data):
            web.request(route, status=404)
            for header in ({"Origin":"http://127.0.0.1:0"}, {"X-Studio":""}, {"Sec-Fetch-Site":"cross-site"}):
                web.request(route, msg=msg, headers=header, status=403)
            web.request(route, msg=msg, headers={"X-Studio-Scope":"other"}, status=409)
            web.request(route, msg={**msg, "path": "../wrong"}, status=400)
            self.assertFalse(self.folder.exists())
            state = web.request("/api/state")
            point = web.request(route, msg=msg)
            self.assertEqual(point, web.request(route, msg=dict(**DEMO, op="status")))
            self.assertNotIn("sheet", point)
            self.assertEqual(web.request("/api/state"), state)
            self.assertNotIn(PRIVATE, json.dumps(web.action("export", {}), ensure_ascii=False))
            self.assertNotIn(PRIVATE, json.dumps(web.request("/api/context?project=demo"), ensure_ascii=False))
            web.request(route, msg=msg, status=400)
            web.request("/drafts/" + self.path().name, status=404)
        with web.serve(directory=self.data):
            fetch = dict(**DEMO, op="read", etag=point["etag"])
            self.assertEqual(json.dumps(web.request(route, msg=fetch)["sheet"]), json.dumps(clean))
            removed = web.request(route, msg={**fetch, "op":"remove"})
            self.assertFalse(removed["exists"])
            web.request(route, msg=fetch, status=400)
