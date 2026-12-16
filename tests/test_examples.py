from pathlib import Path
import os
import subprocess

from solharness.common import decode
from solharness.inspect import preview
from solharness.store import Store
from support import WorkCase


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ExampleTest(WorkCase):
    def test_validate_explains_the_plan_without_git_or_a_store(self):
        env = dict(os.environ, SOL_HOME=str(self.home))
        p = subprocess.run([EXAMPLES.parent / "sol", "validate", "--spec", EXAMPLES / "feature.json"],
                           env=env, cwd=self.root, capture_output=True, text=True, timeout=8)
        self.assertEqual(p.returncode, 0, p.stderr)
        report = decode(p.stdout)
        self.assertEqual(report["stages"], 8)
        self.assertEqual(report["max_planned_sessions"], 10)
        self.assertEqual(report["gates"], ["build"])
        self.assertEqual(report["no_machine_check"], [])
        self.assertEqual(report["first_batch"], ["read", "edge"])
        self.assertFalse(self.home.exists())
        self.assertFalse((self.root / ".git").exists())

    def test_reject_mandatory_context_overflow_before_create(self):
        raw = decode((EXAMPLES / "fix.json").read_bytes())
        raw["limits"]["prompt_bytes"] = 2048
        raw["constraints"].append("量" * 1000)
        from solharness.common import Problem
        with self.assertRaisesRegex(Problem, "budget"):
            Store(self.home).create("large", self.repo, raw)
        self.assertFalse(Store(self.home).jobs())

    def test_all_examples_are_delegatable_without_model_calls(self):
        store = Store(self.home)
        for path in sorted(EXAMPLES.glob("*.json")):
            with self.subTest(path=path):
                raw = decode(path.read_bytes())
                store.create(path.stem, self.repo, raw)
                self.assertIn(raw["intent"], preview(store, path.stem)["prompt"])
                self.assertEqual(store.get(path.stem)["calls"], 0)
        self.assertEqual(len(store.jobs()), 4)
        self.assertEqual([p.name for p in self.repo.iterdir()], [".git"])

    def exercise(self, name, target, failing, passing):
        check = decode((EXAMPLES / (name + ".json")).read_bytes())["checks"][0]
        self.assertEqual(check["argv"][:4], ["python3", "-I", "-B", "-c"])
        for code, expected in ((failing, False), (passing, True)):
            (self.repo / target).write_text(code)
            proc = subprocess.run(check["argv"], cwd=self.repo, timeout=5, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0 if expected else 1)
            self.assertEqual(check["expect"] in proc.stdout, expected)

    def test_bugfix_acceptance_rejects_omitted_refunds(self):
        self.exercise("fix", "ledger.py",
                      "def net(entries): return sum(x for x in entries if x > 0)",
                      "def net(entries): return sum(entries)")

    def test_project_acceptance_rejects_unmerged_endpoints(self):
        self.exercise("project", "intervals.py", "def merge(pairs): return sorted(pairs)", """
def merge(pairs):
    out = []
    for lo, hi in sorted(pairs):
        if lo > hi:
            raise ValueError
        if out and lo <= out[-1][1]:
            out[-1] = out[-1][0], max(hi, out[-1][1])
        else:
            out.append((lo, hi))
    return out
""")
