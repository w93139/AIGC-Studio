"""Offline protocol and sandbox tests. No registered command, login, or remote run."""
from contextlib import ExitStack, nullcontext
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from studio import connector


def tool(name, **properties):
    return dict(name=name, inputSchema=dict(type="object", properties=properties))


def schemas():
    return [
        tool("canvas_status", query=dict(type="string"), run=dict(type="string"),
             progressOnly=dict(type="boolean", default=False), verify=dict(type="boolean", default=False)),
        tool("generate_video", model=dict(enum=["New Video 3.1", "sk-hidden-123456789101234", "https://private"]),
             seconds=dict(minimum=4, maximum=16), ratio=dict(enum=["16:9", "bogus"]),
             referenceImages=dict(maxItems=20)),
        tool("generate_images", items=dict(items=dict(properties=dict(model=dict(enum=["Line Art 3"]),
                                                                      ratio=dict(enum=["4:3"]),
                                                                      references=dict(maxItems=8))))),
        tool("badcases", category=dict(enum=["motion", "lip_sync", "https://private"])),
        tool("future_tool"),
    ]


def init():
    return dict(protocolVersion=connector._PROTOCOL, capabilities=dict(tools={}),
                serverInfo=dict(name="qijing-personal", version="2.9.1"))


def reply(sequence, **result):
    return dict(jsonrpc="2.0", id=sequence, result=result)


def history(*rows):
    return reply(6, content=[dict(type="text", text=json.dumps(dict(recent=rows)))])


class Wire:
    def __init__(self, *frames):
        self.frames, self.sent = list(frames), []

    def send(self, data):
        self.sent.append(json.loads(data) if data.startswith(b"{") else data)

    def read(self):
        return self.frames.pop(0)


