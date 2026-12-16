"""Model-free, multi-milestone trial with a new parent at every handoff."""
from pathlib import Path
import json
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from solharness.common import Problem, as_bytes
from solharness.parent import authority, inspection, ledger, projects
from solharness.parent.ledger import Fence
from solharness.store import Store
from test_parent import ProjectCase
from test_parent_contract import choice, facts, plan


class ParentChain(ProjectCase):
    def test_recover_project_at_every_boundary(self):
        start = time.monotonic()
        count = 10
        sizes = []
        steps = [{"id": "triage", "strategy": "diagnose", "goal": "追加調査", "optional": True}]
        for i in range(count):
            steps.append({"id": f"m{i}", "strategy": "fix", "goal": f"実装 {i}",
                          "needs": [f"m{i-1}"] if i else [], "writes": [f"fixed{i}.txt"]})
        steps.append({"id": "all", "strategy": "audit", "goal": "統合検証", "needs": [f"m{count-1}"]})
        draft = plan(steps=steps, limits={"max_sessions": 2*count+3, "repairs": 0})
        self.prepare(draft)
        projects.ask(self.store, self.fence(), [choice(blocks=["m7"], decision=facts(impacts=["reserved"]))])
        prior = None

        def handoff():
            before = self.fence()
            self.store = Store(self.home)
            after = Fence(before.project, "parent" + str(before.at), before.at)
            ledger.take(self.store, after)
            with self.assertRaises(Problem):
                projects.record(self.store, before, {"kind": "risk", "text": "stale parent",
                                "source": "hypothesis", "ref": "past"})
            state = inspection.brief(self.store, "demo", self.runtime)
            self.assertEqual(state["owner"], after.by)
            self.assertEqual(state["approval_event"], 3)
            sizes.append(len(as_bytes(state)))
            return state

        for step in steps:
            name = step["id"]
            if name == "m7":
                self.assertEqual(handoff()["next"], "resolve_decision")
                with self.assertRaises(Problem):
                    self.dispatch("m7")
                authority.operator_decision(self.store, "demo", self.fence().at, "empty", lambda _: 0)
            state = handoff()
            self.assertIn(name, state["ready"])
            child = self.dispatch(name, [prior] if prior else [])
            self.assertEqual(handoff()["active"], child)
            def write(repo, stage):
                if stage == "implementation":
                    (repo / step["writes"][0]).write_text(name)
            self.runtime.mutate = write
            while True:
                job = self.run_job(once=True)
                status = handoff()
                if job["state"] == "complete":
                    self.assertEqual(status["next"], "inspect_and_assess")
                    break
                self.assertEqual(status["next"], "run")
            self.assertFalse(status["completed"])
            self.assess()
            if name != "all":
                prior = projects.record(self.store, self.fence(), {"kind": "finding", "source": "observation",
                        "text": f"milestone-{name}-claim " + "確認" * 220, "ref": child})["seq"]
        end = handoff()
        self.assertTrue(end["completed"])
        self.assertEqual(end["disposition"], "change")
        self.assertEqual(end["spent"]["sessions"], 2*count+3)
        self.assertEqual(end["spent"]["checks"], count+1)
        self.assertTrue(all("milestone-" not in prompt for key, prompt in self.runtime.prompts
                            if key in ("review", "verification")))
        trace = inspection.trace(self.store, "demo", "R1", self.runtime)
        self.assertEqual(trace["steps"]["m0"]["state"], "historical")
        self.assertEqual(trace["steps"]["all"]["state"], "current")
        counters = inspection.measures(self.store, "demo")
        self.assertEqual(counters["counts"]["authorized"], 1)
        self.assertEqual(counters["counts"]["select"], 1)
        self.assertEqual(counters["counts"]["takeover"], len(sizes))
        self.assertLessEqual(max(sizes), inspection.BRIEF_BYTES)
        self.assertEqual({p.name for p in self.repo.iterdir()},
                         {".git", "test.py", *(f"fixed{i}.txt" for i in range(count))})
        print(json.dumps({"milestones": len(steps), "parent_replacements": len(sizes),
               "operator_grants": 1, "preference_selections": 1, "simulated_sessions": len(self.runtime.prompts),
               "scripted_checks": end["spent"]["checks"], "max_brief_bytes": max(sizes),
               "brief_bytes_total": sum(sizes), "last_sequence": end["seq"],
               "elapsed_seconds": round(time.monotonic()-start, 2)}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
