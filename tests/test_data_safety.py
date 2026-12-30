"""File isolation and concurrency using disposable local workspaces only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from studio import backup, model
from studio.db import Workspace, _directory


def write_note(app, index):
    return app.change("memory", dict(project="demo", title=f"镜头 {index}", body="雾灯亮起"))


def fingerprint(path):
    st = path.stat()
    return st.st_ino, st.st_mode, st.st_mtime_ns, path.read_bytes()


class SafetyTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.folder = self.root / "本机 数据 #?%"
        self.folder.mkdir(mode=0o700)
        self.path = self.folder / "studio.sqlite3"

    def start(self):
        return Workspace(self.folder, live=False)

    def legacy(self, body=None, extra=None):
        self.path.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS workspace (id INTEGER PRIMARY KEY CHECK(id=1), "
                       "body TEXT NOT NULL)")
            db.execute("INSERT INTO workspace VALUES(1, ?)",
                       (body if body is not None else json.dumps(model.initial()),))
            if extra:
                db.execute(extra)

    def blocked(self):
        before = fingerprint(self.path)
        with self.assertRaises(ValueError):
            self.start()
        self.assertEqual(fingerprint(self.path), before)
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_existing_workspace_restart_and_empty_restore(self):
        self.legacy()
        before = fingerprint(self.path)
        app = self.start()
        self.assertEqual(fingerprint(self.path), before)
        write_note(app, 1)
        blob = app.change("export", {})
        copy = self.root / "恢复"
        backup.restore(blob, copy)
        self.assertEqual(Workspace(copy, live=False).view(), self.start().view())

    def test_unrelated_database_and_zero_byte_file_are_untouched(self):
        self.path.touch(mode=0o600)
        self.blocked()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE runs(id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        self.blocked()
        self.path.chmod(0o644)
        self.blocked()

    def test_foreign_state_and_additional_objects_are_rejected(self):
        for kwargs in (dict(body='{"schema":1}'), dict(body='{"schema":1,"schema":1}'),
                       dict(extra="CREATE TABLE runs(id TEXT)"),
                       dict(extra="CREATE TRIGGER t AFTER UPDATE ON workspace BEGIN SELECT 1; END")):
            with self.subTest(kwargs=kwargs):
                self.legacy(**kwargs)
                self.blocked()
                self.path.unlink()

    def test_hardlinks_before_and_after_open(self):
        other = self.root / "outside.sqlite"
        other.write_bytes(b"keep")
        other.chmod(0o600)
        os.link(other, self.path)
        self.blocked()
        self.path.unlink()
        app = self.start()
        os.link(self.path, self.root / "copy")
        self.blocked()
        before = fingerprint(self.path)
        with self.assertRaises(ValueError):
            write_note(app, 2)
        self.assertEqual(fingerprint(self.path), before)

    def test_symlinked_file_and_ancestor_do_not_write(self):
        victim = self.root / "outside.sqlite"
        victim.write_bytes(b"keep")
        self.path.symlink_to(victim)
        self.blocked()
        alias = self.root / "alias"
        alias.symlink_to(self.folder, target_is_directory=True)
        with self.assertRaises(ValueError):
            Workspace(alias / "new", live=False)
        self.assertFalse((self.folder / "new").exists())

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_unsafe_permissions_never_silently_fixed(self):
        self.folder.chmod(0o777)
        with self.assertRaises(ValueError):
            self.start()
        self.assertFalse(self.path.exists())
        self.folder.chmod(0o755)
        self.legacy()
        self.path.chmod(0o644)
        self.blocked()

    @unittest.skipUnless(sys.platform == "darwin", "macOS aliases")
    def test_os_aliases_and_case_insensitive_volume(self):
        for name in ("tmp", "var"):
            self.assertEqual(_directory(Path("/") / name), Path("/private") / name)
        app = self.start()
        upper = self.folder / "STUDIO.SQLITE3"
        if not upper.exists():
            self.skipTest("case-sensitive volume")
        self.path.rename(upper)
        before = fingerprint(upper)
        with self.assertRaises(ValueError):
            self.start()
        with self.assertRaises(ValueError):
            write_note(app, 1)
        self.assertEqual(fingerprint(upper), before)

    def test_no_replacement_during_start_or_after_open(self):
        link = os.link

        def race(src, dst):
            if dst == self.path:
                dst.write_bytes(b"other")
            link(src, dst)

        with patch.object(os, "link", side_effect=race), self.assertRaises(ValueError):
            self.start()
        self.assertEqual(self.path.read_bytes(), b"other")
        self.path.unlink()
        app = self.start()
        self.path.rename(self.root / "original")
        with self.assertRaises(ValueError):
            write_note(app, 1)
        self.assertFalse(self.path.exists())
        self.legacy()
        before = fingerprint(self.path)
        with self.assertRaises(ValueError):
            write_note(app, 2)
        self.assertEqual(fingerprint(self.path), before)

    def test_no_initialization_over_pending_log(self):
        side = self.folder / "studio.sqlite3-journal"
        side.write_bytes(b"pending")
        with self.assertRaises(ValueError):
            self.start()
        self.assertEqual(list(self.folder.iterdir()), [side])
        self.assertEqual(side.read_bytes(), b"pending")

    def test_sidecar_links_and_wal_files_are_never_opened(self):
        app = self.start()
        victim = self.root / "keep"
        victim.write_bytes(b"unrelated")
        before = fingerprint(self.path)
        for suffix in ("-journal", "-shm", "-wal"):
            side = self.folder / (self.path.name + suffix)
            for kind in ("hard", "sym", "plain"):
                with self.subTest(suffix=suffix, kind=kind):
                    if kind == "hard":
                        os.link(victim, side)
                    elif kind == "sym":
                        side.symlink_to(victim)
                    else:
                        side.write_bytes(b"unrelated")
                    with patch.object(sqlite3, "connect", side_effect=AssertionError):
                        with self.assertRaises(ValueError):
                            write_note(app, 1)
                    self.assertEqual(side.read_bytes(), b"unrelated")
                    self.assertEqual(fingerprint(self.path), before)
                    side.unlink()

    def test_closed_wal_mode_never_creates_sidecars(self):
        app = self.start()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
        self.blocked()
        with self.assertRaises(ValueError):
            app.view()
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_parallel_readers_writers_restarts_and_no_lost_updates(self):
        app = self.start()
        barrier = threading.Barrier(3, timeout=4)

        def concurrent_reader(_):
            with app.connect(False) as db:
                barrier.wait()
                return app.raw(db)["schema"]

        def edit(i):
            if i % 3 == 0:
                return app.view()
            if i % 3 == 1:
                return self.start().view()
            return write_note(app, i)

        with ThreadPoolExecutor(max_workers=5) as pool:
            self.assertEqual(list(pool.map(concurrent_reader, range(3))), [1, 1, 1])
            list(pool.map(edit, range(36)))
        with self.start().connect(False) as db:
            data = app.raw(db)
            self.assertEqual(len(data["audit"]), 12)
            self.assertEqual({x["title"] for x in data["projects"][0]["memories"] if x["body"] == "雾灯亮起"},
                             {f"镜头 {i}" for i in range(2, 36, 3)})
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_parallel_first_open_publishes_one_complete_workspace(self):
        barrier = threading.Barrier(4, timeout=4)

        def initialize(_):
            barrier.wait()
            return self.start().view()

        with ThreadPoolExecutor(max_workers=4) as pool:
            views = list(pool.map(initialize, range(4)))
        self.assertEqual(views, [self.start().view()] * 4)
        self.assertEqual(list(self.folder.iterdir()), [self.path])
        self.assertEqual(self.path.stat().st_nlink, 1)

    def test_sync_rejects_unsafe_workspace_before_credentials_or_directory_scan(self):
        try:
            from studio import vault
        except ImportError:
            self.skipTest("optional encrypted transfer dependencies")
        box = vault.Fernet(vault.Fernet.generate_key())
        app = self.start()
        with patch.object(os, "scandir", side_effect=AssertionError):
            self.assertEqual(vault.snapshot(self.folder, box)["api"], {})
            with patch.object(vault, "credentials", side_effect=AssertionError):
                copy = self.root / "alias"
                os.link(app.path, copy)
                with self.assertRaises(ValueError):
                    vault.snapshot(self.folder, box)
                copy.unlink()
                with closing(sqlite3.connect(self.path)) as db:
                    db.execute("PRAGMA journal_mode=WAL")
                with self.assertRaises(ValueError):
                    vault.snapshot(self.folder, box)
        self.assertEqual(list(self.folder.iterdir()), [self.path])