class ConnectorTests(unittest.TestCase):
    def setUp(self):
        self.report = connector._report("limited", "pending")
        self.install = (Path("/unused"), Path("/unused/node"), "2.9.1", "12" * 32)
        with connector._lock:
            connector._cache.clear()

    def test_offline_does_not_probe_or_read_db(self):
        from app import call
        with patch("studio.snapshot.read", side_effect=AssertionError), patch.object(connector, "_installed",
                                                                                    side_effect=AssertionError):
            self.assertEqual(connector.inspect(False)["status"], "offline")
            self.assertEqual(call(SimpleNamespace(live=False), "connector", {})["status"], "offline")
            for args in ({"tool": "generate_video"}, {"query": "test"}, {"progressOnly": True},
                         {"command": "external"}, {"run": "test"}, {"path": "/tmp"}):
                with self.assertRaisesRegex(ValueError, "不接受"):
                    call(SimpleNamespace(live=True), "connector", args)

    def test_source_open_rejects_untrusted_files_and_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            entry = folder / "entry.mjs"
            entry.write_text("demo")
            self.assertEqual(connector._source(entry), b"demo")
            alias = folder / "alias"
            alias.symlink_to(entry)
            with self.assertRaises(ValueError):
                connector._source(alias)
            alias.unlink()
            os.link(entry, alias)
            with self.assertRaises(ValueError):
                connector._source(entry)
            alias.unlink()
            entry.chmod(0o666)
            with self.assertRaises(ValueError):
                connector._source(entry)
            entry.chmod(0o600)
            entry.write_bytes(b"*" * 2 ** 20)
            with self.assertRaises(ValueError):
                connector._source(entry)

    def test_pipe_budget_includes_prior_frames_and_handles_timeout_eof_and_invalid_json(self):
        for data, error in [(b"", ValueError), (b"{}", ValueError), (b"[]\n", ValueError),
                            (b"x\n", ValueError), (b"{}\n{}\n", ValueError), (None, TimeoutError)]:
            with self.subTest(data=data), ExitStack() as stack:
                reader, writer = os.pipe()
                stdout = stack.enter_context(os.fdopen(reader, "rb"))
                stdin = stack.enter_context(os.fdopen(writer, "wb", buffering=0))
                wire = connector._Wire(SimpleNamespace(stdout=stdout, stdin=stdin))
                wire.left = 5
                if data is not None:
                    wire.send(data)
                    stdin.close()
                else:
                    wire.deadline = 0
                with self.assertRaises(error):
                    wire.read()

    def test_only_the_local_no_argument_route_can_be_called(self):
        tools = schemas()
        wire = Wire(reply(1, **init()), reply(2, tools=tools[:2], nextCursor="page2"),
                    reply(3, tools=tools[2:]), history())
        self.assertEqual(connector._discover(wire, self.install[2], self.report), [])
        self.assertEqual([v["method"] for v in wire.sent], ["initialize", "notifications/initialized",
                                                            "tools/list", "tools/list", "tools/call"])
        self.assertEqual(wire.sent[-1]["params"], {"name": "canvas_status", "arguments": {}})
        self.assertEqual(self.report["models"], {"image": ["Line Art 3"], "video": ["New Video 3.1"]})
        self.assertEqual(self.report["limits"], dict(minSeconds=4, maxSeconds=16, imageReferences=8,
                                                     videoReferences=20, ratios=["16:9"], imageRatios=["4:3"]))
        self.assertEqual(self.report["issueCategories"], ["motion", "lip_sync"])
        self.assertTrue(self.report["progressOnly"])
        self.assertIn("future_tool", self.report["tools"])
        self.assertNotIn("private", json.dumps(self.report))

    def test_new_or_nonlocal_defaults_and_required_run_block_calls(self):
        for key, value in (("progressOnly", True), ("run", "private"), ("newNetworkAction", False),
                           ("resumeLogin", True), ("required", ["run"]), ("default", {"verify": True})):
            tools = schemas()
            status = tools[0]["inputSchema"]
            if key in ("required", "default"):
                status[key] = value
            else:
                status["properties"].setdefault(key, {"type": "boolean"})["default"] = value
            wire = Wire(reply(1, **init()), reply(2, tools=tools))
            self.assertFalse(connector._discover(wire, self.install[2], self.report))
            self.assertEqual(wire.sent[-1]["method"], "tools/list")
            self.assertEqual(self.report["status"], "limited")

    def test_new_catalog_names_do_not_change_the_call_allowlist(self):
        valid = ["download-asset", "project.media_v2.list", "preview_very_long_attachment_list"]
        hidden = ["bad..name", "bad/name", ".alias", "bad-", "sk-hidden-123456789101234",
                  "www.private", "a" * 36, "v." * 32 + "x", None, 123]
        tools = schemas() + [tool(name) for name in valid + hidden]
        tools[0]["annotations"] = {"readOnlyHint": True, "openWorldHint": False, "destructiveHint": False}
        tools[1]["annotations"] = {"openWorldHint": True, "destructiveHint": True}
        wire = Wire(reply(1, **init()), reply(2, tools=tools), history())
        self.assertEqual(connector._discover(wire, self.install[2], self.report), [])
        self.assertEqual(self.report["tools"], [t["name"] for t in schemas()] + valid)
        self.assertEqual([f["params"] for f in wire.sent if f["method"] == "tools/call"],
                         [dict(name="canvas_status", arguments={})])
        for alias in ("canvas.status", "canvas-status", "Canvas_status"):
            with self.subTest(alias=alias):
                renamed = dict(tools[0], name=alias)
                wire = Wire(reply(1, **init()), reply(2, tools=[renamed]))
                self.assertFalse(connector._discover(wire, self.install[2], self.report))
                self.assertEqual(wire.sent[-1]["method"], "tools/list")
                self.assertIn("快照", self.report["message"])

    def test_unsafe_history_hints_discard_charges_and_do_not_call_any_tool(self):
        for hints in ({"readOnlyHint": False}, {"readOnlyHint": 1}, {"destructiveHint": True},
                      {"destructiveHint": 0}, {"openWorldHint": True}, {"openWorldHint": None},
                      {"readOnlyHint": True, "destructiveHint": True}, {"readOnlyHint": True, "openWorldHint": True},
                      "invalid", [], None):
            with self.subTest(hints=hints):
                tools = schemas()
                tools[0]["annotations"] = hints
                wire = Wire({"charges": [[2, 0]]}, reply(1, **init()),
                            reply(2, tools=tools[1:], nextCursor="more"), reply(3, tools=tools[:1]))
                with patch.object(connector, "_open", return_value=nullcontext(wire)), \
                        patch.object(connector, "_installed", return_value=self.install):
                    report, charges = connector._probe(self.install, b"[{}]", [{}])
                self.assertEqual([v["method"] for v in wire.sent[1:]],
                                 ["initialize", "notifications/initialized", "tools/list", "tools/list"])
                self.assertEqual((report["status"], report["history"]["checked"], charges), ("limited", 0, []))
                self.assertIn("只读", report["message"])
                self.assertIn("快照", report["message"])

    def test_complex_defaults_and_unbounded_tool_pages_never_reach_history(self):
        for name, extra in (("run", {"allOf": [{"default": "private"}]}),
                            ("progressOnly", {"$ref": "#/local"}), ("verify", {"const": True}),
                            (None, {"additionalProperties": True}), (None, {"dependentSchemas": {}})):
            tools = schemas()
            schema = tools[0]["inputSchema"]
            (schema["properties"][name] if name else schema).update(extra)
            wire = Wire(reply(1, **init()), reply(2, tools=tools))
            self.assertFalse(connector._discover(wire, self.install[2], self.report))
            self.assertEqual(wire.sent[-1]["method"], "tools/list")
        for pages in ([reply(2, tools=[tool("fake")] * 101)],
                      [reply(i, tools=[], nextCursor="more") for i in range(2, 6)]):
            wire = Wire(reply(1, **init()), *pages)
            with self.assertRaises(ValueError):
                connector._discover(wire, self.install[2], self.report)
            self.assertEqual(wire.sent[-1]["method"], "tools/list")

    def test_bad_server_id_version_protocol_and_duplicate_tools_are_rejected(self):
        a = init()
        b = deepcopy(a)
        b["serverInfo"]["name"] = "unrelated"
        c = deepcopy(a)
        c["serverInfo"]["version"] = "2.9.0"
        d = dict(a, protocolVersion="unknown")
        for msg in (reply(1, **b), reply(1, **c), reply(1, **d), reply(3, **a)):
            wire = Wire(msg)
            with self.assertRaises(ValueError):
                connector._discover(wire, self.install[2], self.report)
            self.assertEqual(len(wire.sent), 1)
        wire = Wire(reply(1, **a), reply(2, tools=schemas() + [tool("canvas_status")]))
        with self.assertRaises(ValueError):
            connector._discover(wire, self.install[2], self.report)

    def test_unexpected_history_and_incompatible_budget_fall_back(self):
        row = dict(id="p0", jobs=[dict(key="v0", phase="saving", settlement={"phase": "done"})], workflowMode="legacy")
        current = dict(run="p0", workflowMode="legacy", source="local",
                       jobs=[dict(key="v0", phase="done", localPhase="saving", needsWriteBack=True)])
        wrong = dict(current, run="wrong")
        self.assertTrue(connector._matches(row, current))
        self.assertFalse(connector._matches(row, dict(current, jobs=[dict(key="v0", phase="done")])))
        for candidate, charges in ((wrong, [[2, 0]]), (current, None), (current, [])):
            wire = Wire({"charges": charges}, reply(1, **init()), reply(2, tools=schemas()), history(candidate))
            with patch.object(connector, "_open", return_value=nullcontext(wire)), \
                    patch.object(connector, "_installed", return_value=self.install):
                report, result = connector._probe(self.install, b"[]", [row])
            self.assertEqual(report["status"], "limited")
            self.assertEqual(result, [])
            self.assertEqual(report["history"]["matches"], int(candidate == current))

    def test_bounded_cache_and_update_invalidation(self):
        with patch.object(connector, "_installed", return_value=self.install) as find, \
                patch.object(connector, "_probe", return_value=(self.report, [])) as probe:
            value, _ = connector.discover([])
            value["tools"].append("foreign")
            self.assertNotIn("foreign", connector.discover([])[0]["tools"])
            self.assertEqual(probe.call_count, 1)
            connector.discover([{}])
            self.assertEqual(probe.call_count, 2)
            find.return_value = (*self.install[:3], "99" * 32)
            connector.discover([{}])
            self.assertEqual(probe.call_count, 3)
            with patch.object(connector, "_LIMIT", 1):
                self.assertEqual(connector.discover([{}])[0]["status"], "unavailable")
            self.assertEqual(probe.call_count, 3)

    def test_failed_probe_expires_and_never_reuses_earlier_costs(self):
        ok = dict(self.report, status="ready")
        with patch.object(connector, "_installed", return_value=self.install) as found, \
                patch.object(connector, "_probe", side_effect=[(ok, [[1, 0]]), TimeoutError, (ok, [[5, 0]])]) as probe, \
                patch.object(connector.time, "monotonic", return_value=1) as tick:
            self.assertEqual(connector.discover([{}])[1], [[1, 0]])
            found.return_value = (*self.install[:3], "99" * 32)
            self.assertEqual(connector.discover([{}])[1], [])
            tick.return_value = 5
            self.assertEqual(connector.discover([{}])[0]["status"], "unavailable")
            self.assertEqual(probe.call_count, 2)
            tick.return_value = 7
            self.assertEqual(connector.discover([{}])[1], [[5, 0]])
            self.assertEqual(probe.call_count, 3)

    def test_errors_are_sanitized_and_broken_snapshot_is_never_authority(self):
        with patch.object(connector, "_installed", return_value=self.install), \
                patch.object(connector, "_open", side_effect=TimeoutError("private /Users/secret")):
            report, charges = connector.discover([])
            self.assertEqual(report["status"], "unavailable")
            self.assertNotIn("private", json.dumps(report))
            self.assertFalse(charges)
        with patch.object(connector, "_installed", return_value=None):
            self.assertEqual(connector.discover([])[0]["status"], "unavailable")

    @unittest.skipUnless(sys.platform == "darwin" and connector._SANDBOX.is_file(), "macOS sandbox only")
    def test_end_to_end_fake_mcp_rejects_writes_and_receives_no_private_parent_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "fake client"
            for directory in ("lib", "skills/goodcase-qijing", "node_modules/@modelcontextprotocol/sdk", "node_modules/zod"):
                (root / directory).mkdir(parents=True)
            link = root.parent / "link"
            link.symlink_to(root / "skills/goodcase-qijing")
            for package in ("@modelcontextprotocol/sdk", "zod"):
                (root / "node_modules" / package / "package.json").write_text("{}")
            (root / "package.json").write_text(json.dumps(init()["serverInfo"]))
            (root / "lib/store.mjs").write_text("""
export class Store {
  constructor(){ throw Error('production store started') }
  recent(){return this.db.prepare('SELECT data FROM runs ORDER BY seq DESC').all().map(({data})=>{
    const {id,jobs,workflowMode} = JSON.parse(data)
    return {run:id,jobs,workflowMode,source:'local'}
  })}
}""")
            (root / "lib/bridge.mjs").write_text("export class Bridge { constructor(){throw Error('unexpected bridge')} }")
            demo_costs = """
export function budgetUsage(run) {
  if(run.id) return {spent:4,reserved:11}
  const paid = run.jobs.find(j => j.phase==='done')
  const pending = run.jobs.find(j => j.phase==='pending')
  return {spent:Math.max(run.usage.totalCredits-run.initial,paid?.estimated || 0), reserved:pending?.reserve || 0}
}"""
            (root / "lib/generate.mjs").write_text(demo_costs)
            (root / "lib/helper.mjs").write_text("""
import { Store } from './store.mjs'
import { Bridge } from './bridge.mjs'
new Store()
new Bridge()
""")
            (root / "private.txt").write_text("test")
            (root / "lib/alias.txt").symlink_to(root / "private.txt")
            program = """
import { Store } from './lib/store.mjs'
import { Bridge } from './lib/bridge.mjs'
import './lib/helper.mjs'
import { createInterface } from 'node:readline'
import { readFileSync, writeFileSync } from 'node:fs'
if(process.env.STUDIO_SECRET_TEST || process.env.HOME!=='/nonexistent')throw Error('env leaked')
if(process.permission.has('fs.write') || process.permission.has('child'))throw Error('permissions')
if(parseInt(process.versions.node)>=26 && process.permission.has('net')) throw Error('network permission')
let refused = 0
try { readFileSync(new URL('./private.txt',import.meta.url)) } catch { refused++ }
try { readFileSync(new URL('./lib/alias.txt',import.meta.url)) } catch { refused++ }
try { writeFileSync(new URL('./forbidden.txt',import.meta.url), 'forbidden') } catch { refused++ }
if(refused!==3) throw Error('unexpected access')
const store = new Store()
new Bridge()
for await (const line of createInterface({input:process.stdin})){
  const {id,method,params}=JSON.parse(line)
  let result
  if(method==='initialize')result=INIT
  else if(method==='notifications/initialized')continue
  else if(method==='tools/list')result={tools:TOOLS}
  else if(method==='tools/call' && params.name==='canvas_status' && Object.keys(params.arguments).length===0)
    result={content:[{type:'text',text:JSON.stringify({recent:store.recent()})}]}
  else throw Error('unexpected call')
  process.stdout.write(JSON.stringify({jsonrpc:'2.0',id,result})+'\\n')
}
""".replace("INIT", json.dumps(init())).replace("TOOLS", json.dumps(schemas()))
            entry = root / "server.mjs"
            entry.write_text(program)
            with patch.object(connector, "_LINK", link), patch.dict("os.environ", {"STUDIO_SECRET_TEST": "blocked"}):
                if not connector._installed():
                    self.skipTest("Node is not installed")
                rows = [dict(id="p0", workflowMode="legacy", jobs=[dict(key="v0", phase="pending")])]
                first, charges = connector.discover(rows)
                self.assertEqual(first["status"], "ready")
                self.assertEqual(charges, [[4, 11]])
                self.assertEqual(first["history"], dict(matches=1, checked=1, jobs=1))
                entry.write_text(program.replace("New Video 3.1", "New Video 3.2").replace("future_tool", "new_release"))
                (root / "lib/generate.mjs").write_text(demo_costs.replace("spent:4,reserved:11", "spent:7,reserved:2"))
                second, updated = connector.discover(rows)
                self.assertNotEqual(first["fingerprint"], second["fingerprint"])
                self.assertEqual(second["models"]["video"], ["New Video 3.2"])
                self.assertIn("new_release", second["tools"])
                self.assertEqual(updated, [[7, 2]])
                self.assertFalse((root / "forbidden.txt").exists())
                self.assertEqual((root / "private.txt").read_text(), "test")
                (root / "lib/generate.mjs").write_text("export const budgetUsage=()=>({spent:4,reserved:11})")
                broken, costs = connector.discover(rows)
                self.assertEqual((broken["status"], costs), ("limited", []))
                entry.write_text(program.replace("const store =", "await new Promise(()=>setTimeout(()=>{},30000)); const store ="))
                with patch.object(connector, "_TIMEOUT", .25), \
                        patch.object(connector.subprocess, "Popen", wraps=connector.subprocess.Popen) as launched:
                    self.assertEqual(connector.discover(rows)[0]["status"], "unavailable")
                    self.assertEqual(launched.call_count, 1)
                    self.assertEqual(launched.call_args.args[0][0], str(connector._SANDBOX))
                with patch.object(connector, "_SANDBOX", root / "absent"), \
                        patch.object(connector.subprocess, "Popen", side_effect=AssertionError):
                    self.assertEqual(connector.discover(rows)[0]["status"], "unavailable")
                entry.chmod(0o666)
                self.assertEqual(connector.discover(rows)[0]["status"], "unavailable")

    def test_installed_contract_when_available(self):
        try:
            target = connector._installed()
        except (OSError, ValueError, RuntimeError):
            target = None
        if not target:
            self.skipTest("No locally supported installation")
        rows = [dict(id="p0", workflowMode="explore", usage={"totalCredits": 2}, initial=2, jobs=[
            dict(key="v0", phase="done", estimated=4, reserve=11),
            dict(key="v1", phase="pending", estimated=2, reserve=3)])]
        report, charges = connector.discover(rows)
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["version"], target[2])
        self.assertIn("canvas_status", report["tools"])
        self.assertEqual(report["history"]["matches"], 1)
        self.assertEqual(charges, [[4, 3]])
        many = [dict(id=f"p{i}", workflowMode="explore", usage={"totalCredits": 20}, initial=10,
                     jobs=[dict(key=f"v{j}", phase="pending", reserve=1, estimated=3) for j in range(200)])
                for i in range(12)]
        report, charges = connector.discover(many)
        self.assertEqual(report["history"], dict(matches=10, checked=10, jobs=2000))
        self.assertEqual(charges, [[10, 200]] * len(many))


