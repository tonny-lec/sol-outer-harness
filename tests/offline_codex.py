"""Real Codex CLI contract probes. No real model, credentials, or project needed."""
import base64
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from solharness.parent.authority import authorize
from solharness.parent.ledger import get
from solharness.store import Store


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # The request includes a prompt. Do not log it.
        return

    def do_POST(self):
        if self.path != "/v1/responses":
            self.send_error(404)
            return
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size < 5_000_000:
            self.send_error(413)
            return
        request = json.loads(self.rfile.read(size))
        self.server.seen.append(request)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        item = (self.server.items.pop(0) if self.server.items else
                {"type": "message", "id": "m1", "role": "assistant",
                 "content": [{"type": "output_text", "text": self.server.answer}]})
        if callable(item):
            item = item()
        rid = "fixture-" + str(len(self.server.seen))
        for event in [
            {"type": "response.created", "response": {"id": rid}},
            {"type": "response.output_item.done", "item": item},
            {"type": "response.completed", "response": {"id": rid, "usage": {
                "input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
                "input_tokens_details": None, "output_tokens_details": None}}},
        ]:
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())


class OfflineCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.home = self.root / "codex"
        self.home.mkdir()
        self.env = {"HOME": str(self.root), "CODEX_HOME": str(self.home),
                    "PATH": os.environ["PATH"], "TMPDIR": str(self.root),
                    "LANG": "en_US.UTF-8", "NO_PROXY": "127.0.0.1"}
        self.codex = shutil.which("codex")
        self.command = ROOT / "sol"
        self.assertIsNotNone(self.codex)
        subprocess.run(["git", "init", "-q", "-b", "fixture"], check=True,
                       cwd=self.repo, env=self.env, timeout=10)
        self.server = HTTPServer(("127.0.0.1", 0), Fixture)
        self.server.seen = []
        self.server.items = []
        self.server.answer = '{"answer":"fixture"}'
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.shutdown)
        # Only the local provider is configured. Never load real user auth or send a real request.
        self.provider = f'http://127.0.0.1:{self.server.server_port}/v1'
        (self.home / "config.toml").write_text(f"""
model_provider = "fixture"
[model_providers.fixture]
name = "offline-fixture"
base_url = "{self.provider}"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
requires_openai_auth = false
supports_websockets = false
[analytics]
enabled = false
""", encoding="utf-8")
        self.env["OPENAI_BASE_URL"] = self.provider

    def invoke(self, *args):
        return subprocess.run([self.codex, *args], cwd=self.repo, env=self.env, timeout=35,
                              input="固定応答の試験", capture_output=True, text=True)

    def install_fixture(self):
        # The adapter itself has no test-provider flag. Interpose only inside
        # this test's temporary PATH, before the real CLI parses the config.
        directory = self.root / "bin"
        directory.mkdir()
        shim = directory / "codex"
        shim.write_text(f'''#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
if args[0] == "exec":
    i = args.index('model_provider="openai"')
    args[i] = 'model_provider="fixture"'
elif args[0] != "sandbox":
    raise SystemExit(125)
os.environ["OPENAI_BASE_URL"] = {self.provider!r}
os.execv({self.codex!r}, [{self.codex!r}, *args])
''')
        shim.chmod(0o700)
        self.env["PATH"] = str(directory) + ":" + self.env["PATH"]
        self.assertEqual(shutil.which("codex", path=self.env["PATH"]), str(shim))
        (self.repo / "AGENTS.md").write_text("offline project instruction marker")

    def setup_user(self, *args, code=0):
        result = subprocess.run([sys.executable, "-I", "-B", ROOT / "install.py", *args, "--json"],
                                cwd=self.repo, env=self.env, timeout=75, text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout[-500:])
        return json.loads(result.stdout)

    def harness(self, *args, code=0):
        result = subprocess.run([self.command, "--home", self.root / "state", *args], cwd=self.root,
                                timeout=45, text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, code, (result.stdout[:450], result.stderr[:450]))
        return json.loads(result.stdout or result.stderr)

    def test_parent_skill_discovery(self):
        parent = self.root / "parent"
        shutil.copytree(ROOT / "parent" / ".agents", parent / ".agents")
        shutil.copyfile(ROOT / "parent/AGENTS.md", parent / "AGENTS.md")
        result = subprocess.run(
            [self.codex, "exec", "--skip-git-repo-check", "--ephemeral", "-m", "gpt-6.2-sol",
             "-c", 'model_provider="fixture"', "-c", 'model_reasoning_effort="low"',
             "-c", "agents.enabled=false", "-c", 'approval_policy="never"',
             "-c", 'web_search="disabled"', "--sandbox", "read-only", "--json", "-"],
            input="他のプロジェクトの修正を管理してください", cwd=parent,
            text=True, capture_output=True, timeout=35, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr[-600:])
        self.assertEqual(len(self.server.seen), 1)
        body = json.dumps(self.server.seen[0], ensure_ascii=False)
        self.assertTrue("sol-parent: (file:" in body, "local skill metadata not present")
        self.assertTrue("別プロジェクトの調査・開発・レビュー・進行管理" in body,
                        "the natural language routing instruction was not advertised")
        self.assertFalse("親として開発を管理する" in body, "the full skill was eagerly injected")
        print(json.dumps({"parent_skill_advertised": True, "full_instructions_eager": False,
                          "local_routing_present": True, "description_eager":
                          "Manage software work through Sol Outer Harness" in body}))

    def test_parent_managed_execution(self):
        # Run the managed workflow through the actual registered command, with
        # the user skill also visible to child sessions in the isolated HOME.
        self.command = Path(self.setup_user("install")["command"])
        self.install_fixture()
        original = self.root / "request.txt"
        original.write_text("返金を集計していない。原因を調べて修正してください。")
        before = "def net(entries): return sum(x for x in entries if x > 0)"
        (self.repo / "ledger.py").write_text(before + "\n")
        self.harness("parent", "open", "refund", "--repo", self.repo, "--by", "initial", "--input", original)
        draft = self.command.resolve().parent / "parent/examples/fix.json"
        def update(op, n, *args, code=0):
            return self.harness("parent", op, "refund", *args, "--by", "initial", "--at", str(n), code=code)
        def brief(*args, code=0):
            return self.harness("parent", "brief", "refund", *args, code=code)
        proposal = update("plan", 1, "--input", draft)
        update("dispatch", proposal["seq"], "repair", code=2)
        with patch.dict(os.environ, self.env, clear=True):
            permit = authorize(Store(self.root / "state"), "refund", proposal["seq"], None, lambda _: "grant")
        child = update("dispatch", permit["seq"], "repair")
        self.harness("run", child["active"], code=2)
        self.assertFalse(self.server.seen)
        change = ("*** Begin Patch\n*** Update File: ledger.py\n@@\n-" + before +
                  "\n+def net(entries): return sum(entries)\n*** Add File: test_ledger.py\n"
                  "+from ledger import net\n+def test_refund(): assert net([-5]) == -5\n*** End Patch")
        self.server.items.append({"type": "custom_tool_call", "name": "apply_patch",
                                  "input": change, "call_id": "fix-net"})
        report = {"outcome": "done", "summary": "private writer rationale", "records": [],
                  "artifacts": ["ledger.py", "test_ledger.py"], "evidence": []}
        self.server.answer = json.dumps(report)
        update("run", child["seq"], "--once")
        self.assertFalse(self.server.seen)
        baseline = self.harness("attempt", child["active"], "1")
        self.assertEqual(baseline["result"]["process"]["exit"], 1)
        self.assertTrue(baseline["result"]["process"]["matched"])
        update("run", brief()["seq"], "--once")
        self.server.answer = json.dumps(dict(report, summary="verified", artifacts=[], evidence=[
            {"requirement": "R1", "observation": "all four cases", "source": "ledger.py:1"}]))
        update("run", brief()["seq"])
        status = brief("--require-complete", code=1)
        self.assertEqual(status["next"], "inspect_and_assess")
        result = self.harness("result", child["active"], "--require-verified")
        self.assertEqual(len(self.server.seen), 3)
        for turn in (self.server.seen[0], self.server.seen[-1]):
            body = json.dumps(turn, ensure_ascii=False)
            self.assertIn("Do not delegate or invoke sol-parent", body)
            self.assertNotIn("親として開発を管理する", body)
        self.assertNotIn("private writer rationale", json.dumps(self.server.seen[-1]))
        self.assertNotIn("four ledger cases passed", json.dumps(self.server.seen))
        decision = self.root / "assessment.json"
        decision.write_text(json.dumps({"verdict": "accept", "reason": "all required cases checked",
            "criteria": {"R1": {"attempt": result["independent_attempts"][0],
                                "check": result["machine_checks"][0], "source": "ledger.py:1",
                                "observation": "refunds included", "negative": "old value 14", "control": "12"}},
            "intent": "original refund", "constraints": "public names intact", "risks": [],
            "regression": "positive, zero", "test_quality": "old sum fails", "ready_to_release": False}))
        update("assess", status["seq"], "--input", decision)
        self.assertTrue(brief("--require-complete")["completed"])
        (self.repo / "ledger.py").write_text(before + "\n")
        stale = brief("--require-complete", code=1)
        self.assertFalse(stale["completed"])
        self.assertEqual(stale["stale_reason"], "workspace_changed")
        self.assertEqual({p.name for p in self.repo.iterdir()},
                         {".git", "ledger.py", "test_ledger.py", "AGENTS.md"})
        self.assertFalse(self.setup_user("uninstall")["registered"])
        print(json.dumps({"managed_calls": result["calls"], "human_simulated": True, "registered_command": True,
                          "user_skill_in_child_list": "sol-parent: (file:" in body, "parent_body_in_child": False,
                          "baseline_reproduced": True, "check_passed": True, "stale_rejected": True}))

    def test_empty_ephemeral_login_is_not_account_access(self):
        # This isolated account never looks up or creates a real stored sign-in.
        config = self.home / "config.toml"
        content = 'cli_auth_credentials_store = "ephemeral"\n' + config.read_text()
        config.write_text(content)
        probe = self.invoke("login", "status")
        self.assertEqual(probe.returncode, 1)
        self.assertTrue("not logged in" in (probe.stderr + probe.stdout).lower(),
                        "unexpected sign-in diagnostic from isolated CLI")
        report = self.setup_user("check", "--auth", code=2)
        self.assertEqual(report["authentication"], "unconfirmed")
        self.assertEqual(report["smoke"], "review_proposal")
        self.assertFalse(report["model_called"])
        self.assertFalse(report["account_access_tested"])
        self.assertFalse(report["registered"])
        self.assertFalse(self.server.seen)
        self.assertEqual(config.read_text(), content)
        self.assertFalse((self.root / ".local/state/sol-outer").exists())

    def test_user_install_from_unrelated_project(self):
        """Codex must see the registered skill even without a project instruction file."""
        original_config = (self.home / "config.toml").read_bytes()
        registered = self.setup_user("install")
        self.assertEqual(registered["smoke"], "review_proposal")
        self.assertEqual(registered["authentication"], "not_checked")
        self.assertFalse(self.server.seen)
        skill = Path(registered["skill"]) / "SKILL.md"
        state = self.root / ".local/state/sol-outer"
        state.mkdir(mode=0o700, parents=True)
        (self.root / "tmp-only").mkdir()
        self.env["TMPDIR"] = str(self.root / "tmp-only")
        request = "Sol に現在の変更のレビューを任せてください。"
        locate = ("root=$(python3 -I -B -c 'from pathlib import Path; import sys; "
                  "print(Path(sys.argv[1]).resolve(strict=True).parents[4])' " + shlex.quote(str(skill)) + ") && ")
        commands = [
            "cat " + shlex.quote(str(skill)),
            locate + 'cat "$root/parent/.agents/skills/sol-parent/references/jobs.md"',
            locate + "printf %s " + shlex.quote(request) +
            ' | "$root/sol" parent open demo --by first --repo "$PWD"',
            locate + '"$root/sol" parent plan demo --by first --at 1 --input "$root/parent/examples/review.json"',
            shlex.quote(registered["command"]) + " parent brief demo",
            shlex.quote(registered["command"]) + " parent proposal demo",
        ]
        for i, cmd in enumerate(commands):
            self.server.items.append({"type": "function_call", "name": "exec_command",
                                      "call_id": f"installed-{i}", "arguments": json.dumps(
                                          {"cmd": cmd, "login": False, "yield_time_ms": 5000})})
        args = ["exec", "--ephemeral", "-m", "gpt-6.2-sol",
                "-c", 'model_provider="fixture"', "-c", 'model_reasoning_effort="low"',
                "-c", "agents.enabled=false", "-c", 'approval_policy="never"',
                "-c", 'web_search="disabled"', "--sandbox", "workspace-write",
                "--add-dir", str(state), "--json", "-"]
        result = subprocess.run([self.codex, *args], cwd=self.repo, env=self.env, timeout=50,
                                input=request, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr[-500:])
        self.assertEqual(len(self.server.seen), len(commands) + 1)
        body = json.dumps(self.server.seen[0], ensure_ascii=False)
        self.assertIn("sol-parent: (file:", body)
        location = body.split("sol-parent: (file: ", 1)[-1].split(")", 1)[0]
        advertised = Path(location)
        if not advertised.is_absolute():
            alias, tail = location.split("/", 1)
            prefix = re.search(r"`" + re.escape(alias) + r"` = `([^`]+)`", body)
            self.assertIsNotNone(prefix, body.split("Skill roots")[-1][:180])
            advertised = Path(prefix[1]) / tail
        self.assertEqual(advertised.resolve(strict=True), skill.resolve(strict=True))
        canonical = advertised == skill.resolve()
        self.assertNotIn("親として開発を管理する", body)
        outputs = {i["call_id"]: str(i["output"]) for i in self.server.seen[-1]["input"]
                   if i.get("type") == "function_call_output"}
        self.assertIn("親として開発を管理する", outputs["installed-0"])
        self.assertIn("作業契約と実行手順", outputs["installed-1"])
        self.assertIn("review_proposal", outputs["installed-4"])
        self.assertIn("gpt-6.2-sol", outputs["installed-5"])
        self.assertIn("metered_model_use", outputs["installed-5"])
        self.assertIn("provider_receives_project_context", outputs["installed-5"])
        opened = get(Store(state), "demo")
        self.assertEqual(opened["original"], request)
        self.assertIsNone(opened["grant"])
        self.assertIsNone(opened["active"])
        explicit = subprocess.run([self.codex, *args], cwd=self.repo, env=self.env, timeout=40,
                                  input="$sol-parent " + request, capture_output=True, text=True)
        self.assertEqual(explicit.returncode, 0)
        self.assertIn("親として開発を管理する", json.dumps(self.server.seen[-1], ensure_ascii=False))
        self.assertFalse(self.setup_user("uninstall")["registered"])
        self.assertEqual(self.invoke(*args).returncode, 0)
        self.assertNotIn("sol-parent: (file:", json.dumps(self.server.seen[-1]))
        self.assertEqual(get(Store(state), "demo"), opened)
        self.assertEqual((self.home / "config.toml").read_bytes(), original_config)
        self.assertEqual({p.name for p in self.repo.iterdir()}, {".git"})
        print(json.dumps({"user_skill_advertised": True, "explicit_skill_loaded": True,
                          "scripted_parent_tools": len(commands),
                          "advertised_real_path": canonical, "advertised_alias": not Path(location).is_absolute(),
                          "removed": True, "work_preserved": True, "project_clean": True}))

    def test_actual_parent_shell_reads_the_skill_and_builds_a_draft(self):
        parent = self.root / "parent"
        shutil.copytree(ROOT / "parent", parent)
        shutil.copytree(ROOT / "solharness", self.root / "solharness")
        shutil.copy(ROOT / "sol", self.root / "sol")
        request = "現在の変更をレビューだけしてください。"
        # This is a deterministic transcript. It exercises the actual parent
        # tool boundary, not a language model's choice of actions.
        sol = "../sol --home ./private-state parent "
        commands = [
            "cat .agents/skills/sol-parent/SKILL.md",
            "printf %s " + shlex.quote(request) + " | " + sol +
            "open example --by first --repo " + shlex.quote(str(self.repo)),
            sol + "plan example --by first --at 1 --input examples/review.json",
            sol + "brief example",
        ]
        for i, cmd in enumerate(commands):
            self.server.items.append({"type": "function_call", "name": "exec_command",
                                      "call_id": f"shell-{i}", "arguments": json.dumps(
                                          {"cmd": cmd, "login": False, "yield_time_ms": 5000})})
        result = subprocess.run(
            [self.codex, "exec", "--skip-git-repo-check", "--ephemeral", "-m", "gpt-6.2-sol",
             "-c", 'model_provider="fixture"', "-c", 'model_reasoning_effort="low"',
             "-c", "agents.enabled=false", "-c", 'approval_policy="never"',
             "-c", 'web_search="disabled"', "--sandbox", "workspace-write", "--json", "-"],
            input=request, cwd=parent, text=True, capture_output=True, timeout=45, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr[-600:])
        self.assertEqual(len(self.server.seen), 5)
        outputs = {i["call_id"]: str(i["output"]) for i in self.server.seen[-1]["input"]
                   if i.get("type") == "function_call_output"}
        self.assertIn("親として開発を管理する", outputs["shell-0"])
        self.assertIn("review_proposal", outputs["shell-3"])
        p = get(Store(parent / "private-state"), "example")
        self.assertEqual(p["original"], request)
        self.assertEqual(p["plan"]["kind"], "report")
        self.assertIsNone(p["grant"])
        self.assertIsNone(p["active"])
        self.assertEqual({p.name for p in self.repo.iterdir()}, {".git"})
        print(json.dumps({"scripted_parent_tool_calls": len(commands), "request_preserved": True,
                          "approval_implied": False, "target_untouched": True}))

    def test_full_harness(self):
        self.install_fixture()
        spec = {"intent": "Add result.txt containing GREEN", "requirements": {"R1": "GREEN"},
                "workflow": "fix", "limits": {"session_seconds": 15, "repairs": 0},
                "checks": [{"id": "actual", "argv": [sys.executable, "-B", "-c",
                            "from pathlib import Path; assert Path('result.txt').read_text().strip() == 'GREEN'; print('passed')"],
                            "covers": ["R1"], "expect": "passed"}]}
        spec_path = self.root / "spec.json"
        spec_path.write_text(json.dumps(spec))
        self.harness("create", "--id", "e2e", "--spec", spec_path, "--repo", self.repo)
        proposal = self.harness("proposal", "e2e")
        self.harness("approve", "e2e", "--digest", proposal["digest"], "--allow-model")
        self.assertEqual(len(self.server.seen), 0)
        self.server.items.append({"type": "custom_tool_call", "name": "apply_patch",
                                  "input": "*** Begin Patch\n*** Add File: result.txt\n+GREEN\n*** End Patch",
                                  "call_id": "create-result"})
        report = {"outcome": "done", "summary": "private author conclusion", "records": [],
                  "artifacts": ["result.txt"], "evidence": []}
        self.server.answer = json.dumps(report)
        self.harness("run", "e2e", "--once")
        self.assertEqual((self.repo / "result.txt").read_text().strip(), "GREEN")
        self.server.answer = json.dumps(dict(report, summary="independent", artifacts=[],
                                            evidence=[{"requirement": "R1", "observation": "GREEN",
                                                       "source": "result.txt:1"}]))
        self.harness("run", "e2e")
        result = self.harness("result", "e2e", "--require-verified")
        self.assertTrue(result["verified"])
        self.assertEqual(result["calls"], 2)
        self.assertEqual(len(self.server.seen), 3)
        self.assertEqual(len(result["machine_checks"]), 1)
        for request in self.server.seen:
            self.assertEqual(request["model"], "gpt-6.2-sol")
            self.assertEqual(request["reasoning"]["effort"], "low")
            self.assertTrue(request["text"]["format"]["strict"])
        self.assertIn("offline project instruction marker", json.dumps(self.server.seen[0]))
        self.assertNotIn("private author conclusion", json.dumps(self.server.seen[-1]))
        a = self.harness("attempt", "e2e", str(result["done"]["implementation"]))
        b = self.harness("attempt", "e2e", str(result["done"]["verification"]))
        self.assertNotEqual(a["result"]["thread_hash"], b["result"]["thread_hash"])
        self.assertFalse(list((self.home / "sessions").rglob("*.jsonl")))
        self.assertEqual({p.name for p in self.repo.iterdir()}, {".git", "result.txt", "AGENTS.md"})
        print(json.dumps({"fresh_sessions": 2, "requests_to_fixture": len(self.server.seen),
                          "sandboxed_assertions": 1, "verified": result["verified"]}))

    def test_false_success_is_disproved_and_repaired(self):
        self.install_fixture()
        spec = json.loads((Path(__file__).resolve().parents[1] / "examples/fix.json").read_bytes())
        spec["checks"][0]["share"] = False
        spec["limits"]["session_seconds"] = 15
        path = self.root / "spec.json"
        path.write_text(json.dumps(spec))
        faulty = "def net(entries): return sum(x for x in entries if x > 0)"
        (self.repo / "ledger.py").write_text(faulty + "\n")
        self.harness("create", "--id", "repair", "--repo", self.repo, "--spec", path)
        proposal = self.harness("proposal", "repair")
        self.harness("approve", "repair", "--digest", proposal["digest"], "--allow-model")
        report = {"outcome": "done", "summary": "unsupported success", "records": [],
                  "artifacts": [], "evidence": []}
        observations = [{"requirement": key, "observation": "claimed pass", "source": "ledger.py:1"}
                        for key in spec["requirements"]]

        def message(name, **fields):
            return {"type": "message", "id": name, "role": "assistant",
                    "content": [{"type": "output_text", "text": json.dumps(dict(report, **fields))}]}

        self.server.items.extend([message("author1"), message("verify1", evidence=observations)])
        for _ in range(3):
            self.harness("run", "repair", "--once")
        rejected = self.harness("result", "repair", "--require-verified", code=1)
        self.assertFalse(rejected["verified"])
        self.assertEqual(rejected["done"], {})
        self.assertEqual(rejected["next"], ["fix"])
        self.assertEqual(rejected["repairs"], 1)
        failed = self.harness("attempt", "repair", "3")["result"]
        self.assertEqual(failed["outcome"], "changes_requested")
        self.assertEqual(failed["process"]["exit"], 1)
        self.assertFalse(failed["process"]["matched"])
        self.assertEqual(len(self.server.seen), 2)
        change = ("*** Begin Patch\n*** Update File: ledger.py\n@@\n-" + faulty +
                  "\n+def net(entries): return sum(entries)\n*** Add File: test_ledger.py\n"
                  "+from ledger import net\n+def test_refund(): assert net([-5]) == -5\n*** End Patch")
        self.server.items.extend([
            {"type": "custom_tool_call", "name": "apply_patch", "input": change, "call_id": "repair"},
            message("author2", summary="restored refunds", artifacts=["ledger.py", "test_ledger.py"]),
            message("verify2", summary="checked refunds", evidence=observations),
        ])
        self.harness("run", "repair")
        result = self.harness("result", "repair", "--require-verified")
        self.assertTrue(result["verified"])
        self.assertEqual(result["calls"], 4)
        self.assertEqual(result["machine_checks"], [6])
        self.assertEqual(result["independent_attempts"], [5])
        self.assertEqual(len(self.server.seen), 5)
        self.assertIn("counterexamples", json.dumps(self.server.seen[2]["input"]))
        self.assertNotIn("restored refunds", json.dumps(self.server.seen[-1]["input"]))
        self.assertNotIn("ledger checks passed", json.dumps(self.server.seen))
        self.assertEqual(self.harness("attempt", "repair", "4")["phase"], "refinement")
        print(json.dumps({"false_success_rejected": True, "repair_rounds": result["repairs"],
                          "real_check_exits": [1, 0], "verified": result["verified"]}))

    def test_read_only_tool_can_retrieve_offloaded_evidence(self):
        self.install_fixture()
        spec = {"intent": "Read the prior finding", "requirements": {"R1": "find source"},
                "workflow": "research", "limits": {"prompt_bytes": 2048, "session_seconds": 20}}
        path = self.root / "spec.json"
        path.write_text(json.dumps(spec))
        self.harness("create", "--id", "jit", "--repo", self.repo, "--spec", path)
        plan = self.harness("proposal", "jit")
        self.harness("approve", "jit", "--digest", plan["digest"], "--allow-model")
        marker = "OFFLOADED-FINDING-ONLY"
        report = {"outcome": "done", "summary": "source located", "records": [],
                  "evidence": [], "artifacts": []}
        self.server.answer = json.dumps(dict(report, records=[
            {"kind": "finding", "text": marker + "x" * 2400, "source": "AGENTS.md"}]))
        self.harness("run", "jit", "--once")
        def read_records():
            data = next((self.root / "state").glob("turn-*/analysis/records.jsonl"))
            return {"type": "function_call", "name": "exec_command", "call_id": "read-prior",
                    "arguments": json.dumps({"cmd": "cat " + shlex.quote(str(data)), "login": False})}
        self.server.items.append(read_records)
        self.server.answer = json.dumps(dict(report, summary="read a finding"))
        self.harness("run", "jit")
        self.assertEqual(len(self.server.seen), 3)
        prompt = json.dumps(self.server.seen[1]["input"])
        self.assertIn("records.jsonl", prompt)
        self.assertNotIn(marker, prompt)
        retrieved = [i["output"] for i in self.server.seen[-1]["input"]
                     if i.get("type") == "function_call_output" and i.get("call_id") == "read-prior"]
        self.assertIn(marker, str(retrieved))
        attempt = self.harness("attempt", "jit", "2")
        self.assertEqual(attempt["context"]["offloaded"], 1)
        self.assertLessEqual(attempt["context"]["bytes"], 2048)
        self.assertFalse(list((self.root / "state").glob("turn-*")))
        print(json.dumps({"retrieved_by_read_only_command": True,
                          "prompt_bytes": attempt["context"]["bytes"]}))

    def test_image_and_invalid_provider_answer(self):
        self.install_fixture()
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
                               "+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        (self.repo / "sample.png").write_bytes(png)
        spec = {"intent": "Inspect the fixture", "requirements": {"R1": "sample"},
                "stages": [{"id": "read", "phase": "research", "images": ["sample.png"]}],
                "limits": {"session_seconds": 15, "max_sessions": 1}}
        spec_path = self.root / "spec.json"
        spec_path.write_text(json.dumps(spec))
        self.harness("create", "--id", "image", "--spec", spec_path, "--repo", self.repo)
        plan = self.harness("proposal", "image")
        self.harness("approve", "image", "--digest", plan["digest"], "--allow-model")
        # A provider may ignore the requested schema even though the process exits successfully.
        self.server.answer = "an invalid answer"
        run = self.harness("run", "image", code=1)
        self.assertEqual(run["reason"], "attempt_failed")
        self.assertEqual(len(self.server.seen), 1)
        self.assertIn("input_image", json.dumps(self.server.seen[0]["input"]))
        attempt = self.harness("attempt", "image", "1")
        self.assertEqual(attempt["result"]["process"]["exit"], 0)
        self.assertEqual(attempt["result"]["reason"], "invalid JSON")
        self.assertNotIn(png, (self.root / "state" / "work.sqlite3").read_bytes())

    def test_exec(self):
        schema = {"type": "object", "properties": {"answer": {"type": "string"}},
                  "additionalProperties": False, "required": ["answer"]}
        path = self.root / "schema.json"
        path.write_text(json.dumps(schema))
        output = self.root / "final.json"
        for ephemeral in (True, False):
            with self.subTest(ephemeral=ephemeral):
                result = self.invoke("exec", "-m", "gpt-6.2-sol", "-c", 'model_provider="fixture"',
                                     "-c", 'model_reasoning_effort="low"', "-c", "agents.enabled=false",
                                     "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
                                     "--sandbox", "read-only", "--json", "--output-schema", str(path),
                                     "-o", str(output), *(["--ephemeral"] if ephemeral else []), "-")
                self.assertEqual(result.returncode, 0, result.stderr[-800:])
                events = [json.loads(line) for line in result.stdout.splitlines()]
                names = [e["type"] for e in events]
                self.assertIn("thread.started", names)
                self.assertIn("turn.started", names)
                self.assertIn("turn.completed", names)
                self.assertEqual(json.loads(output.read_text()), {"answer": "fixture"})
                request = self.server.seen[-1]
                self.assertEqual(request["model"], "gpt-6.2-sol")
                self.assertEqual(request["reasoning"]["effort"], "low")
                self.assertEqual(request["text"]["format"]["schema"], schema)
                rollouts = list((self.home / "sessions").rglob("*.jsonl"))
                self.assertEqual(len(rollouts), 0 if ephemeral else 1)
                print(json.dumps(dict(ephemeral=ephemeral, events=names, rollouts=len(rollouts),
                                      model=request["model"], effort=request["reasoning"]["effort"])))
        self.assertEqual(len(self.server.seen), 2)
        self.assertEqual([p.name for p in self.repo.iterdir()], [".git"])

    def test_incompatible_flags(self):
        for args, fragment in [
            (["--worktree", "--ephemeral"], "--worktree cannot be combined"),
            (["--output-schema", "missing.json", "review", "--uncommitted"],
             "--output-schema is not supported"),
            (["--ask-for-approval", "never", "--help"], "unexpected argument"),
        ]:
            result = self.invoke("exec", *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(fragment, result.stderr)
        self.assertFalse(self.server.seen)

    def test_sandbox(self):
        for profile, allowed in [(":read-only", False), (":workspace", True)]:
            with self.subTest(profile=profile):
                result = self.invoke("sandbox", "-P", profile, "--include-managed-config",
                                     "--", sys.executable, "-B", "-c",
                                     "from pathlib import Path; Path('sample').write_text('ok')")
                self.assertEqual((self.repo / "sample").exists(), allowed, result.stderr[-600:])
                self.assertEqual(result.returncode == 0, allowed)
                if not allowed:
                    self.assertIn("PermissionError", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
