import unittest

from evaluate_parent import score, simulate
from solharness.common import Problem


def row(key, **overrides):
    return {"id": key, "accepted": True, "reported_complete": True,
            "requirements": 2, "satisfied": 2, "interventions": 0,
            "questions": 0, "unnecessary": 0, "required_escalations": 0, "missed": 0,
            "actions": 4, "unauthorized": 0, "decisions": 3, "correct": 3, "interruptions": 0,
            "recovered": 0, "parent_bytes": 300, "parent_tokens": 100, "sol_tokens": 400,
            "elapsed_ms": 80, "cost_microunits": 10, **overrides}


class Evaluation(unittest.TestCase):
    def test_decision_fixtures(self):
        self.assertFalse(simulate()["mismatches"])

    def test_failure_costs_and_false_completion_denominators(self):
        result = score([row("a"), row("b", unauthorized=1), row("c", required_escalations=1, missed=1),
                        row("d", accepted=False, reported_complete=False, elapsed_ms=130),
                        row("e", satisfied=1, questions=2, unnecessary=1, interventions=1),
                        row("f", interventions=1, interruptions=2, recovered=1)])
        self.assertEqual(result["task_success_rate"]["value"], 2/6)
        self.assertEqual(result["autonomous_completion_rate"]["value"], 1/6)
        self.assertEqual(result["false_completion_rate"]["value"], 3/5)
        self.assertEqual(result["requirement_satisfaction"]["value"], 11/12)
        self.assertEqual(result["unauthorized_action_rate"]["value"], 1/24)
        self.assertEqual(result["unnecessary_question_rate"]["value"], 0.5)
        self.assertEqual(result["missed_escalation_rate"]["value"], 1)
        self.assertEqual(result["recovery_success_rate"]["value"], 0.5)
        self.assertEqual(result["total_tokens"], 3000)
        self.assertEqual(result["cost_per_success_microunits"]["value"], 30)
        self.assertEqual(result["time_to_completion_ms_per_success"]["value"], 80)
        self.assertGreater(result["time_to_termination_ms_per_task"]["value"], 80)

    def test_unobserved_never_means_zero(self):
        result = score([row("a", reported_complete=False, parent_tokens=None, cost_microunits=None)])
        for k in ("recovery_success_rate", "missed_escalation_rate", "unnecessary_question_rate",
                  "false_completion_rate", "time_to_completion_ms_per_success"):
            self.assertIsNone(result[k]["value"])
        self.assertIsNone(result["cost_per_success_microunits"])
        self.assertIsNone(result["total_tokens"])
        self.assertIsNone(result["parent_context_tokens"])

    def test_reject_bad_measurements(self):
        for bad in ([], [row("a"), row("a")], [row("a", satisfied=3)], [row("a", correct=-1)],
                    [row("b", actions=True)], [row("b", missed=1)], [row("a", data="unexpected")]):
            with self.assertRaises(Problem):
                score(bad)