class InterfaceProjectionTests(unittest.TestCase):
    def test_signatures_and_labels_do_not_reflect_parameter_values(self):
        shape = dict(properties=dict(apiKey=dict(default="private input"), scene=dict(type="number"),
                       items=dict(items=dict(properties=dict(model=dict(type="string"), secret=dict(type="string")),
                                             required=["model"])), key=dict(description="private link")),
                     required=["scene", "apiKey"])
        first = connector._interface(shape)
        self.assertEqual(first["fields"], ["items", "items[].model", "key", "scene"])
        self.assertEqual(first["required"], ["items[].model", "scene"])
        self.assertNotIn("private", json.dumps(first))
        reordered = {k:shape[k] for k in reversed(shape)}
        self.assertEqual(connector._interface(reordered), first)
        shape["properties"]["scene"]["type"] = "string"
        self.assertNotEqual(connector._interface(shape)["signature"], first["signature"])

    def test_compare_supplied_host_list_never_dispatches_or_persists(self):
        report = dict(status="ready", version="1.0.0", tools=["new_tool", "shared"])
        with patch.object(connector, "inspect", return_value=report) as inspect:
            for invalid in (None, [], {}, dict(tools="name"), dict(tools=["a","a"]), dict(tools=["exec/run"]),
                            dict(tools=["shared"], command="execute"), dict(tools=[None])):
                with self.assertRaises(ValueError):
                    connector.compare_tools(invalid, live=True)
            inspect.assert_not_called()
            result = connector.compare_tools({"tools":["old_tool","shared"]}, live=True)
            self.assertEqual(result["both"], ["shared"])
            self.assertEqual(result["installedOnly"], ["new_tool"])
            self.assertEqual(result["sessionOnly"], ["old_tool"])
            inspect.assert_called_once_with(True)
            self.assertEqual(report["tools"], ["new_tool", "shared"])


if __name__ == "__main__":
    unittest.main()
