"""Adversarial project histories. Human responses and Sol sessions are deterministic doubles."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from solharness.common import Problem
from solharness.control import approve, claim, proposal, recover, request, summary
from solharness.engine import run
from solharness.parent import authority, ledger, projects
from solharness.parent.assessment import assess
from solharness.parent.execution import candidates, dispatch
from solharness.parent.ledger import Fence
from solharness.store import Store
from support import WorkCase
from test_engine import Script
from test_parent_contract import choice, facts, plan
from test_spec import answer


class ProjectCase(WorkCase):
    def setUp(self):
        super().setUp()
        (self.repo / "test.py").write_text("print('PASS')\n")
        self.runtime = Script()
        self.runtime.mutate = self.mutate
        self.store = Store(self.home)
        self.original = "負数の保存がおかしい。原因を調べて修正してください。"
        ledger.create(self.store, "demo", "first", self.repo, self.original)

    @staticmethod
    def mutate(repo, key):
        if key == "implementation":
            (repo / "fixed.txt").write_text("fixed")

    def project(self):
        return ledger.get(self.store, "demo")

    def fence(self):
        p = self.project()
        return Fence("demo", p["owner"], p["seq"])

    def authorize(self, dialog=lambda _: "grant"):
        return authority.authorize(self.store, "demo", self.fence().at, self.runtime, dialog)

    def prepare(self, draft=None):
        projects.propose(self.store, self.fence(), draft or plan())
        return self.authorize()

    def dispatch(self, step="fix", notes=None):
        return dispatch(self.store, self.fence(), step, self.runtime, notes)["active"]

    def run_job(self, **kwargs):
        return run(self.store, self.project()["active"], self.runtime, fence=self.fence(), **kwargs)

    def assess(self, **overrides):
        p = self.project()
        job = self.store.get(p["active"])
        final = p["plan"]["final"] == job["managed"]["step"]
        done = job["done"]
        entry = {"attempt": done.get("verification", next(iter(done.values()), None)),
                 "source": "test.py:1 と要求 R1", "observation": "保存後の符号を照合"}
        data = {"verdict": "accept", "reason": "残るリスクを検討", "intent": "原文の要求と一致",
                "constraints": "互換性を点検", "risks": [], "criteria": {"R1": entry}}
        if "unit" in done:
            entry.update(check=done["unit"], negative="保存で負号消失なら失敗", control="正数は現状維持")
        if "verification" in done:
            data.update(test_quality="誤実装の識別を確認", regression="正数、ゼロ、負数")
        if final:
            data["ready_to_release"] = False
        return assess(self.store, self.fence(), {**data, **overrides}, self.runtime)


class Authority(ProjectCase):
    def test_parent_cannot_issue_approval_or_bypass_operator_via_legacy_cli(self):
        projects.propose(self.store, self.fence(), plan())
        projects.record(self.store, self.fence(),
                        {"text": "すでに承認", "kind": "decision", "source": "answer", "ref": "会話"})
        with self.assertRaises(Problem):
            self.dispatch()
        self.authorize(lambda _: "later")
        self.authorize(lambda _: "decline")
        with self.assertRaises(Problem):
            self.dispatch()
        self.authorize()
        self.assertTrue(self.authorize(lambda _: self.fail("redundant approval"))["unchanged"])
        child = self.dispatch()
        old = proposal(self.store, child, self.runtime)
        with self.assertRaises(Problem):
            approve(self.store, child, self.runtime, old["digest"])
        with self.assertRaises(Problem):
            claim(self.store, child, self.runtime)
        for op in ("pause", "cancel", "revise"):
            with self.subTest(op=op), self.assertRaises(Problem):
                request(self.store, child, op)
        self.assertEqual(self.run_job()["state"], "complete")

    def test_human_offer_fences_workspace_runtime_and_parent_during_review(self):
        projects.propose(self.store, self.fence(), plan())

        def replaced(offer):
            self.assertEqual(offer["grant"]["side_effects"]["write_paths"], {"fix": {"implementation": ["fixed.txt"]}})
            ledger.take(self.store, Fence("demo", "next", self.fence().at))
            return "grant"

        def drift(_):
            (self.repo / "new").write_text("unreviewed")
            return "grant"

        def upgrade(_):
            self.runtime.version = "2"
            return "grant"

        for review in (replaced, drift, upgrade):
            with self.assertRaises(Problem):
                self.authorize(review)
            self.assertIsNone(self.project()["grant"])
        self.authorize()
        self.runtime.version = "3"
        with self.assertRaises(Problem):
            self.dispatch()

    def test_proposal_diff_and_weakening_need_new_consent(self):
        self.prepare()
        self.assertTrue(projects.propose(self.store, self.fence(), plan())["unchanged"])
        projects.propose(self.store, self.fence(), plan(constraints=[]), reason="互換性の拘束を外す案")
        change = authority.offer(self.store, self.project(), self.runtime)
        self.assertIn("constraints", change["changes"])
        self.assertTrue(change["previous"]["plan"]["constraints"])
        with self.assertRaises(Problem):
            self.dispatch()

    def test_gate_is_a_new_explicit_stop_after_grant(self):
        custom = [{"id": "implementation", "phase": "implementation", "writes": ["fixed.txt"]},
                  {"id": "verification", "phase": "verification", "gate": True,
                   "needs": ["implementation"]}]
        self.prepare(plan(steps=[{"id": "fix", "goal": "保存", "stages": custom}]))
        self.dispatch()
        job = self.run_job()
        self.assertEqual(job["reason"], "gate")
        from solharness.parent.human import banner, panels
        gate = authority.offer(self.store, self.project(), self.runtime)
        self.assertIn("この作業", banner(gate))
        self.assertIn("verification", panels(gate)[0][1])
        with self.assertRaises(Problem):
            self.run_job()
        self.assertEqual(self.authorize()["last"], "gate")
        self.assertEqual(self.run_job()["state"], "complete")

    def test_operator_grants_choice_only_among_listed_options(self):
        projects.ask(self.store, self.fence(), [choice(decision=facts(impacts=["reserved"]))])
        with self.assertRaises(Problem):
            projects.resolve(self.store, self.fence(), "reply", {"id": "empty", "answer": "i", "ref": "x"})
        pick = {"id": "empty", "index": 0, "reason": "互換性"}
        with self.assertRaises(Problem):
            projects.resolve(self.store, self.fence(), "choose", pick)
        authority.operator_decision(self.store, "demo", self.fence().at, "empty", lambda _: "delegate")
        with self.assertRaises(Problem):
            projects.resolve(self.store, self.fence(), "choose", dict(pick, index=2))
        projects.resolve(self.store, self.fence(), "choose", pick)
        self.assertIsNone(self.project()["grant"])
        self.assertEqual(ledger.detail(self.store, "demo", self.fence().at)["channel"], "parent")


class Histories(ProjectCase):
    def test_one_successor_wins_and_detached_work_survives_parent_replacement(self):
        self.prepare()
        key = self.dispatch()
        prior = self.fence()

        def takeover(by):
            try:
                ledger.take(Store(self.home), Fence("demo", by, prior.at))
                return 1
            except Problem:
                return 0

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(takeover, ("second", "third"))), 1)
        with self.assertRaises(Problem):
            claim(self.store, key, self.runtime, fence=prior)
        self.store = Store(self.home)
        self.assertEqual(self.project()["original"], self.original)
        def replacement():
            ledger.take(self.store, Fence("demo", "fourth", self.fence().at))
        self.assertEqual(self.run_job(started=replacement)["state"], "complete")
        self.assertEqual(self.project()["owner"], "fourth")
        self.assess()
        self.assertTrue(self.project()["closure"])
        self.assertFalse(self.project()["closure"]["release_authorized"])

    def test_unrelated_work_and_selective_context_during_a_question(self):
        learn = {"id": "trace", "goal": "保存を調査", "strategy": "diagnose", "optional": True}
        self.prepare(plan(steps=[learn, *plan()["steps"]]))
        projects.ask(self.store, self.fence(), [choice()])
        self.assertEqual(candidates(self.project()), ["trace"])
        self.dispatch("trace")
        self.run_job()
        self.assess()
        with self.assertRaises(Problem):
            self.dispatch()
        projects.resolve(self.store, self.fence(), "reply", {"id": "empty", "answer": "拒否", "ref": "回答1"})
        note = projects.record(self.store, self.fence(), {"kind": "finding", "source": "observation",
                               "ref": "trace", "text": "only-for-implementation"})
        self.dispatch(notes=[note["seq"]])
        self.run_job()
        self.assertIn("only-for-implementation", self.runtime.prompts[-2][1])
        self.assertNotIn("only-for-implementation", self.runtime.prompts[-1][1])
        self.assess()
        self.assertEqual(self.project()["spent"]["sessions"], 3)
        self.assertEqual(self.project()["spent"]["tokens"], 33)

    def test_new_constraint_in_flight_and_withdrawal(self):
        self.prepare()
        self.dispatch()
        def amend(_, stage):
            projects.intervene(self.store, self.fence(), "amend",
                               {"reason": "追加の制約", "request": "今後は調査だけ"})
        self.runtime.mutate = amend
        old = self.run_job()
        self.assertEqual(old["state"], "cancelled")
        self.assertEqual(old["done"], {})
        self.assertIsNone(self.project()["grant"])
        assess(self.store, self.fence(), {"verdict": "abandon", "reason": "中断"}, self.runtime)
        with self.assertRaises(Problem):
            self.dispatch()
        self.assertEqual(self.project()["original"], self.original)
        self.assertNotEqual(self.project()["request"], self.original)
        projects.intervene(self.store, self.fence(), "withdraw", {"reason": "終了"})
        with self.assertRaises(Problem):
            projects.propose(self.store, self.fence(), plan(), reason="reopen")

    def test_repeated_unchanged_blockage_and_cumulative_budget(self):
        self.prepare(plan(limits={"max_sessions": 3},
                          steps=[dict(plan()["steps"][0], attempts=6)]))
        self.runtime.mutate = None
        self.runtime.reports["implementation"] = [answer(outcome="blocked")] * 3
        self.dispatch()
        self.run_job()
        self.run_job(resume=True)
        with self.assertRaisesRegex(Problem, "no progress"):
            self.run_job(resume=True)
        assess(self.store, self.fence(), {"verdict": "reject", "reason": "調査に戻る"}, self.runtime)
        with self.assertRaises(Problem):
            self.dispatch()
        with self.assertRaisesRegex(Problem, "cumulative"):
            projects.propose(self.store, self.fence(), plan(limits={"max_sessions": 3}), reason="retry")

    def test_completion_requires_current_checks_and_a_parent_argument(self):
        self.prepare()
        job = self.dispatch()
        self.run_job()
        self.assertTrue(summary(self.store, job)["verified"])
        self.assertIsNone(self.project()["closure"])
        for args in ({"criteria": {}}, {"criteria": {"R1": {"attempt": 1}}}, {"test_quality": ""},
                     {"release_authorized": True}):
            with self.subTest(args=args), self.assertRaises(Problem):
                self.assess(**args)
        (self.repo / "test.py").write_text("weakened")
        with self.assertRaisesRegex(Problem, "stale"):
            self.assess()

    def test_same_misunderstanding_and_bad_test_can_be_refuted(self):
        self.prepare()
        key = self.dispatch()
        self.run_job()
        self.assertTrue(summary(self.store, key)["verified"])
        # A fixed-output command and two agreeing agents are a false positive.
        projects.record(self.store, self.fence(), {"kind": "counterexample", "source": "observation",
                        "ref": "test.py:1", "text": "誤った実装も通る固定出力だった"})
        with self.assertRaises(Problem):
            self.assess()
        self.assertIsNone(self.project()["grant"])
        self.assertIsNone(self.project()["closure"])

    def test_recovery_preserves_binding_after_unconfirmed_change(self):
        self.prepare()
        key = self.dispatch()
        claim(self.store, key, self.runtime, fence=self.fence())
        (self.repo / "fixed.txt").write_text("unknown")
        workspace = authority.snapshot(self.store, self.project(), self.runtime)[0]
        with patch("solharness.control.alive", return_value=False):
            with self.assertRaises(Problem):
                recover(self.store, key, workspace)
            job = recover(self.store, key, workspace, fence=self.fence())
        self.assertEqual(job["reason"], "workspace_changed")
        self.assertTrue(job["managed"])
        self.assertIsNone(self.project()["grant"])

class Baseline(ProjectCase):
    def prepared(self):
        step = dict(plan()["steps"][0], baseline=[{"check": "unit", "exit": 1, "expect": "old value 14"}])
        self.prepare(plan(steps=[step]))
        self.dispatch()

    def test_false_green_prevents_all_model_work(self):
        self.prepared()
        job = self.run_job()
        self.assertEqual(job["reason"], "baseline_mismatch")
        self.assertEqual(job["calls"], 0)
        self.assertFalse((self.repo / "fixed.txt").exists())

    def test_unrelated_failure_does_not_validate_the_test(self):
        self.prepared()
        self.runtime.outcomes = [False]
        job = self.run_job()
        self.assertEqual(job["reason"], "baseline_mismatch")
        self.assertEqual(job["calls"], 0)

    def test_failure_marker_and_success_use_the_same_command(self):
        self.prepared()
        check = self.runtime.check
        seen = []

        def paired(repo, spec, register, stop):
            seen.append(spec["argv"])
            if spec["expect"] == "old value 14":
                return {"outcome": "changes_requested", "process": {"exit": 1, "matched": True}}
            return check(repo, spec, register, stop)
        self.runtime.check = paired
        job = self.run_job()
        self.assertEqual(seen, [["python3", "-B", "test.py"]] * 2)
        self.assertEqual(job["state"], "complete")
        self.assess()
        proof = self.project()["closure"]
        self.assertEqual(proof["baseline"], {"unit": 1})
        self.assertEqual(proof["checks"], [4])
