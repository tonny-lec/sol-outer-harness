import os
from pathlib import Path
import sys
from threading import Event
import unittest
from unittest.mock import patch

from solharness.common import Problem, encode
from solharness.process import execute, group_alive
from solharness.runner import Codex, Events, session_command, check_command
from solharness.spec import normalize
from support import WorkCase
from test_spec import change, answer


class ProcessTest(WorkCase):
    def run_script(self, script, *, register=lambda pid: None, timeout=4, **kwargs):
        return execute([sys.executable, "-B", "-c", script], self.repo, dict(PATH=os.environ["PATH"]),
                       timeout=timeout, register=register, **kwargs)

    def test_pipes_and_private_output(self):
        payload = "あ".encode() * 80000
        lines = []
        result = self.run_script(
            "import sys;print('x'*200000,file=sys.stderr);"
            "print('pass' if len(sys.stdin.buffer.read())==240000 else 'bad')",
            data=payload, on_line=lines.append, expect="pass")
        self.assertEqual(result["exit"], 0)
        self.assertTrue(result["matched"])
        self.assertEqual(lines, [b"pass"])
        self.assertNotIn("xxxx", str(result))
        self.assertEqual(result["stderr_bytes"], 200001)

    def test_launch_waits_for_registration(self):
        def refuse(_):
            raise Problem("fenced")
        with self.assertRaises(Problem):
            self.run_script("open('effect','w')", register=refuse)
        self.assertFalse((self.repo / "effect").exists())

    def test_cancel_and_timeout_stop_the_whole_group(self):
        ids, cancel = [], Event()
        def interrupt(pid):
            ids.append(pid)
            cancel.set()
        result = self.run_script("open('effect','w')", register=interrupt, stop=cancel.is_set)
        self.assertEqual(result["reason"], "cancelled")
        self.assertFalse((self.repo / "effect").exists())
        self.assertFalse(group_alive(ids[0]))
        result = self.run_script("import signal;signal.pause()", register=ids.append, timeout=0.25)
        self.assertEqual(result["reason"], "timeout")
        self.assertFalse(group_alive(ids[1]))

    def test_no_unbounded_output(self):
        with self.assertRaisesRegex(Problem, "prompt too large"):
            self.run_script("print('unreachable')", data=b"x" * 262145)
        with self.assertRaises(Problem):
            self.run_script("print('A'*2500000)", on_line=lambda _: None)
        result = self.run_script("print('zero');raise SystemExit(7)", expect="green")
        self.assertEqual(result["exit"], 7)
        self.assertFalse(result["matched"])

    def test_signal_during_a_check_is_not_a_product_counterexample(self):
        runtime = Codex.__new__(Codex)
        runtime.binary = "/fixture/codex"
        check = normalize(change())["checks"][0]
        for code, outcome in [(0, "done"), (1, "changes_requested"), (137, "failed"), (143, "failed")]:
            with self.subTest(code=code), patch("solharness.runner.execute", return_value={
                    "exit": code, "matched": True, "reason": ""}):
                result = runtime.check(self.repo, check, lambda _: None, lambda: False)
                self.assertEqual(result["outcome"], outcome)


class EventTest(unittest.TestCase):
    def events(self):
        stream = Events()
        for event in [
            {"type": "item.completed", "item": {"type": "error", "message": "a warning"}},
            {"type": "thread.started", "thread_id": "thread-id"},
            {"type": "turn.started"},
            {"type": "item.completed", "item": {"type": "command_execution",
                                                 "aggregated_output": "not to persist"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": encode(answer())}},
        ]:
            stream.line(encode(event).encode())
        return stream

    def test_usage_and_no_transcript(self):
        stream = self.events()
        stream.line(b'{"type":"turn.completed","usage":{"input_tokens":18,"output_tokens":6}}')
        stats = stream.finish(encode(answer()))
        self.assertEqual(stats["usage"]["input_tokens"], 18)
        self.assertNotIn("not to persist", str(stats))
        self.assertNotIn("a warning", str(stats))
        with self.assertRaises(Problem):
            stream.finish("stale final answer")

    def test_partial_invalid_and_ambiguous(self):
        for raw in [None, b"{}", b"invalid", b'{"type":"turn.failed"}', b'{"type":"error"}',
                    b'{"type":"turn.completed","usage":{"input_tokens":true}}',
                    b'{"type":"turn.started"}']:
            with self.subTest(raw=raw), self.assertRaises(Problem):
                stream = self.events()
                if raw:
                    stream.line(raw)
                stream.finish(encode(answer()))

    def test_0178_items_and_model_rerouting(self):
        stream = self.events()
        for item in ({"type": "tool_call", "tool": "local_shell"},
                     {"type": "hook_prompt"}, {"type": "function_call_output", "name": "f"},
                     {"type": "error", "severity": "warning", "message": "notice"}):
            stream.line(encode({"type": "item.completed", "item": item}).encode())
        for label in ("tool_call", "hook_prompt", "function_call_output", "warning"):
            self.assertEqual(stream.stats()["counts"].get(label), 1)
        for item in ({"type": "error", "message": "model rerouted: gpt-6.2-sol -> another (reason)"},
                     {"type": "sub_agent_activity", "kind": "interacted"},
                     {"type": "collab_tool_call", "tool": "spawn_agent"}):
            for event in ("item.started", "item.updated", "item.completed"):
                with self.subTest(item=item, event=event), self.assertRaises(Problem):
                    stream.line(encode({"type": event, "item": item}).encode())

    def test_invalid_unicode_in_cli_events_is_a_protocol_error(self):
        with self.assertRaises(Problem):
            Events().line(br'{"type":"thread.started","thread_id":"\ud800"}')

    def test_cli_contract(self):
        spec = normalize(change())
        for stage, sandbox in zip(spec["stages"], ["workspace-write", "read-only"]):
            argv = session_command("/bin/codex", Path("/project"), stage, Path("/out"))
            self.assertEqual(argv[1], "exec")
            self.assertEqual(argv[-1], "-")
            self.assertEqual(argv[argv.index("--model")+1], "gpt-6.2-sol")
            self.assertEqual(argv[argv.index("--sandbox")+1], sandbox)
            for opt in ("--ephemeral", "--json", "--output-schema", "--output-last-message",
                        'model_reasoning_effort="low"', "agents.enabled=false", 'approval_policy="never"'):
                self.assertIn(opt, argv)
            for opt in ("resume", "fork", "review", "--trust", "--skip-git-repo-check",
                        "--worktree", "--ignore-rules", "--dangerously-bypass-approvals-and-sandbox"):
                self.assertNotIn(opt, argv)
        check = spec["checks"][0]
        argv = check_command("/bin/codex", check)
        self.assertEqual(argv[1], "sandbox")
        self.assertIn(":read-only", argv)
        self.assertEqual(argv[argv.index("--")+1:], check["argv"])

    def test_tool_selection_does_not_grant_network_to_shell(self):
        stage = dict(phase="research", images=["UI/screen.png"], web_search="live")
        args = session_command("/bin/codex", Path("/repo"), stage, Path("/out"))
        self.assertEqual([v for v in args if v.startswith("web_search=")], ['web_search="live"'])
        self.assertIn("sandbox_workspace_write.network_access=false", args)
        self.assertIn("--image", args)
        self.assertTrue(args[args.index("--image")+1].endswith(".png"))
