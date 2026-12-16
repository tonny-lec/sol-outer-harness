import threading

from solharness.common import Problem
from solharness.control import summary, request
from solharness.engine import run
from solharness.inspect import records, retrieve
from solharness.store import Store
from test_control import JobCase, Identity
from test_spec import answer


class Script(Identity):
    def __init__(self):
        self.prompts = []
        self.checked = []
        self.mutate = None
        self.reports = {}
        self.outcomes = []
        self.barrier = None

    def session(self, repo, stage, spec, folder, prompt, register, stop, progress):
        key = stage["id"]
        self.prompts.append((key, prompt))
        if self.barrier and key in ("review", "verification"):
            self.barrier.wait(4)
        if self.mutate:
            self.mutate(repo, key)
        report = self.reports[key].pop(0) if self.reports.get(key) else answer()
        return {"outcome": report["outcome"], "report": report, "usage": {"input_tokens": 8, "output_tokens": 3}}

    def check(self, repo, check, register, stop):
        self.checked.append(check["id"])
        if self.mutate:
            self.mutate(repo, check["id"])
        ok = self.outcomes.pop(0) if self.outcomes else True
        return {"outcome": "done" if ok else "changes_requested", "covers": check["covers"],
                "process": {"exit": 0 if ok else 1, "matched": ok}}


