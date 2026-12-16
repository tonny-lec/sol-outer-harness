import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time

from support import WorkCase
from solharness.process import group_alive
from test_spec import change

ROOT = Path(__file__).resolve().parents[1]


class CLITest(WorkCase):
    def setUp(self):
        super().setUp()
        self.binary = self.root / "codex"
        shutil.copy(ROOT / "tests/fixture_codex.py", self.binary)
        self.binary.chmod(0o700)
        self.mode = self.root / "mode"
        self.mode.write_text("normal")
        self.env = {"HOME": str(self.root), "PATH": f"{self.root}:{os.environ['PATH']}",
                    "LANG": "en_US.UTF-8", "UNRELATED_SERVICE_CREDENTIAL": "not-for-the-child"}
        self.assertEqual(shutil.which("codex", path=self.env["PATH"]), str(self.binary))
        self.spec = self.root / "spec.json"
        self.spec.write_text(json.dumps(change()))
        self.cli("create", "--id", "example", "--repo", self.repo, "--spec", self.spec)

    def cli(self, *args, code=0):
        proc = subprocess.run([ROOT / "sol", "--home", self.home, *args], cwd=self.root,
                              env=self.env, text=True, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, code, (args, proc.stdout, proc.stderr))
        self.assertNotIn("EXCLUDE-THIS", proc.stdout + proc.stderr)
        return json.loads(proc.stdout if proc.stdout else proc.stderr)

    def approve(self):
        plan = self.cli("proposal", "example")
        return self.cli("approve", "example", "--allow-model", "--digest", plan["digest"])

    def until(self, condition):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            result = self.cli("status", "example", "--quick")
            if condition(result):
                return result
            time.sleep(0.04)
        self.fail(f"state transition timed out: {result}")

    def test_json_contract_checkpoints_and_artifact(self):
        self.cli("run", "example", code=2)
        self.assertIn("負数", self.cli("preview", "example")["prompt"])
        self.approve()
        self.assertEqual(self.cli("run", "example", "--once")["state"], "ready")
        self.assertEqual(self.cli("run", "example")["state"], "complete")
        result = self.cli("result", "example", "--require-verified")
        self.assertTrue(result["verified"])
        self.assertEqual(result["usage"]["input_tokens"], 20)
        aid = str(result["artifacts"][0]["attempt"])
        self.assertEqual(self.cli("artifact", "example", aid, "fixed.txt")["text"], "修正後")
        self.assertEqual(self.cli("attempt", "example", aid)["result"]["outcome"], "done")
        self.assertTrue(self.cli("records", "example", "--query", "recorded")["records"])
        self.assertEqual(self.cli("show", "example", "--revision", "1")["spec"]["intent"], change()["intent"])
        events = self.cli("events", "example", "--after", "1", "--limit", "2")["events"]
        self.assertEqual(len(events), 2)
        self.assertGreater(events[0]["seq"], 1)
        self.assertNotIn(b"EXCLUDE-THIS", (self.home / "work.sqlite3").read_bytes())
        (self.repo / "fixed.txt").write_text("drift")
        self.cli("artifact", "example", aid, "fixed.txt", code=2)
        self.assertEqual(self.cli("result", "example", "--require-verified", code=1)["state"], "stale")

    def test_no_abbreviated_approval(self):
        digest = self.cli("proposal", "example")["digest"]
        self.cli("approve", "example", "--allow", "--digest", digest, code=2)
        self.assertFalse(self.cli("status", "example")["approved"])

    def test_reused_thread_is_not_independent_verification(self):
        self.mode.write_text("same-thread")
        self.approve()
        self.cli("run", "example", "--once")
        status = self.cli("run", "example", code=1)
        self.assertEqual(status["reason"], "unexpected_agent")
        result = self.cli("result", "example", "--require-verified", code=1)
        self.assertFalse(result["approved"])
        self.assertEqual(result["machine_checks"], [])
        self.assertEqual(result["independent_attempts"], [])
        self.assertIn("thread", result["problems"][0]["reason"])

    def test_cannot_run_against_the_controller_itself(self):
        for name in ("sol", "solharness"):
            src = ROOT / name
            if src.is_file():
                shutil.copy(src, self.repo / name)
            else:
                shutil.copytree(src, self.repo / name)
        self.cli("create", "--id", "self", "--repo", self.repo, "--spec", self.spec)
        plan = subprocess.run([self.repo / "sol", "--home", self.home, "proposal", "self"],
                              cwd=self.root, env=self.env, text=True, capture_output=True, timeout=10)
        self.assertEqual(plan.returncode, 2)
        self.assertIn("harness", json.loads(plan.stderr)["error"])

    def test_detach_pause_and_resume_from_another_parent(self):
        self.mode.write_text("hang")
        self.approve()
        result = self.cli("run", "example", "--detach")
        self.assertEqual(result["state"], "running")
        self.until(lambda s: s["active"] and (self.root / "launched").exists())
        self.cli("pause", "example")
        paused = self.until(lambda s: s["state"] == "paused")
        self.assertFalse(paused["active"])
        self.mode.write_text("normal")
        self.cli("resume", "example", "--detach")
        self.until(lambda s: s["state"] == "complete")
        self.assertTrue(self.cli("result", "example")["verified"])

    def test_lost_parent_during_background_ack_does_not_abandon_the_job(self):
        self.approve()
        rx, tx = os.pipe()
        os.close(rx)
        with os.fdopen(tx, "wb") as disconnected:
            worker = subprocess.run([ROOT / "sol", "--home", self.home, "run", "example", "--worker"],
                                    env=self.env, cwd=self.root, stdin=subprocess.DEVNULL,
                                    stdout=disconnected, stderr=subprocess.PIPE,
                                    timeout=20, start_new_session=True)
        self.assertEqual(worker.returncode, 0, worker.stderr[:300])
        self.assertTrue(self.cli("result", "example")["verified"])
        events = self.cli("events", "example")["events"]
        self.assertIn("parent_disconnected", [e["kind"] for e in events])

    def test_status_does_not_present_stale_approval_as_valid(self):
        self.approve()
        self.assertTrue(self.cli("status", "example")["approved"])
        self.binary.write_text(self.binary.read_text() + "\n# update\n")
        status = self.cli("status", "example")
        self.assertFalse(status["approved"])
        self.assertFalse(status["runtime_matches"])
        self.assertFalse(self.cli("result", "example")["approved"])
        self.cli("run", "example", code=2)

    def test_background_cancellation(self):
        self.mode.write_text("hang")
        self.approve()
        self.cli("run", "example", "--detach")
        self.until(lambda s: s["active"] and (self.root / "launched").exists())
        self.cli("cancel", "example")
        self.until(lambda s: s["state"] == "cancelled")
        self.cli("resume", "example", code=2)
        self.assertFalse((self.repo / "fixed.txt").exists())

    def test_killed_supervisor_does_not_leave_a_writer_or_autoreplay(self):
        self.mode.write_text("hang-after-write")
        self.approve()
        with subprocess.Popen([ROOT / "sol", "--home", self.home, "run", "example"],
                              cwd=self.root, env=self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as supervisor:
            active = self.until(lambda s: s["active"] and (self.root / "launched").exists())
            group = active["active"][0]["pid"]
            self.assertEqual(active["owner"]["pid"], supervisor.pid)
            self.assertNotEqual(group, os.getpgrp())
            supervisor.kill()
            supervisor.wait(timeout=3)
        try:
            deadline = time.monotonic() + 3
            while group_alive(group) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(group_alive(group), "writer survived abrupt supervisor death")
        finally:
            if group_alive(group):
                os.killpg(group, signal.SIGKILL)
        current = self.cli("status", "example")
        self.assertTrue(current["drift"])
        self.assertFalse(current["owner"]["alive"])
        result = self.cli("recover", "example", "--observed", current["observed"])
        self.assertEqual(result["state"], "paused")
        self.cli("resume", "example", code=2)
        self.assertEqual((self.repo / "partial.txt").read_text(), "work in progress")
        self.assertEqual(self.cli("attempt", "example", "1")["result"]["outcome"], "interrupted")

    def test_structured_failure_stays_private(self):
        self.approve()
        self.mode.write_text("corrupt")
        self.assertEqual(self.cli("run", "example", code=1)["reason"], "attempt_failed")
        self.assertNotIn(b"EXCLUDE-THIS", (self.home / "work.sqlite3").read_bytes())
        for mode in ("partial", "badexit"):
            self.mode.write_text(mode)
            self.assertEqual(self.cli("resume", "example", code=1)["state"], "blocked")
            self.assertFalse(self.cli("result", "example")["verified"])

    def test_new_proof_is_required_if_codex_changes(self):
        self.approve()
        self.cli("run", "example")
        self.assertTrue(self.cli("result", "example")["verified"])
        self.binary.write_text(self.binary.read_text() + "\n# changed binary\n")
        stale = self.cli("result", "example", "--require-verified", code=1)
        self.assertFalse(stale["runtime_matches"])
        self.assertEqual(stale["state"], "stale")
        self.assertFalse(any(item["current"] for item in stale["reports"]))
        self.assertEqual(self.cli("status", "example")["state"], "stale")

    def test_metrics_count_failed_launches_and_prior_revisions_without_transcripts(self):
        def metrics(*args, code=0):
            return self.cli("metrics", "example", *args, code=code)
        original = metrics()
        self.assertEqual(original["sessions"], 0)
        self.assertEqual(original["outcomes"], {})
        self.approve()
        self.mode.write_text("partial")
        self.cli("run", "example", code=1)
        self.cli("revise", "example", "--revision", "1", "--spec", self.spec, "--reason", "retry")
        self.mode.write_text("normal")
        self.approve()
        self.cli("run", "example")
        all_runs = metrics()
        self.assertEqual(all_runs["latest_revision"], 2)
        self.assertEqual(all_runs["sessions"], 3)
        self.assertEqual(all_runs["checks"], 1)
        self.assertEqual(all_runs["sessions_without_usage"], 1)
        self.assertEqual(all_runs["reported_usage"]["input_tokens"], 20)
        self.assertEqual(all_runs["outcomes"], {"done": 3, "failed": 1})
        self.assertEqual(all_runs["phases"]["implementation"], 2)
        self.assertGreater(all_runs["prompt_bytes"], all_runs["max_prompt_bytes"])
        self.assertGreater(all_runs["sum_process_ms"], 0)
        self.assertNotIn("WRITER-VERDICT", str(all_runs))
        self.assertNotIn("fixed.txt", str(all_runs))
        self.assertEqual(metrics("--revision", "1")["sessions_without_usage"], 1)
        self.assertEqual(metrics("--revision", "2")["sessions_without_usage"], 0)
        metrics("--revision", "3", code=2)
