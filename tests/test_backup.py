import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from studio import backup


class BackupTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.state = {
            "schema": 1, "projects": [{"id": "剧一", "source": "local"}],
            "docs": [{"id": "d1", "body": "换景\n保留台词"}],
            "audit": [{"action": "记录意见"}], "annotations": {"镜一": {"note": "保持构图"}},
        }
        self.blob = backup.encode(self.state)

    def test_roundtrip_integrity(self):
        self.assertEqual(backup.decode(self.blob), self.state)
        self.assertEqual(backup.encode(dict(reversed(list(self.state.items())))), self.blob)
        bundle = json.loads(self.blob)
        self.assertEqual(backup.decode(json.dumps(bundle, indent=2).encode()), self.state)
        bundle["state"]["audit"].clear()
        with self.assertRaisesRegex(ValueError, "校验"):
            backup.decode(json.dumps(bundle).encode())

    def test_reject_bad_envelopes(self):
        bundle = json.loads(self.blob)
        invalid = [self.blob[:-2], b"\xff", b"null", b"{}", b"[]", None,
                   self.blob.replace(b'"version":1', b'"version":1,"version":1')]
        for key, value in (("format", "other"), ("version", 2), ("version", True),
                           ("sha256", None), ("state", []), ("unknown", 1)):
            invalid.append(json.dumps({**bundle, key: value}).encode())
        for index, blob in enumerate(invalid):
            with self.subTest(case=index), self.assertRaises(ValueError):
                backup.restore(blob, self.root / "new")
        self.assertFalse((self.root / "new").exists())

    def test_state_shape_and_source(self):
        invalid = [{k: v for k, v in self.state.items() if k != missing}
                   for missing in self.state]
        invalid.extend({**self.state, **change} for change in [
            {"schema": True}, {"schema": 2}, {"schema": 1.0}, {"audit": {}},
            {"annotations": []}, {"docs": []}, {"projects": []}, {"docs": [{}]},
            {"projects": [{"id": "x", "source": "qijing"}]},
            {"projects": [{"id": "x"}, {"id": "x"}]}, {"docs": [{"id": 1}]},
            {"docs": [{"id": " "}]}, {"docs": [{"id": "a"}, {"id": "a"}]},
            {"audit": [float("nan")]}, {"annotations": {1: "bad"}}, {"other": 0},
        ])
        for index, state in enumerate(invalid):
            with self.subTest(case=index), self.assertRaises(ValueError):
                backup.encode(state)
        bundle = json.loads(self.blob)
        bundle["state"]["projects"][0]["source"] = "qijing"
        with self.assertRaisesRegex(ValueError, "奇镜"):
            backup.decode(json.dumps(bundle).encode())

    def test_restore_new_and_existing_empty(self):
        for directory in (self.root / "新建" / "studio", self.root / "空目录"):
            if directory.name == "空目录":
                directory.mkdir()
            target = backup.restore(self.blob, directory)
            self.assertEqual(list(directory.iterdir()), [target])
            self.assertEqual(target, directory / "studio.sqlite3")
            self.assertEqual(target.stat().st_mode & 0o077, 0)
            with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as db:
                tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                self.assertEqual(tables, [("workspace",)])
                rows = db.execute("SELECT id, body FROM workspace").fetchall()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0][0], 1)
                self.assertEqual(json.loads(rows[0][1]), self.state)
            before = target.read_bytes()
            with self.assertRaisesRegex(ValueError, "必须为空"):
                backup.restore(self.blob, directory)
            self.assertEqual(target.read_bytes(), before)

    def test_reject_nonempty_and_symlink(self):
        hidden = self.root / ".keep"
        hidden.write_bytes(b"original")
        with self.assertRaises(ValueError):
            backup.restore(self.blob, self.root)
        self.assertEqual(hidden.read_bytes(), b"original")
        self.assertEqual(list(self.root.iterdir()), [hidden])
        destination = self.root / "empty"
        destination.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(destination, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "符号链接"):
            backup.restore(self.blob, alias)
        self.assertEqual(list(destination.iterdir()), [])

    def test_interrupted_restore_and_racing_writer(self):
        with patch.object(sqlite3, "connect", side_effect=sqlite3.OperationalError("failed")):
            with self.assertRaises(ValueError):
                backup.restore(self.blob, self.root)
        self.assertEqual(list(self.root.iterdir()), [])
        link = os.link

        def other_writer(source, target):
            target.write_bytes(b"other")
            link(source, target)

        with patch.object(os, "link", side_effect=other_writer), self.assertRaises(ValueError):
            backup.restore(self.blob, self.root)
        self.assertEqual([p.name for p in self.root.iterdir()], ["studio.sqlite3"])
        self.assertEqual((self.root / "studio.sqlite3").read_bytes(), b"other")


if __name__ == "__main__":
    unittest.main()
