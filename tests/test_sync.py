"""Offline tests. Use a fake repository and random, disposable example values."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
import base64
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

try:
    from cryptography.fernet import Fernet
except ImportError:
    raise unittest.SkipTest("安装 requirements-sync.txt 后可运行加密换机测试")

from studio import github_sync as gh, vault
from studio.db import Workspace
import sync


def yes(*_):
    return True


class FakeRemote:
    def __init__(self):
        self.name = "author/" + gh.PRIVATE_NAME
        self.repo_id = 31
        self.writes = 0
        self.token = self.sha = None
        self.lose_response = False

    def read(self):
        return vault.Remote(self.name, self.repo_id, self.sha, self.token)

    def put(self, expected, token):
        if expected != self.read():
            raise ValueError("冲突")
        self.writes += 1
        self.token = token
        self.sha = "%040x" % self.writes
        if self.lose_response:
            raise ValueError("中断")


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.here = self.base / "第一台"
        self.next = self.base / "第二台"
        self.key = self.base / "独立保管" / "studio.key"
        self.app = Workspace(self.here, live=False)
        self.remote = FakeRemote()
        vault.make_key(self.key)
        self.box = vault.cipher(self.key)

    def send(self, confirm=yes):
        return vault.push(self.remote, self.here, self.box, confirm)

    def receive(self, box=None):
        return vault.pull(self.remote, self.next, box or self.box)

    def status(self):
        return vault.status(self.remote, self.here, self.box)

    def update(self, app):
        app.change("memory", {"project": "demo", "title": "机位", "body": "从后排看向舞台"})

    def test_full_roundtrip_and_exclusions(self):
        value = uuid4().hex
        vault.edit_key(self.here, self.box, "Example_1", value)
        with patch("studio.snapshot.read", side_effect=AssertionError("no platform access")):
            self.update(self.app)
            original = self.app.view()
            db_before = self.app.path.read_bytes()
            unrelated = uuid4().hex
            for name in ("another.sqlite", "footage.mov", ".env", "unused.backup.json"):
                (self.here / name).write_text(unrelated)
            self.assertIn("为空", self.status())
            self.assertIn("回读", self.send())
            self.assertEqual(db_before, self.app.path.read_bytes())
            self.assertIn("一致", self.status())
            self.assertIn("无需重复", self.send())
            self.assertEqual(self.remote.writes, 1)
            self.assertNotIn(value.encode(), self.remote.token)
            self.assertNotIn(value.encode(), (self.here / vault.TOKEN_FILE).read_bytes())
            self.assertNotIn(value, json.dumps(original))
            self.assertNotIn(value.encode(), self.app.change("export", {}))
            state = vault.unpack(self.box, self.remote.token)
            self.assertNotIn(unrelated, json.dumps(state))
            self.assertNotIn(self.key.read_bytes().strip(), vault.compact(state))
            self.assertEqual(state["api"], {"Example_1": value})
            self.assertIn("尚未同步", self.status())
            self.next.mkdir(mode=0o700)
            self.receive()
            self.assertEqual(set(x.name for x in self.next.iterdir()),
                             {vault.TOKEN_FILE, vault.RECEIPT, "studio.sqlite3"})
            self.assertEqual(vault.credentials(self.next, self.box), state["api"])
            self.assertEqual(Workspace(self.next, live=False).view(), original)
            self.assertEqual(vault.receipt(self.here), vault.receipt(self.next))
            self.assertTrue(all(x.stat().st_mode & 0o077 == 0 for x in self.next.iterdir()))
            with sqlite3.connect(self.next / "studio.sqlite3") as db:
                self.assertEqual(db.execute("pragma integrity_check").fetchone(), ("ok",))
            db.close()

    def test_approval_and_stale_local_copy(self):
        with self.assertRaisesRegex(ValueError, "取消"):
            self.send(lambda *_: False)
        def approve(*_):
            self.update(self.app)
            return True
        with self.assertRaisesRegex(ValueError, "本机内容已变更"):
            self.send(approve)
        self.assertEqual(self.remote.writes, 0)
        self.assertIsNone(vault.receipt(self.here))

    def test_remote_changes_require_separate_restore(self):
        self.send()
        self.receive()
        other = Workspace(self.next, live=False)
        self.update(other)
        vault.push(self.remote, self.next, self.box, yes)
        self.assertIn("远端版本不同", self.status())
        self.update(self.app)
        with self.assertRaisesRegex(ValueError, "其他版本"):
            self.send()
        self.assertEqual(self.remote.writes, 2)
        self.assertEqual(vault.snapshot(self.next, self.box), vault.unpack(self.box, self.remote.token))

    def test_changed_identity_or_missing_remote_never_overwritten(self):
        self.send()
        self.remote.repo_id += 1
        with self.assertRaisesRegex(ValueError, "其他私库"):
            self.send()
        self.remote.repo_id -= 1
        self.remote.token = self.remote.sha = None
        self.assertIn("已阻止", self.status())
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.remote.writes, 1)

    def test_interrupted_write_and_retry(self):
        self.remote.lose_response = True
        with self.assertRaisesRegex(ValueError, "中断"):
            self.send()
        self.assertIsNone(vault.receipt(self.here))
        self.assertIn("修复", self.status())
        self.assertIn("无需重复", self.send())
        self.assertEqual(vault.receipt(self.here), self.remote.read().receipt())
        self.assertEqual(self.remote.writes, 1)

    def test_wrong_key_corrupt_package_and_wrong_purpose(self):
        with self.assertRaisesRegex(ValueError, "尚未收到"):
            self.receive()
        self.send()
        with self.assertRaisesRegex(ValueError, "验证"):
            self.receive(Fernet(Fernet.generate_key()))
        self.remote.token = self.remote.token[:-10]
        with self.assertRaises(ValueError):
            self.receive()
        self.remote.token = vault.seal(self.box, "studio.api", {})
        with self.assertRaisesRegex(ValueError, "用途"):
            self.receive()
        self.assertFalse(self.next.exists())

    def test_never_replaces_existing_files(self):
        self.send()
        self.next.mkdir(mode=0o700)
        sentinel = self.next / ".hidden"
        sentinel.write_text("保留")
        with self.assertRaisesRegex(ValueError, "为空"):
            self.receive()
        self.assertEqual(sentinel.read_text(), "保留")
        before = self.key.read_bytes()
        with self.assertRaises(ValueError):
            vault.make_key(self.key)
        self.assertEqual(before, self.key.read_bytes())

    def test_restore_race_rolls_back_receipt(self):
        self.send()
        original = os.link
        def link(src, dst, *args, **kwargs):
            if Path(dst) == self.next / "studio.sqlite3":
                Path(dst).write_text("占用")
            return original(src, dst, *args, **kwargs)
        with patch.object(os, "link", side_effect=link):
            with self.assertRaises(FileExistsError):
                self.receive()
        self.assertEqual(list(self.next.iterdir()), [self.next / "studio.sqlite3"])
        self.assertEqual((self.next / "studio.sqlite3").read_text(), "占用")

    def test_keys_permissions_and_path_guards(self):
        copy = self.base / "new.key"
        sync.key_import(self.key, copy)
        self.assertEqual(self.key.read_bytes(), copy.read_bytes())
        copy.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "本人"):
            vault.cipher(copy)
        link = self.base / "link"
        link.symlink_to(self.here)
        with self.assertRaisesRegex(ValueError, "符号链接"):
            vault.snapshot(link, self.box)
        with self.assertRaisesRegex(ValueError, "目录以外"):
            sync.execute(SimpleNamespace(action="keygen", key=self.here / "new.key", data=self.here))
        with self.assertRaises(ValueError):
            vault.edit_key(self.here, self.box, "含空格 的名称", "test")

    def test_credential_recovery_and_explicit_copy_only(self):
        value = uuid4().hex
        vault.edit_key(self.here, self.box, "DEMO", value)
        args = SimpleNamespace(action="secret-list", data=self.here, key=self.key)
        self.assertNotIn(value, sync.execute(args))
        buf = StringIO()
        with patch.object(sys, "platform", "darwin"), patch.object(subprocess, "run") as run, redirect_stdout(buf):
            with patch.object(sync, "ask", return_value=False):
                with self.assertRaises(ValueError):
                    sync.copy_secret("DEMO", self.here, self.box)
            run.assert_not_called()
            with patch.object(sync, "ask", return_value=True):
                result = sync.copy_secret("DEMO", self.here, self.box)
            self.assertEqual(run.call_args.args[0], ["/usr/bin/pbcopy"])
            self.assertEqual(run.call_args.kwargs["input"], value.encode())
        self.assertNotIn(value, buf.getvalue() + result)
        vault.edit_key(self.here, self.box, "DEMO")
        self.assertEqual(vault.credentials(self.here, self.box), {})

    def test_noninteractive_upload_requires_explicit_owner(self):
        proc = subprocess.run([sys.executable, "-B", str(Path(sync.__file__)), "--data",
                               str(self.here), "--key", str(self.key), "push", "--yes"],
                              capture_output=True, timeout=10, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--owner", proc.stderr)


class GitHubBoundaryTests(unittest.TestCase):
    """Verify the CLI adapter contract using only in-process fixtures."""

    def setUp(self):
        self.remote = gh.PrivateGitHub("author")
        self.root = self.remote.root
        self.sha = "a" * 40
        self.token = vault.seal(Fernet(Fernet.generate_key()), "studio.personal", {})
        self.files = [{"type": "blob", "mode": "100644", "path": vault.REMOTE_FILE,
                       "sha": self.sha, "size": len(self.token)}]
        self.repo = {"full_name": self.remote.name, "id": 17, "default_branch": "main",
                     "private": True, "visibility": "private", "owner": {"login": "author", "id": 13},
                     "permissions": {"push": True}}
        self.responses = {
            "user": {"login": "author", "id": 13},
            self.root: self.repo,
            self.root + "/branches?per_page=2": [{"name": "main", "commit": {"sha": "b"*40}}],
            self.root + "/git/commits/" + "b"*40: {"tree": {"sha": "c"*40}, "sha": "b"*40},
            self.root + "/git/trees/" + "c"*40: {"sha": "c"*40, "truncated": False, "tree": self.files},
            self.root + "/git/blobs/" + self.sha: {"content": base64.encodebytes(self.token).decode(),
                                                      "sha": self.sha, "size": len(self.token), "encoding": "base64"},
        }
        self.puts = []

    def fake(self, path, request=None):
        if request is not None:
            self.puts.append((path, request))
            return {"content": {"path": vault.REMOTE_FILE}}
        return self.responses[path]

    def test_account_identity_visibility_and_push_rights(self):
        for flip in ({"private": False}, {"visibility": "public"}, {"full_name": "other/private"},
                     {"owner": {"login": "author", "id": 1}}, {"default_branch": "other"},
                     {"archived": True}, {"fork": True}, {"permissions": {"push": False}}):
            with self.subTest(flip=flip), patch.dict(self.repo, flip), patch.object(gh, "api", self.fake):
                with self.assertRaises(ValueError):
                    self.remote.read()
        with patch.dict(self.responses["user"], {"login": "other"}), patch.object(gh, "api", self.fake):
            with self.assertRaises(ValueError):
                self.remote.read()
        self.assertFalse(self.puts)

    def test_private_contains_only_one_ordinary_package(self):
        for flip in ({"mode": "120000"}, {"path": "README.md"}, {"size": vault.MAX_PACKAGE + 1}):
            with self.subTest(flip=flip), patch.dict(self.files[0], flip), patch.object(gh, "api", self.fake):
                with self.assertRaises(ValueError):
                    self.remote.read()
        with patch.object(gh, "api", self.fake):
            self.files.append({"path": "notes"})
            with self.assertRaises(ValueError):
                self.remote.read()
            self.files.pop()
            self.responses[self.root + "/branches?per_page=2"].append({"name": "draft"})
            with self.assertRaises(ValueError):
                self.remote.read()
        self.assertFalse(self.puts)

    def test_exact_destination_and_optimistic_update(self):
        with patch.object(gh, "api", self.fake):
            stated = self.remote.read()
            self.assertEqual(stated.token, self.token)
            self.remote.put(stated, self.token)
            path, payload = self.puts.pop()
            self.assertEqual(path, self.root + "/contents/" + vault.REMOTE_FILE)
            self.assertEqual(payload["sha"], stated.sha)
            self.assertEqual(payload["branch"], "main")
            self.assertEqual(base64.b64decode(payload["content"]), self.token)
            self.assertTrue(payload["committer"]["email"].endswith("@users.noreply.github.com"))
            self.files[0]["sha"] = "d"*40
            with self.assertRaises(ValueError):
                self.remote.put(stated, self.token)
            self.assertFalse(self.puts)

    def test_gh_errors_are_bounded_and_redacted(self):
        sample = uuid4().hex
        failed = subprocess.CompletedProcess([], 1, stdout=sample.encode(), stderr=b"409 " + sample.encode())
        with patch.object(subprocess, "run", return_value=failed) as run:
            with self.assertRaisesRegex(ValueError, "冲突") as error:
                gh.api("user")
            self.assertNotIn(sample, str(error.exception))
            self.assertEqual(run.call_args.args[0][:4], ["gh", "api", "--hostname", "github.com"])
            self.assertNotIn("GH_DEBUG", run.call_args.kwargs["env"])


if __name__ == "__main__":
    unittest.main()
