"""Read-only index tests with disposable, fictional data only."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import methods, techniques


def fixture():
    return dict(schema=1, label="本地样例", items=[
        dict(id="DEMO01", category="布景", title="夜景样板", action="讨论",
             usage="选择方形色块", reason="小样不含纹理",
             sources=["synthetic/alpha.txt:2-5"], checks=["example-9950"]),
        dict(id="DEMO02", category="布景", title="浅色试纸", action="留档",
             usage="记录两个样本", reason="记录纸张厚度",
             sources=["synthetic/beta.txt:8"], checks=[]),
        dict(id="DEMO03", category="标记", title="挂牌次序", action="讨论",
             usage="展示蓝色挂牌", reason="编号尚未补齐",
             sources=["synthetic/gamma.txt:1-9"], checks=["example-9951"])
    ])


class MethodsTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.folder = self.root / "fixture"
        self.folder.mkdir(mode=0o700)
        self.file = self.folder / "methods.json"
        for target in (
            patch.object(methods, "LOCAL", self.file),
            patch.object(techniques, "get", return_value=([
                dict(id="example-9950", title="方格尺"),
                dict(id="example-9951", title="样例卡"),
                dict(id="example-9952", title="不关联")], "样例")),
        ):
            target.start()
            self.addCleanup(target.stop)

    def save(self, value):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.file.write_bytes(raw)
        self.file.chmod(0o600)

    def empty(self, status="invalid"):
        result = methods.search({})
        self.assertEqual(result, dict(status=status, label="", total=0, matched=0,
                                      items=[], categories={}, actions={}, checkTitles={}))

    def test_search_whole_text_and_combine_filters(self):
        self.save(fixture())
        result = methods.search({})
        self.assertEqual((result["status"], result["label"], result["total"], result["matched"]),
                         ("ready", "本地样例", 3, 3))
        self.assertEqual(result["categories"], {"布景": 2, "标记": 1})
        self.assertEqual(result["actions"], {"讨论": 2, "留档": 1})
        self.assertEqual(result["checkTitles"], {"example-9950": "方格尺", "example-9951": "样例卡"})
        for query in ("ＤＥＭＯ０１", "布景 纹理", "方形 夜景", "ALPHA.TXT:2-5", "example-9950", "方格尺"):
            with self.subTest(query=query):
                filtered = methods.search(dict(query=query, category="布景", action="讨论"))
                self.assertEqual(filtered["total"], 3)
                self.assertEqual(filtered["matched"], 1)
                self.assertEqual(filtered["items"], fixture()["items"][:1])
                self.assertEqual(filtered["checkTitles"], {"example-9950": "方格尺"})
        filtered = methods.search(dict(action="留档", category="标记"))
        self.assertEqual((filtered["status"], filtered["total"], filtered["matched"]), ("ready", 3, 0))
        self.assertEqual(filtered["checkTitles"], {})

    def test_missing_pack_and_missing_checklist_are_distinct(self):
        self.empty("missing")
        self.save(fixture())
        with patch.object(techniques, "get", return_value=([], "示例")):
            result = methods.search({"query": "example-9950"})
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["items"][0]["checks"], ["example-9950"])
        self.assertEqual(result["checkTitles"], {})

    def test_read_is_inert_and_tracks_replacement(self):
        data = fixture()
        data["items"][0]["title"] = "<button>样例</button>"
        self.save(data)
        before = self.file.read_bytes(), self.file.stat().st_mtime_ns
        result = methods.search({})
        self.assertEqual(result["items"], data["items"])
        self.assertEqual((self.file.read_bytes(), self.file.stat().st_mtime_ns), before)
        result["items"][0]["checks"].clear()
        self.assertEqual(methods.search({})["items"], data["items"])
        self.save(b"{")
        self.empty()
        self.save(fixture())
        self.assertEqual(methods.search({})["items"], fixture()["items"])
        self.assertEqual(list(self.folder.iterdir()), [self.file])

    def test_invalid_filters_never_open_files(self):
        with patch.object(methods, "_read", side_effect=AssertionError("unexpected read")):
            for value in (None, [], {"source": "other"}, {"path": "test.json"},
                          {"query": 0}, {"query": "a" * 151}, {"action": {}},
                          {"category": []}, {"query": "bad\x00text"}):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    methods.search(value)

    def test_bad_index_has_no_partial_results_or_diagnostics(self):
        valid = fixture()
        broken = [b"\xff", b'{"schema":1,"schema":2}', b"[" * 3000, [],
                  {**valid, "schema": True}, {**valid, "items": []},
                  {**valid, "extra": "unknown"}, {**valid, "label": "\ud800"}]
        for changes in ({"id": "demo01"}, {"id": "../x"}, {"action": False}, {"usage": " "},
                        {"reason": "\n"}, {"checks": "a"}, {"checks": ["extra-123"]},
                        {"checks": ["video-9900", "video-9900"]}, {"checks": [None]},
                        {"sources": []}, {"sources": [0]}, {"sources": ["file.txt:2-1"]},
                        {"sources": ["file.txt:0"]}, {"sources": ["../other.txt:1"]},
                        {"sources": ["/other.txt:1"]}, {"sources": ["https://example.invalid:4"]},
                        {"sources": ["a/./b:3"]}, {"sources": ["a//b:4"]}, {"script": "ignored"}):
            data = deepcopy(valid)
            data["items"][-1].update(changes)
            broken.append(data)
        for index, value in enumerate(broken):
            with self.subTest(index=index):
                self.save(value)
                self.empty()
        self.save(valid)
        with patch.object(methods, "MAX_BYTES", 50):
            self.empty()

    def test_symlinks_hardlinks_permissions_and_non_files_are_refused(self):
        self.save(fixture())
        self.file.chmod(0o644)
        self.empty()
        self.file.chmod(0o600)
        other = self.root / "unrelated"
        os.link(self.file, other)
        self.empty()
        self.file.unlink()
        self.file.symlink_to(other)
        self.empty()
        self.file.unlink()
        self.file.mkdir()
        self.empty()
        self.file.rmdir()
        self.save(fixture())
        alias = self.root / "alias"
        alias.symlink_to(self.folder, target_is_directory=True)
        with patch.object(methods, "LOCAL", alias / self.file.name):
            self.empty()
        self.assertEqual(json.loads(other.read_bytes()), fixture())


class CheckIndexTests(TestCase):
    def test_both_readers_require_private_folder_and_unchanged_unlinked_regular_file(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "index"
            folder.mkdir(mode=0o700)
            sample = {**techniques.EXAMPLES[0], "id": "video-900"}
            path = folder / "checks.json"
            path.write_text(json.dumps([sample]), encoding="utf-8")
            path.chmod(0o600)
            with patch.object(techniques, "LOCAL", path):
                rows, label = techniques.get()
                self.assertEqual((rows, label), ([sample], "本机专项库"))
                rows[0]["tags"].clear()
                self.assertEqual(techniques.get()[0], [sample])
                def denied():
                    rows, label = techniques.get()
                    self.assertEqual(rows, techniques.EXAMPLES)
                    self.assertIn("异常", label)
                folder.chmod(0o755)
                denied()
                folder.chmod(0o700)
                path.chmod(0o640)
                denied()
                path.chmod(0o600)
                duplicate = Path(tmp) / "elsewhere"
                os.link(path, duplicate)
                denied()
                path.unlink()
                path.symlink_to(duplicate)
                denied()
                path.unlink()
                os.mkfifo(path)
                denied()
                path.unlink()
                for raw in (json.dumps([sample]).replace('{"id":', '{"id":"video-111","id":'),
                            json.dumps([{**sample, "unknown": "extra"}]),
                            json.dumps([{**sample, "title": "a\u202eb"}]),
                            json.dumps([{**sample, "tags": ["\ud800"]}]), " " * 2_097_153):
                    path.write_text(raw)
                    path.chmod(0o600)
                    denied()
                path.write_text(json.dumps([sample]))
                self.assertEqual(techniques.get()[0], [sample])
                alias = Path(tmp) / "alias"
                alias.symlink_to(folder, target_is_directory=True)
                with patch.object(techniques, "LOCAL", alias / path.name):
                    denied()
                with patch.object(methods, "LOCAL", folder / "methods.json"):
                    folder.chmod(0o755)
                    self.assertEqual(methods.search({})["status"], "invalid")

    def test_invalid_filters_do_not_read_local_files(self):
        with patch.object(techniques, "get", side_effect=AssertionError("unexpected read")):
            for query in (None, [], {"query": "\ud800"}, {"query": "a" * 151},
                          {"path": "sample"}, {"type": []}, {"query": 3}):
                with self.subTest(query=query), self.assertRaises(ValueError):
                    techniques.search(query)
