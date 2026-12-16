import unittest
from pathlib import Path
from solharness.common import Problem
from solharness.context import assemble
from solharness.spec import normalize
from test_spec import change, answer


def claim(i, key, summary, observed="now", **kwargs):
    return {"id": i, "stage": key, "revision": 2, "after": observed,
            "result": {"outcome": "done", "report": answer(summary=summary, **kwargs)}}


class ContextTest(unittest.TestCase):
    def setUp(self):
        self.spec = normalize(dict(change(), workflow="feature"))
        self.reports = [claim(1, "research", "corrected initial guess"),
                        claim(2, "analysis", "independent finding"),
                        claim(3, "planning", "direct plan", records=[
                            {"kind": "correction", "text": "observed replacement", "source": "A1.summary"}])]
        self.folder = Path("/external/records")

    def build(self, stage, **kwargs):
        s = next(s for s in self.spec["stages"] if s["id"] == stage)
        return assemble(self.spec, s, 2, "now", self.reports, self.folder, **kwargs)

    def test_user_skill_cannot_be_mistaken_for_the_child_assignment(self):
        for stage in self.spec["stages"]:
            if stage["phase"] != "check":
                prompt = self.build(stage["id"]).prompt
                self.assertIn("Do not delegate or invoke sol-parent", prompt)
                self.assertIn("Assignment (JSON)", prompt)

    def test_handoff_includes_only_valid_ancestors(self):
        self.reports.extend([dict(claim(4, "analysis", "earlier version"), revision=1),
                             claim(5, "testing", "future guess"),
                             claim(6, "architecture", "older fact", "before")])
        bundle = self.build("implementation")
        self.assertIn("direct plan", bundle.prompt)
        self.assertIn("observed replacement", bundle.prompt)
        self.assertIn("independent finding", bundle.records)
        self.assertIn('"fresh":false', bundle.records)
        for old in ("future guess", "earlier version", "corrected initial guess"):
            self.assertNotIn(old, bundle.records + bundle.prompt)
        self.assertLess(bundle.records.index("direct plan"), bundle.records.index("older fact"))

    def test_independent_verification_does_not_inherit_verdicts(self):
        self.reports.append(claim(4, "implementation", "author says it passes"))
        for stage in ("review", "verification"):
            bundle = self.build(stage, feedback=[{"summary": "reviewer verdict"}], paths=["src/added.py"])
            self.assertFalse(bundle.records)
            self.assertNotIn("author says", bundle.prompt)
            self.assertNotIn("reviewer verdict", bundle.prompt)
            self.assertNotIn("direct plan", bundle.prompt)
            self.assertNotIn("/external/", bundle.prompt)
            self.assertIn("src/added.py", bundle.prompt)
            self.assertIn("負数も保存する", bundle.prompt)

    def test_budget_is_bytes_and_required_content_never_silently_drops(self):
        self.spec["limits"]["prompt_bytes"] = 3072
        self.reports[0] = claim(1, "research", "基" * 1000)
        self.reports[2] = claim(3, "planning", "計" * 1000)
        a = self.build("implementation")
        self.assertLessEqual(len(a.prompt.encode()), 3072)
        self.assertEqual(a.manifest["bytes"], len(a.prompt.encode()))
        self.assertGreater(a.manifest["offloaded"], 0)
        self.assertIn("計" * 1000, a.records)
        self.assertIn("records.jsonl", a.prompt)
        self.assertEqual(a, self.build("implementation"))
        self.spec["constraints"].append("変" * 1000)
        with self.assertRaisesRegex(Problem, "budget"):
            self.build("implementation")

    def test_failure_context_only_to_repair(self):
        packet = self.build("implementation", feedback=[{"summary": "R1 negative control"}])
        self.assertIn("R1 negative control", packet.prompt)
        self.assertIn("refinement", packet.prompt)

    def test_withheld_check_is_not_exposed_to_implementer(self):
        check = self.spec["checks"][0]
        check.update(share=False, argv=["withheld-command"], expect="secret-oracle-signal")
        from solharness.scheduler import _counterexample
        failure = _counterexample(dict(check, phase="check"), 7, {"process": {"exit": 1, "matched": False}})
        bundle = self.build("implementation", feedback=[failure])
        self.assertNotIn("withheld-command", bundle.prompt)
        self.assertNotIn("secret-oracle-signal", bundle.prompt)
        self.assertIn("unit", bundle.prompt)
