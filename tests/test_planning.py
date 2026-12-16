from solharness.common import Problem
from solharness.control import status, summary
from solharness.inspect import preview
from solharness.spec import normalize
from solharness.store import Store
from test_engine import Script
from test_control import JobCase
from test_spec import answer, change


def project():
    spec = change()
    del spec["workflow"]
    return dict(spec, stages=[
        {"id": "p", "phase": "planning"},
        {"id": "w", "phase": "implementation", "needs": ["p"], "writes": ["src"],
         "split_from": {"stage": "p", "max_parts": 3}},
        {"id": "verify", "phase": "verification", "needs": ["w"]}])


def plan(n=3):
    return answer(records=[{"kind": "plan", "text": f"work item {i}", "source": "R1"} for i in range(1, n+1)])


class PlanningTest(JobCase):
    def create(self):
        self.spec = project()
        self.store.create("job", self.repo, self.spec)

    def setUp(self):
        super().setUp()
        self.runtime = Script()
        self.runtime.reports["p"] = [plan()]

    def run_job(self, **options):
        from solharness.engine import run
        return run(self.store, "job", self.runtime, **options)

    def test_bounded_split_survives_parent_replacement(self):
        def write_part(repo, key):
            if key in ("w.part1", "w.part2", "w"):
                (repo / "src").mkdir(exist_ok=True)
                (repo / "src" / key).write_text(key)
        self.runtime.mutate = write_part
        self.runtime.reports["w.part1"] = [answer(artifacts=["src/w.part1"])]
        self.approve()
        self.run_job(once=True)
        self.assertIn("plan", self.runtime.prompts[0][1])
        self.assertEqual(self.job()["calls"], 1)
        progress = status(self.store, "job", inspect=False)
        self.assertEqual(progress["repo"], str(self.repo))
        self.assertEqual(progress["plan"], {"sessions": 5, "checks": 1, "remaining_sessions": 4,
                                            "remaining_checks": 1})
        self.assertEqual(preview(self.store, "job")["stage"], "w.part1")
        self.run_job(once=True)
        self.store = Store(self.home)
        self.assertIn("work item 2", preview(self.store, "job")["prompt"])
        self.run_job()
        self.assertEqual([k for k, _ in self.runtime.prompts], ["p", "w.part1", "w.part2", "w", "verify"])
        for _, prompt in self.runtime.prompts[1:4]:
            self.assertIn("write_only_these_paths_or_descendants", prompt)
        self.assertNotIn("work item", self.runtime.prompts[-1][1])
        self.assertEqual(self.runtime.checked, ["unit"])
        self.assertEqual(len(self.store.version("job", 1)["spec"]["stages"]), 3)
        result = summary(self.store, "job")
        self.assertTrue(result["verified"])
        self.assertEqual(result["plan"]["remaining_sessions"], 0)
        self.assertEqual(result["plan"]["remaining_checks"], 0)
        self.assertEqual(result["repo"], str(self.repo))
        self.assertEqual(result["artifacts"][0]["path"], "src/w.part1")
        self.assertEqual(result["acceptance"]["R1"]["checks"], [result["done"]["unit"]])

    def test_plan_does_not_enlarge_the_grant_or_disable_gate(self):
        self.spec["stages"][1]["gate"] = True
        self.request("revise", revision=1, spec=self.spec, reason="review outputs")
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["reason"], "gate")
        scope = self.proposal()["grant"]["scope"]
        self.assertEqual(scope["approve_gates"], ["w.part1"])
        self.assertIn("work item 1", str(scope["parts"]))
        self.assertEqual(scope["spec"]["checks"][0]["argv"], ["python3", "-B", "test.py"])
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["reason"], "gate")
        self.assertEqual(self.job()["calls"], 2)

    def test_oversized_plan_reverts_to_the_assigned_task(self):
        self.runtime.reports["p"] = [plan(4)]
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["calls"], 3)
        self.assertEqual([k for k, _ in self.runtime.prompts], ["p", "w", "verify"])
        self.assertTrue(any(e["kind"] == "split_skipped" for e in self.store.events("job")))

    def test_no_approval_request_when_budget_is_already_spent(self):
        self.spec["stages"][1]["gate"] = True
        self.spec["limits"] = {"max_tokens": 5}
        self.request("revise", revision=1, spec=self.spec, reason="small budget")
        self.approve()
        self.run_job()
        self.assertEqual(self.job()["state"], "blocked")
        self.assertEqual(self.job()["reason"], "budget")
        self.assertIsNone(self.job()["grant"])
        with self.assertRaises(Problem):
            self.proposal()

    def test_only_a_direct_planner_may_split_an_approved_writing_stage(self):
        for change_to in ({"stage": "p", "max_parts": True}, {"stage": "p", "max_parts": 99},
                          {"stage": "unknown", "max_parts": 2}, {"stage": "p", "max_parts": 1},
                          {"stage": "p", "max_parts": 3, "permission": "all"}):
            spec = project()
            spec["stages"][1]["split_from"] = change_to
            with self.assertRaises(Problem):
                normalize(spec)
        for mutation in ("role", "edge", "collision", "budget"):
            spec = project()
            if mutation == "role":
                spec["stages"][0]["phase"] = "review"
            elif mutation == "edge":
                spec["stages"][1]["needs"] = []
            elif mutation == "collision":
                spec["checks"][0]["id"] = "w.part1"
            else:
                spec["limits"] = {"max_sessions": 4}
            with self.subTest(mutation=mutation), self.assertRaises(Problem):
                normalize(spec)
