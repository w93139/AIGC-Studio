"""Synthetic libraries and disposable keys. Never touch the user's library or GitHub."""
from copy import deepcopy
import json
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    from cryptography.fernet import Fernet
except ImportError:
    raise unittest.SkipTest("安装 requirements-sync.txt 后可运行离线资料换机测试")

import sync
from studio import library_transfer as transfer, methods, techniques, vault


def fixture():
    rows = [
        dict(id="video-112", type="video", title="水珠方向", topic="观察", tags=["水珠", "方向"],
             check="看水珠向哪边滚动", boundary="倒放除外", source="试验册 · 视频 112"),
        dict(id="image-001", type="image", title="纸片数量", topic="排布", tags=[],
             check="核对纸片张数", boundary="遮挡时单独核实", source="试验册 01 · 图片 001"),
    ]
    item = dict(id="DEMO01", category="场景", title="水珠观察", action="讨论", usage="看水珠的落点",
                reason="检查斜面方向", sources=["synthetic/story.md:8-12"], checks=["video-112"])
    return {"checks.json": rows, "methods.json": dict(schema=1, label="试验记录", items=[item])}


@unittest.skipUnless(os.name == "posix", "POSIX permissions and rename required")
class LibraryTransferTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source, self.target = self.root / "第一台", self.root / "第二台"
        self.source.mkdir(mode=0o700)
        self.package = self.root / "试验资料.fernet"
        self.key = self.root / "keys" / "temporary.key"
        vault.make_key(self.key)
        self.box = vault.cipher(self.key)
        self.write(fixture())
        for target in ("sync.account", "sync.PrivateGitHub", "studio.github_sync.api",
                       "studio.snapshot.read", "studio.vault.credentials", "studio.vault.snapshot"):
            guard = patch(target, side_effect=AssertionError("offline only"))
            guard.start()
            self.addCleanup(guard.stop)

    def write(self, data):
        for name in transfer.FILES:
            path = self.source / name
            path.write_text(json.dumps(data[name]), encoding="utf-8")
            path.chmod(0o600)

    def export(self):
        return transfer.export_library(self.source, self.package, self.key)

    def restore(self):
        return transfer.restore_library(self.target, self.package, self.key)

    def put(self, token):
        self.package.write_bytes(token)
        self.package.chmod(0o600)

    def test_document_slug_is_scanned_as_words_only_in_verified_source_location(self):
        data = fixture()
        item = data["methods.json"]["items"][0]
        labels = ["water-drop-motion-direction-after-contact/notes.md:2-8", "demo/mask-shape-method.md:1"]
        item["sources"] = labels
        self.write(data)
        self.export()
        self.restore()
        self.assertEqual(json.loads((self.target / "methods.json").read_bytes())["items"][0]["sources"], labels)
        self.package.unlink()
        for name in ("sk-short-example", "note-sk-short-example", "MASK-"+"A"*40, "b"*45, "sample-12345-"+"a"*25):
            item["sources"] = [name + "/notes.md:2"]
            self.write(data)
            with self.assertRaises(ValueError):
                self.export()
        item.update(sources=labels, reason=labels[0])
        self.write(data)
        with self.assertRaises(ValueError):
            self.export()

    def test_explicit_files_only_roundtrip_and_readers(self):
        for name in ("original.md", "picture.jpg", "project.sqlite", ".api.fernet", "notes.txt"):
            (self.source / name).write_text("not-a-reference")
        (self.source / "synthetic").symlink_to(self.root / "never-read")
        before = {name: (self.source / name).read_bytes() for name in transfer.FILES}
        with patch.object(transfer, "_read", wraps=transfer._read) as reads, \
                patch.object(Path, "iterdir", side_effect=AssertionError("no source scans")), \
                patch.object(Path, "glob", side_effect=AssertionError("no source scans")):
            self.assertIn("未上传", self.export())
            self.assertEqual([call.args[0] for call in reads.call_args_list],
                             [self.source / name for name in transfer.FILES])
        token = self.package.read_bytes()
        self.assertEqual(vault.unseal(self.box, transfer.PURPOSE, token), fixture())
        self.assertNotIn("水珠".encode(), token)
        self.assertEqual(self.package.stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(ValueError, "用途"):
            vault.unpack(self.box, token)
        with self.assertRaises(ValueError):
            self.export()
        self.assertEqual(self.package.read_bytes(), token)
        self.assertIn("未联网", self.restore())
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o700)
        self.assertEqual(set(p.name for p in self.target.iterdir()), set(transfer.FILES))
        for name in transfer.FILES:
            path = self.target / name
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.stat().st_nlink, 1)
            self.assertEqual(json.loads(path.read_bytes()), fixture()[name])
            self.assertEqual(before[name], (self.source / name).read_bytes())
        with patch.object(techniques, "LOCAL", self.target / "checks.json"), \
                patch.object(methods, "LOCAL", self.target / "methods.json"):
            self.assertEqual(techniques.search({})["total"], 2)
            self.assertEqual(methods.search({"query": "水珠方向"})["checkTitles"], {"video-112": "水珠方向"})

    def test_cli_never_constructs_remote_or_loads_workspace(self):
        args = SimpleNamespace(action="library-export", library=self.source, file=self.package,
                               key=self.key, data=self.root / "unused", owner=None)
        self.assertIn("未上传", sync.execute(args))
        args.action, args.library = "library-restore", self.target
        self.assertIn("未联网", sync.execute(args))
        self.assertFalse(args.data.exists())
        self.assertEqual(transfer._load(self.target), fixture())

    def run_menu(self, root, replies):
        args = SimpleNamespace(action="menu", data=self.root / "unused", key=self.key, owner=None)
        output = StringIO()
        with patch.object(sync, "ROOT", root), patch.object(sync, "interactive"), \
                patch("builtins.input", side_effect=[*replies, "0"]), patch("sys.stdout", output):
            sync.menu(args)
        self.assertEqual(args.action, "menu")
        self.assertFalse(args.data.exists())
        value = output.getvalue()
        self.assertNotIn(self.key.read_text().strip(), value)
        self.assertNotIn("水珠", value)
        return value

    def test_finder_escaped_parentheses_without_spaces(self):
        path = self.root / "测试(备份)"
        path.mkdir()
        escaped = str(path).replace("(", "\\(").replace(")", "\\)")
        with patch("builtins.input", return_value=escaped):
            self.assertEqual(sync.folder_input("路径"), path)

    def test_menu_roundtrip_with_finder_paths_and_no_remote(self):
        machine = self.root / "本机"
        machine.mkdir()
        self.source.rename(machine / "local")
        folder = self.root / "带 走"
        folder.mkdir()
        text = self.run_menu(machine, ["12", str(folder).replace(" ", "\\ ")])
        self.assertIn("未上传", text)
        package, = folder.iterdir()
        self.assertEqual(package.suffix, ".fernet")
        self.assertIn(str(package), text)
        self.assertNotIn("水珠".encode(), package.read_bytes())
        other = self.root / "新机"
        other.mkdir()
        result = self.run_menu(other, ["13", '"' + str(package) + '"'])
        self.assertIn("未联网", result)
        self.assertEqual(transfer._load(other / "local"), fixture())
        self.assertIn("本机已有资料", self.run_menu(other, ["13"]))
        self.assertEqual(transfer._load(other / "local"), fixture())

    def test_menu_cancel_missing_pack_and_wrong_target_do_not_initialize_workspace(self):
        machine = self.root / "new"
        machine.mkdir()
        for steps, note in ((["12", "0"], "已取消"), (["13", "0"], "已取消"),
                            (["12", str(self.package)], "保存文件夹"),
                            (["13", str(self.package)], "未找到"),
                            (["12", str(self.root)], "未找到")):
            with self.subTest(label=note):
                self.assertIn(note, self.run_menu(machine, steps))
                self.assertEqual(list(machine.iterdir()), [])
                self.assertEqual(list(self.root.glob("*.fernet")), [])
        (machine / "local").symlink_to(self.root / "absent")
        self.assertIn("目标不可用", self.run_menu(machine, ["13"]))
        self.assertFalse((self.root / "absent").exists())

    def test_cli_parsing_new_and_empty_targets(self):
        self.target.mkdir(mode=0o700)
        for action, directory in (("library-export", self.source), ("library-restore", self.target)):
            proc = subprocess.run([sys.executable, "-B", sync.__file__, "--key", str(self.key),
                                   "--data", str(self.root / "unused"), action, str(self.package),
                                   "--library", str(directory)], text=True, capture_output=True, timeout=10,
                                  env={"PATH": "/usr/bin:/bin", "HOME": str(self.root)})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn("水珠", proc.stdout)
            self.assertNotIn(self.key.read_text().strip(), proc.stdout)
        self.assertEqual(transfer._load(self.target), fixture())

    def test_authenticated_package_still_requires_complete_and_exact_schema(self):
        data = fixture()
        for bad in (None, [], {}, {"checks.json": data["checks.json"]}, {**data, "extra": "unused"}):
            self.put(vault.seal(self.box, transfer.PURPOSE, bad))
            with self.assertRaises(ValueError):
                self.restore()
            self.assertFalse(self.target.exists())
        self.package.unlink()
        for field, change in [
            ("check", {"raw": "not allowed"}), ("check", {"type": "image"}),
            ("check", {"tags": ["x" * 61]}), ("check", {"boundary": "\u200bhidden"}),
            ("check", {"source": "API_KEY: sample"}), ("check", {"title": "data:image/png;base64,YQ=="}),
            ("check", {"tags": ['{"api_key": "fictional"}']}), ("method", {"reason": "令牌”＝sample"}),
            ("method", {"checks": ["image-999"]}), ("method", {"checks": ["example-001"]}),
            ("method", {"sources": ["../secret.md:1"]}), ("method", {"usage": "密码：sample"}),
            ("method", {"reason": "Bearer example"}), ("method", {"info": "not allowed"}),
            ("index", {"schema": True}), ("index", {"items": []}), ("index", {"extra": False}),
        ]:
            with self.subTest(field=field, keys=list(change)):
                bad = deepcopy(data)
                index = bad["methods.json"]
                row = {"check": bad["checks.json"][0], "method": index["items"][0], "index": index}[field]
                row.update(change)
                self.write(bad)
                with self.assertRaises(ValueError):
                    self.export()
                self.assertFalse(self.package.exists())
                self.put(vault.seal(self.box, transfer.PURPOSE, bad))
                with self.assertRaises(ValueError):
                    self.restore()
                self.assertFalse(self.target.exists())
                self.package.unlink()

    def test_missing_duplicate_invalid_growing_or_oversize_input_fails_closed(self):
        file = self.source / "methods.json"
        file.unlink()
        with self.assertRaisesRegex(ValueError, "路径及权限"):
            self.export()
        for raw in (b"", b"\xff", b'{"schema":1,"schema":1}', b"[" * 3000, b" " * (transfer.MAX_FILE + 1)):
            file.write_bytes(raw)
            file.chmod(0o600)
            with self.assertRaises(ValueError):
                self.export()
        self.write(fixture())
        original = transfer._read
        def read(path, limit):
            content = original(path, limit)
            if path == file:
                with (self.source / "checks.json").open("ab") as out:
                    out.write(b" ")
            return content
        with patch.object(transfer, "_read", side_effect=read), self.assertRaises(ValueError):
            self.export()
        self.assertFalse(self.package.exists())

    def test_key_or_ciphertext_mismatch_never_creates_target(self):
        data = fixture()
        valid = vault.seal(self.box, transfer.PURPOSE, data)
        for token in (vault.seal(Fernet(Fernet.generate_key()), transfer.PURPOSE, data),
                      vault.seal(self.box, "studio.personal", data), vault.seal(self.box, "studio.api", data),
                      valid[:-5], valid + b"\n", b" " * (transfer.MAX_TOKEN + 1)):
            self.put(token)
            with self.assertRaises(ValueError):
                self.restore()
            self.assertFalse(self.target.exists())

    def test_private_permissions_and_no_aliases_for_inputs_and_outputs(self):
        self.export()
        for path, action in ((self.key, self.restore), (self.package, self.restore)):
            self.reject_aliases(path, action)
        self.package.unlink()
        for name in transfer.FILES:
            self.reject_aliases(self.source / name, self.export)
        self.source.chmod(0o755)
        with self.assertRaises(ValueError):
            self.export()
        self.source.chmod(0o700)
        alias = self.root / "alias"
        alias.symlink_to(self.source)
        with self.assertRaises(ValueError):
            transfer.export_library(alias, self.package, self.key)
        self.package.symlink_to(self.root / "unused")
        with self.assertRaises(ValueError):
            self.export()
        self.package.unlink()
        self.export()
        self.target.symlink_to(self.root / "unused")
        with self.assertRaises(ValueError):
            self.restore()
        self.assertFalse((self.root / "unused").exists())
        self.target.unlink()
        self.target.mkdir(mode=0o700)
        self.target.chmod(0o755)
        with self.assertRaises(ValueError):
            self.restore()
        self.assertFalse(list(self.target.iterdir()))

    def reject_aliases(self, path, action):
        with self.subTest(path=path.name):
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                action()
            path.chmod(0o600)
            alias = self.root / "other"
            os.link(path, alias)
            with self.assertRaises(ValueError):
                action()
            path.unlink()
            path.symlink_to(alias)
            with self.assertRaises(ValueError):
                action()
            path.unlink()
            alias.rename(path)

    def test_package_separation_and_reserved_names(self):
        for package in (self.source / "inside.fernet", self.root / vault.REMOTE_FILE,
                        self.root / vault.TOKEN_FILE, self.root / "Workspace.fernet", self.root / "wrong.txt"):
            with self.assertRaises(ValueError):
                transfer.export_library(self.source, package, self.key)
            self.assertFalse(package.exists())
        with patch.object(transfer, "ROOT", self.root), self.assertRaises(ValueError):
            self.export()
        with self.assertRaises(ValueError):
            sync.execute(SimpleNamespace(action="library-export", library=self.source, key=self.key,
                                         file=self.root / "data" / "inside.fernet", data=self.root / "data"))
        self.assertFalse((self.root / "data").exists())

    def test_nonempty_target_and_late_arrivals_are_preserved(self):
        self.export()
        self.target.mkdir(mode=0o700)
        sentinel = self.target / ".hidden"
        sentinel.write_text("保留")
        with self.assertRaisesRegex(ValueError, "为空"):
            self.restore()
        self.assertEqual(list(self.target.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_text(), "保留")
        sentinel.unlink()
        rename = os.rename
        def late(src, dst):
            sentinel.write_text("并发保留")
            rename(src, dst)
        with patch.object(os, "rename", side_effect=late), self.assertRaisesRegex(ValueError, "为空"):
            self.restore()
        self.assertEqual(list(self.target.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_text(), "并发保留")

    def test_staging_failure_and_readback_mismatch_never_publish_half_a_pair(self):
        self.export()
        original = vault.write_local
        before = set(self.root.iterdir())
        def write(path, data, **kwargs):
            if path.name == "methods.json":
                raise OSError("simulated disk failure")
            original(path, data, **kwargs)
        with patch.object(vault, "write_local", side_effect=write), self.assertRaises(OSError):
            self.restore()
        self.assertEqual(set(self.root.iterdir()), before)
        with patch.object(transfer, "_load", return_value={}), self.assertRaisesRegex(ValueError, "回读"):
            self.restore()
        self.assertEqual(set(self.root.iterdir()), before)
