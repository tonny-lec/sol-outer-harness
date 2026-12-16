"""Multiple parent processes drive the actual public CLI against a private executable fixture."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from unittest.mock import patch

from solharness.parent.authority import authorize
from solharness.store import Store
from support import WorkCase
from test_parent_contract import plan, facts, choice

ROOT = Path(__file__).resolve().parents[1]


class ParentCLI(WorkCase):
    def setUp(self):
        super().setUp()
        self.binary = self.root / "codex"
        shutil.copy(ROOT / "tests/fixture_codex.py", self.binary)
        self.binary.chmod(0o700)
        self.mode = self.root / "mode"
        self.mode.write_text("normal")
        self.env = {"HOME": str(self.root), "PATH": f"{self.root}:{os.environ['PATH']}",
                    "LANG": "en_US.UTF-8"}
        self.assertEqual(shutil.which("codex", path=self.env["PATH"]), str(self.binary))
        (self.repo / "test.py").write_text("fixture")
        self.draft = plan(checks=[dict(plan()["checks"][0], expect="checked")])
        self.request = "計算結果の符号を調べて、保存処理まで修正してください。\n公開 API は変えないでください。"
        self.by = "p1"
        self.key = "work"

    def call(self, *args, data=None, code=0, parent=True, raw=None):
        if data is not None:
            raw = json.dumps(data, ensure_ascii=False)
        cmd = [ROOT / "sol", "--home", self.home]
        if parent:
            cmd.append("parent")
        proc = subprocess.run([*cmd, *map(str, args)], cwd=self.root, env=self.env, timeout=25,
                              text=True, input=raw or "", capture_output=True)
        self.assertEqual(proc.returncode, code, (args, proc.stdout[:300], proc.stderr[:300]))
        self.assertNotIn("EXCLUDE-THIS", proc.stdout + proc.stderr)
        return json.loads(proc.stdout or proc.stderr)

    def new(self):
        opened = self.call("open", self.key, "--repo", self.repo, "--by", self.by, raw=self.request)
        self.seq = opened["seq"]

    def update(self, op, *args, **kwargs):
        receipt = self.call(op, self.key, *args, "--by", self.by, "--at", self.seq, **kwargs)
        if "seq" in receipt:
            self.seq = receipt["seq"]
        return receipt

    def brief(self, *args, **kwargs):
        status = self.call("brief", self.key, *args, **kwargs)
        self.seq = status["seq"]
        return status

    def until(self, predicate):
        deadline = time.monotonic()+15
        status = self.brief()
        while not predicate(status):
            if time.monotonic() >= deadline:
                self.fail(f"timed out waiting for transition {status['next']}")
            changed = self.call("watch", self.key, "--cursor", status["cursor"], "--timeout", "1")
            status = changed if changed["changed"] else self.brief()
        self.seq = status["seq"]
        return status

    def launchable(self):
        self.new()
        draft = self.update("plan", data=self.draft)
        self.assertTrue(self.call("proposal", self.key)["grant"]["side_effects"]["metered_model_use"])
        self.update("dispatch", "fix", code=2)
        with patch.dict(os.environ, self.env, clear=True):
            allowed = authorize(Store(self.home), self.key, draft["seq"], None, lambda _: "grant")
        self.seq = allowed["seq"]
        return self.update("dispatch", "fix")["active"]

    def test_offline_decision_and_validation_do_not_open_state(self):
        self.assertEqual(self.call("decide", data=facts(knowledge="discoverable"))["route"], "investigate")
        self.assertEqual(self.call("validate", data=self.draft)["required_sessions"], 2)
        self.call("validate", data=dict(self.draft, approved=True), code=2)
        self.call("decide", raw='{"action":"technical","action":"external_write"}', code=2)
        self.assertFalse(self.home.exists())

    def test_attribution_no_interactive_backdoor_and_event_pagination(self):
        self.new()
        intent = self.call("show", self.key, "intent")
        self.assertEqual(intent["original"], self.request)
        self.assertEqual(self.call("list")["projects"][0]["id"], self.key)
        self.update("plan", data=self.draft)
        self.assertEqual(self.call("show", self.key, "draft"), self.draft)
        self.update("ask", data=[choice()])
        self.assertEqual(self.call("show", self.key, "questions")["questions"][0]["card"]["id"], "empty")
        self.update("reply", data={"id": "empty", "answer": "許可済みと仮定", "ref": "転記"})
        self.assertEqual(self.brief()["next"], "review_proposal")
        for flag in ("--allow-model", "--yes", "--grant", "--decision"):
            self.call("human", self.key, "--at", self.seq, flag, parent=False, code=2)
        self.update("dispatch", "fix", code=2)
        self.assertEqual(self.call("show", self.key, "grant")["grant"], None)
        page = self.call("history", self.key, "--limit", 2)
        self.assertEqual(self.call("history", self.key, "--after", page["next"])["events"][0]["kind"],
                         "questions")
        self.assertEqual(self.call("event", self.key, self.seq)["channel"], "parent")
        self.call("watch", self.key, "--cursor", "-1", "--timeout", "0", code=2)
        self.call("watch", self.key, "--cursor", "1.0", "--timeout", "3600", code=2)

    def test_public_detach_checkpoint_takeover_and_stale_success(self):
        job = self.launchable()
        self.call("run", job, parent=False, code=2)
        start = self.brief()
        self.assertEqual(start["next"], "run")
        unchanged = self.call("watch", self.key, "--cursor", start["cursor"], "--timeout", 0)
        self.assertFalse(unchanged["changed"])
        self.update("run", "--detach", "--once")
        self.until(lambda s: s["next"] == "run" and s["child"]["done"] == 1)
        self.by = "p2"
        self.update("take")
        self.update("run", "--detach")
        status = self.until(lambda s: s["next"] == "inspect_and_assess")
        self.assertFalse(status["completed"])
        self.assertEqual(status["spent"]["sessions"], 2)
        self.assertEqual(status["spent"]["checks"], 1)
        result = self.call("result", job, "--require-verified", parent=False)
        verified = result["acceptance"]["R1"]
        bad = {"attempt": result["done"]["implementation"], "check": verified["checks"][0],
               "negative": "旧仕様で失敗", "control": "正数は維持", "source": "test.py", "observation": "符号"}
        report = {"verdict": "accept", "criteria": {"R1": bad}, "reason": "調査十分", "test_quality": "比較",
                  "intent": "保存確認", "constraints": "変更なし", "regression": "正数", "risks": [],
                  "ready_to_release": True}
        self.update("assess", data=report, code=2)
        bad["attempt"] = verified["verification"][0]
        self.update("assess", data=report)
        final = self.brief("--require-complete")
        self.assertTrue(final["ready_to_release"])
        self.assertFalse(final["release_authorized"])
        self.assertEqual(final["disposition"], "change")
        evidence = self.call("trace", self.key, "R1")
        self.assertEqual(evidence["steps"]["fix"]["state"], "current")
        self.assertEqual(evidence["steps"]["fix"]["assessed_by"], "p2")
        self.assertEqual(evidence["steps"]["fix"]["evidence"]["check"], verified["checks"][0])
        data = self.call("metrics", self.key)
        self.assertIsNone(data["monetary_cost"])
        self.assertEqual(data["counts"]["authorized"], 1)
        self.assertEqual(data["spent"], final["spent"])
        self.assertEqual(self.call("event", self.key, final["assessment_event"])["data"]["job"], job)
        self.binary.write_text(self.binary.read_text()+"\n# fixture upgrade\n")
        stale = self.brief("--require-complete", code=1)
        self.assertFalse(stale["ready_to_release"])
        self.assertEqual(stale["stale_reason"], "runtime_changed")
        self.assertEqual(self.call("trace", self.key, "R1")["steps"]["fix"]["state"], "historical")
        self.assertEqual({p.name for p in self.repo.iterdir()}, {".git", "fixed.txt", "test.py"})

    def test_stop_from_a_surviving_parent(self):
        self.mode.write_text("hang")
        self.launchable()
        self.update("run", "--detach")
        self.until(lambda s: s["child"]["running"] and (self.root / "launched").exists())
        self.by = "p2"
        self.update("take")
        self.update("pause", data={"reason": "方針を確認"})
        paused = self.until(lambda s: s["next"] == "resume")
        self.assertFalse(paused["child"]["running"])
        self.mode.write_text("normal")
        self.update("resume", "--detach")
        self.until(lambda s: s["next"] == "inspect_and_assess")
        self.update("withdraw", data={"reason": "方針を撤回"})
        self.assertEqual(self.brief()["next"], "withdrawn")
        self.update("dispatch", "fix", code=2)