class EngineTest(JobCase):
    def setUp(self):
        super().setUp()
        self.runtime = Script()

    def run_job(self, **kwargs):
        return run(self.store, "job", self.runtime, **kwargs)

    def change(self, **kwargs):
        self.spec.update(kwargs)
        self.request("revise", revision=self.job()["revision"], spec=self.spec, reason="changed contract")

    def test_real_workspace_and_fresh_proof_on_resumption(self):
        self.runtime.reports["implementation"] = [answer(summary="it passes", artifacts=["fix.py"])]
        def edit(repo, key):
            if key == "implementation":
                (repo / "fix.py").write_text("new")
        self.runtime.mutate = edit
        self.approve()
        self.run_job(once=True)
        self.assertEqual(self.job()["state"], "ready")
        self.store = Store(self.home)
        self.run_job()
        result = summary(self.store, "job")
        self.assertTrue(result["verified"])
        self.assertEqual(result["artifacts"][0]["path"], "fix.py")
        self.assertEqual(result["calls"], 2)
        self.assertEqual(result["usage"]["output_tokens"], 6)
        self.assertEqual([k for k, _ in self.runtime.prompts], ["implementation", "verification"])
        self.assertNotIn("it passes", self.runtime.prompts[1][1])
        self.assertIn("fix.py", self.runtime.prompts[1][1])
        self.assertFalse(list(self.home.glob("turn-*")))
        self.assertEqual({p.name for p in self.repo.iterdir()}, {"fix.py", ".git"})
        (self.repo / "fix.py").write_text("old")
        stale = summary(self.store, "job")
        self.assertFalse(stale["verified"])
        self.assertEqual(stale["state"], "stale")
        self.assertEqual(stale["machine_checks"], [])

    def test_machine_failure_causes_bounded_repair_and_reverification(self):
        self.runtime.outcomes = [False, True]
        self.approve()
        self.run_job()
        self.assertTrue(summary(self.store, "job")["verified"])
        self.assertEqual(self.runtime.checked, ["unit", "unit"])
        self.assertEqual([k for k, _ in self.runtime.prompts],
                         ["implementation", "verification"] * 2)
        self.assertIn("counterexamples", self.runtime.prompts[2][1])
        self.assertNotIn("counterexamples", self.runtime.prompts[3][1])
        self.assertEqual(self.job()["repairs"], 1)

    def test_repeated_failure_is_not_completion(self):
        self.runtime.outcomes = [False, False]
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["state"], "blocked")
        self.assertEqual(self.job()["reason"], "changes_requested")
        self.assertFalse(summary(self.store, "job")["verified"])
        with self.assertRaises(Problem):
            self.run_job(resume=True)

    def test_completion_with_out_of_scope_check_coverage_is_not_verification(self):
        self.change(requirements={"R1": "existing behavior", "R2": "new behavior"})
        proof = [{"requirement": req, "observation": "observed", "source": "file:1"}
                 for req in ("R1", "R2")]
        self.runtime.reports["verification"] = [answer(evidence=proof)]
        self.approve()
        self.run_job()
        result = summary(self.store, "job")
        self.assertEqual(result["state"], "complete")
        self.assertFalse(result["verified"])
        self.assertEqual(result["no_machine_check"], ["R2"])
        self.assertTrue(result["acceptance"]["R2"]["verification"])
        self.assertFalse(result["acceptance"]["R2"]["checks"])

    def test_failed_product_check_reopens_production_code_before_test_writer(self):
        del self.spec["workflow"]
        self.change(stages=[{"id": "code", "phase": "implementation", "writes": ["src"]},
                            {"id": "tests", "phase": "testing", "writes": ["tests"], "needs": ["code"]},
                            {"id": "proof", "phase": "verification", "needs": ["tests"]}])
        self.runtime.outcomes = [False, True]
        self.approve()
        self.run_job()
        self.assertEqual([k for k, _ in self.runtime.prompts], ["code", "tests", "proof"] * 2)
        self.assertIn("counterexamples", self.runtime.prompts[3][1])
        self.assertTrue(summary(self.store, "job")["verified"])

    def test_parallel_readers_start_together_and_gate(self):
        del self.spec["workflow"]
        self.change(stages=[{"id": "write", "phase": "implementation", "gate": True},
                            {"id": "review", "phase": "review", "needs": ["write"], "gate": True},
                            {"id": "verification", "phase": "verification", "needs": ["write"]}])
        self.runtime.barrier = threading.Barrier(2)
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["reason"], "gate")
        self.assertEqual(len(self.runtime.prompts), 1)
        self.assertEqual(self.proposal()["grant"]["scope"]["approve_gates"], ["review"])
        self.approve()
        self.run_job()
        self.assertTrue(summary(self.store, "job")["verified"])

    def test_failed_verification_is_a_counterexample(self):
        self.runtime.reports["verification"] = [answer(outcome="changes_requested", summary="boundary missed")]
        self.approve()
        self.run_job()
        self.assertTrue(summary(self.store, "job")["verified"])
        self.assertIn("boundary missed", self.runtime.prompts[2][1])
        self.assertNotIn("boundary missed", self.runtime.prompts[3][1])

    def test_external_change_during_check_blocks_result(self):
        self.runtime.mutate = lambda repo, key: (repo / "late").touch() if key == "unit" else None
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["reason"], "workspace_changed")
        self.assertFalse(summary(self.store, "job")["verified"])
        self.assertIsNone(self.job()["grant"])

    def test_runtime_changes_during_the_last_check_cannot_publish_proof(self):
        def change_runtime(repo, key):
            if key == "unit":
                self.runtime.version = "other"
        self.runtime.mutate = change_runtime
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["reason"], "runtime_changed")
        self.assertFalse(summary(self.store, "job")["verified"])
        self.assertIsNone(self.job()["grant"])

    def test_protected_acceptance_input_and_write_scope(self):
        (self.repo / "test.py").write_text("actual test")
        self.change(protected=["test.py"])
        self.approve()
        self.runtime.mutate = lambda repo, key: (repo / "test.py").write_text("different test")
        self.run_job()
        self.assertEqual(self.job()["reason"], "scope_changed")
        self.assertFalse(self.runtime.checked)
        self.assertIsNone(self.job()["grant"])
        self.assertIn("test.py", self.runtime.prompts[0][1])
        del self.spec["workflow"]
        self.change(stages=[{"id": "w", "phase": "implementation", "writes": ["src"]},
                            {"id": "v", "phase": "verification", "needs": ["w"]}])
        self.approve()
        self.runtime.mutate = lambda repo, key: (repo / "src-other").touch()
        self.run_job()
        self.assertEqual(self.job()["reason"], "scope_changed")
        self.assertFalse(summary(self.store, "job")["verified"])

    def test_ignored_protected_acceptance_file_is_part_of_the_grant(self):
        (self.repo / ".gitignore").write_text("checks/\n")
        (self.repo / "checks").mkdir()
        target = self.repo / "checks/oracle.py"
        target.write_text("original")
        self.change(protected=["checks"])
        self.approve()
        self.runtime.mutate = lambda repo, key: target.write_text("weakened") if key == "implementation" else None
        self.run_job()
        self.assertEqual(self.job()["reason"], "scope_changed")
        self.assertFalse(self.runtime.checked)
        self.assertIsNone(self.job()["grant"])

    def test_live_revision_can_start_protecting_a_previously_ignored_file(self):
        (self.repo / ".gitignore").write_text("checks/\n")
        (self.repo / "checks").mkdir()
        target = self.repo / "checks/oracle.py"
        target.write_text("original")
        self.change(intent="before adding a check")
        def steer(repo, key):
            self.request("revise", spec=dict(self.spec, protected=["checks/oracle.py"]),
                         reason="include oracle", revision=2)
        self.runtime.mutate = steer
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["revision"], 3)
        self.approve()
        target.write_text("changed outside the job")
        with self.assertRaisesRegex(Problem, "workspace"):
            self.run_job()

    def test_steering_fences_results_of_previous_revision(self):
        def steer(repo, key):
            request(Store(self.home), "job", "revise", spec=dict(self.spec, intent="new intent"),
                    reason="updated during work", revision=1)
        self.runtime.mutate = steer
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["revision"], 2)
        self.assertFalse(self.job()["done"])
        self.assertIsNone(self.job()["grant"])
        self.assertEqual(self.store.attempt("job", 1)["result"]["outcome"], "interrupted")
        self.assertEqual(self.job()["spec"]["intent"], "new intent")

    def test_accepted_revision_survives_supervisor_exception(self):
        def steer_then_fail(repo, key):
            self.request("revise", spec=dict(self.spec, intent="newer intent"),
                         reason="update acknowledged", revision=1)
            raise RuntimeError("untrusted exception contents")
        self.runtime.mutate = steer_then_fail
        self.approve()
        with self.assertRaises(RuntimeError):
            self.run_job()
        job = self.job()
        self.assertEqual(job["revision"], 2)
        self.assertEqual(job["spec"]["intent"], "newer intent")
        self.assertIsNone(job["owner"])
        self.assertIsNone(job["grant"])
        self.assertFalse(self.store.active("job"))
        self.assertNotIn("untrusted exception contents", str(self.store.events("job")))

    def test_preparation_failure_is_visible_to_a_new_parent(self):
        del self.spec["workflow"]
        self.change(stages=[{"id": "inspect", "phase": "research", "images": ["missing.png"]}],
                    checks=[])
        self.approve()
        with self.assertRaisesRegex(Problem, "image"):
            self.run_job()
        job = self.job()
        self.assertEqual((job["state"], job["calls"]), ("blocked", 0))
        self.assertIsNone(job["grant"])
        events = self.store.events("job")
        self.assertIn("image must be an observed regular file", str(events))

    def test_budget_stops_before_another_session(self):
        self.change(limits={"max_tokens": 10})
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["reason"], "budget")
        self.assertEqual(len(self.runtime.prompts), 1)

    def test_missing_artifact_and_replan(self):
        self.runtime.reports["implementation"] = [answer(artifacts=["missing"])]
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["reason"], "attempt_failed")
        self.runtime.reports["implementation"] = [answer(outcome="replan")]
        self.run_job(resume=True)
        self.assertEqual(self.job()["reason"], "replan")
        self.assertFalse(self.runtime.checked)

    def test_correction_is_visible_to_the_next_parent_without_discredited_claim(self):
        self.change(workflow="research", checks=[])
        self.runtime.reports["research"] = [answer(records=[
            {"kind": "finding", "text": "retired assertion", "source": "main.py:10"}])]
        self.runtime.reports["analysis"] = [answer(records=[
            {"kind": "correction", "text": "new observation", "source": "A1.r1"}])]
        self.approve()
        self.run_job()
        result = records(self.store, "job", "", 0, 30)
        self.assertIn("new observation", str(result["records"]))
        self.assertNotIn("retired assertion", str(result["records"]))
        self.assertIn("retired assertion", str(self.store.attempt("job", 1)["result"]))
        self.assertFalse(summary(self.store, "job")["verified"])

    def test_retired_evidence_cannot_keep_a_verified_result(self):
        del self.spec["workflow"]
        self.change(stages=[{"id": "v", "phase": "verification"},
                            {"id": "a", "phase": "analysis", "needs": ["v"]}])
        self.runtime.reports["v"] = [answer(summary="now disproved", artifacts=["input.txt"])]
        self.runtime.reports["a"] = [answer(records=[
            {"kind": "correction", "text": "wrong file", "source": "A1." + field}
            for field in ("e1", "summary", "p1")])]
        (self.repo / "input.txt").write_text("source")
        self.change(constraints=["inspect original"])
        self.approve()
        self.run_job()
        result = summary(self.store, "job")
        self.assertEqual(result["state"], "complete")
        self.assertFalse(result["verified"])
        self.assertEqual(result["acceptance"]["R1"]["verification"], [])
        self.assertNotIn("now disproved", str(result["reports"]))
        self.assertEqual(result["artifacts"], [])
        with self.assertRaises(Problem):
            retrieve(self.store, "job", 1, "input.txt")
