"""Offline end-to-end tests using the public CLI and a fresh loopback HTTP process."""
import http.client
import json
from contextlib import contextmanager
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import urlencode

APP = Path(__file__).resolve().parents[1] / "app.py"


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "测试工作台"

    def command(self, directory, *args):
        return [sys.executable, "-B", str(APP), "--offline", "--data", str(directory), *args]

    def cli(self, *args, directory=None, payload=None, ok=True):
        proc = subprocess.run(self.command(directory or self.data, *args), cwd=self.root,
                              input=json.dumps(payload, ensure_ascii=False) if payload is not None else "",
                              text=True, encoding="utf-8", capture_output=True, timeout=15)
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        else:
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
        return proc.stdout.strip()

    def call(self, tool, directory=None, **payload):
        output = self.cli("call", tool, "-", directory=directory, payload=payload)
        return json.loads(output)

    def test_capability_preflight_leaves_a_restore_target_empty(self):
        check = self.call('compare_tools', tools=['generate_video'])
        self.assertFalse(check["comparable"])
        self.assertIsNone(check["both"])
        self.assertEqual(self.call("connector")["status"], "offline")
        self.assertFalse(self.data.exists())

    @contextmanager
    def serve(self, directory=None):
        log = self.root / "startup.log"
        cmd = self.command(directory or self.data, "serve", "--port", "0")
        with log.open("w", encoding="utf-8") as out:
            proc = subprocess.Popen(cmd, cwd=self.root, stdout=out, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and proc.poll() is None:
                    match = re.search(r"http://127\.0\.0\.1:(\d+)/", log.read_text("utf-8"))
                    if match:
                        self.port = int(match[1])
                        self.assertGreater(self.port, 0)
                        self.assertEqual(self.request("/api/health")["app"], "aigc-studio")
                        yield
                        return
                    time.sleep(0.02)
                self.fail("工作台未就绪 " + log.read_text("utf-8"))
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)

    def request(self, path, *, msg=None, status=200, headers=None):
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdr = {}
        body = None
        if msg is not None:
            hdr = {"Origin": f"http://127.0.0.1:{self.port}",
                   "Content-Type": "application/json", "X-Studio": "local"}
            body = json.dumps(msg, ensure_ascii=False).encode("utf-8")
        try:
            client.request("POST" if msg is not None else "GET", path, body, {**hdr, **(headers or {})})
            response = client.getresponse()
            result = json.loads(response.read())
            self.assertEqual(response.status, status, result)
            return result
        finally:
            client.close()

    def action(self, action, payload, **options):
        return self.request("/api/action", msg={"action": action, "payload": payload}, **options)

    def test_origin_host_and_restart(self):
        memory = dict(project="demo", title="听觉约定", body="远处汽笛入画前半秒响起")
        with self.serve():
            before = self.request("/api/state")
            self.assertTrue(all(p["source"] != "qijing" for p in before["projects"]))
            self.request("/api/state", status=403, headers={"Host": "localhost:1"})
            for headers in ({"Origin": "http://127.0.0.1:0"}, {"Host": "127.0.0.1:0"},
                            {"X-Studio": ""}, {"Sec-Fetch-Site": "cross-site"}):
                self.action("memory", memory, status=403, headers=headers)
            self.assertEqual(before, self.request("/api/state"))
            entry = self.action("memory", memory)
            after = self.request("/api/state")
            self.assertEqual(len(after["audit"]), len(before["audit"]) + 1)
            audit = after["audit"][0]
            self.assertEqual((audit["action"], audit["target"], audit["actor"]),
                             ("memory", entry["id"], "导演"))
            context = self.call("context", project="demo")
            self.assertEqual(context["memories"][0]["body"], memory["body"])
        with self.serve():
            self.assertEqual(self.request("/api/state"), after)

    def test_port_reuse_binds_directory_mode_and_source(self):
        from unittest.mock import patch
        import app
        with self.serve():
            origin = f"http://127.0.0.1:{self.port}/"
            scope = self.request("/api/health")["scope"]
            self.assertRegex(scope, r"^[0-9a-f]{32}$")
            self.assertNotIn(str(self.data), json.dumps(self.request("/api/health")))
            before = self.request("/api/state")
            for headers in [{"X-Studio-Scope": "another"}, {"Sec-Fetch-Site": "same-origin"}]:
                self.action("memory", dict(project="demo", title="避免串写", body="不应保存"),
                            headers=headers, status=409)
            self.assertEqual(before, self.request("/api/state", headers={"X-Studio-Scope":scope}))
            def launch(directory, offline=True):
                args = ["app.py", *(["--offline"] if offline else []), "--data", str(directory),
                        "serve", "--port", str(self.port), "--open"]
                with patch.object(sys, "argv", args):
                    app.main()
            with patch.object(app.webbrowser, "open") as open_tab:
                with self.assertRaisesRegex(ValueError,"端口"):
                    launch(self.root / "其他库")
                with self.assertRaisesRegex(ValueError,"端口"):
                    launch(self.data, False)
                with patch.object(app, "scope", return_value="other-code"), self.assertRaisesRegex(ValueError,"端口"):
                    launch(self.data)
                open_tab.assert_not_called()
                launch(self.data)
                open_tab.assert_called_once_with(origin)

    def test_cli_feedback_review_and_export_restore(self):
        pid = self.call("project_create", title="隔离测试", episode="前篇", mode="production",
                        budget=123)["id"]
        episode = self.call("context", project=pid)["episodes"][0]["id"]
        other = self.call("episode_add", project=pid, title="后篇")["id"]
        shot = dict(project=pid, episode=episode, shot="S01")
        self.call("shot_add", **shot, title="雨夜转身")
        self.call("job_add", **shot, key="take-a", label="转身第一版", assetType="video",
                  model="HappyWan", estimated=10)
        fid = self.call("feedback", **shot, job="take-a", verdict="pass", note="节奏准确",
                        evidence="第一版 2 秒处，雷响后才转身", intent="让动作有动机",
                        keep="保留机位", fix="先响雷再回头")["id"]
        cid = self.call("nominate", project=pid, feedback=fid, scene="雨夜 · 声音引导",
                        kind="success", scope="episode", boundary="只用于声响触发动作")["id"]
        decision = dict(project=pid, candidate=cid, state="approved")
        self.cli("call", "decide", "-", payload=decision, ok=False)
        query = {**shot, "scene": "雨夜"}
        self.assertEqual(self.call("context", **query)["experience"], [])
        archive = self.root / "备份.json"
        with self.serve():
            self.action("decide", decision)
            approved = self.call("context", **query)
            self.assertEqual(approved, self.request("/api/context?" + urlencode(query)))
            self.assertEqual([x["id"] for x in approved["experience"]], [cid])
            self.assertEqual(approved["experience"][0]["record"]["id"], fid)
            for other_query in (dict(project=pid, episode=other, scene="雨夜"),
                                dict(project=pid, episode=episode, scene="日景"),
                                dict(project="demo", scene="雨夜")):
                self.assertEqual(self.call("context", **other_query)["experience"], [])
            self.cli("export", str(archive))
            exported = self.request("/api/state")
            events = [(a["action"], a["actor"]) for a in exported["audit"]]
            for expected in (("nominate", "Codex"), ("feedback", "Codex"),
                             ("decide", "导演"), ("export", "本机命令")):
                self.assertIn(expected, events)
            self.action("decide", {**decision, "state": "revoked", "reason": "只验证存档隔离"})
            self.assertEqual(self.call("context", **query)["experience"], [])
        restored = self.root / "已恢复"
        restored.mkdir()
        self.cli("restore", str(archive), str(restored))
        self.assertEqual(self.call("context", directory=restored, **query), approved)
        with self.serve(restored):
            self.assertEqual(self.request("/api/state"), exported)
        self.assertEqual(self.call("context", **query)["experience"], [])


if __name__ == "__main__":
    unittest.main()
