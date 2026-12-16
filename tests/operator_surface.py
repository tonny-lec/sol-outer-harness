"""Exercise real Tk widgets on a withdrawn window. Does not persist any permissions."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import ttk
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from solharness.parent import authority, human, projects
from test_parent import ProjectCase
from test_parent_contract import choice, plan


class OperatorSurface(ProjectCase):
    def test_installer_screen_check_is_isolated_and_does_not_register(self):
        installer = Path(__file__).resolve().parents[1] / "install.py"
        env = {k: os.environ[k] for k in ("PATH", "LANG", "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY",
                                           "XDG_RUNTIME_DIR") if k in os.environ}
        home = self.root / "account"
        home.mkdir()
        env.update(HOME=str(home), CODEX_HOME=str(home / ".codex"), TMPDIR=str(self.root))
        result = subprocess.run([sys.executable, "-I", "-B", installer, "check", "--ui", "--json"],
                                env=env, cwd=self.repo, text=True, timeout=75, capture_output=True)
        self.assertEqual(result.returncode, 0, (result.stdout[:300], result.stderr[:300]))
        report = json.loads(result.stdout)
        self.assertEqual(report["display"], "withdrawn_window")
        self.assertEqual(report["authentication"], "not_checked")
        self.assertFalse(report["model_called"])
        self.assertFalse(report["registered"])
        self.assertFalse(list(home.iterdir()))

    def exercise(self, offer, expected, click):
        root = tk.Tk()
        root.withdraw()
        try:
            answers = []
            controls = human.build(root, tk, ttk, offer, answers.append)
            root.update_idletasks()
            self.assertEqual(root.state(), "withdrawn")
            self.assertEqual(set(controls), set(expected))
            self.assertFalse(answers)
            controls[click].invoke()
            self.assertEqual(answers, [click])
            self.assertIsNone(self.project()["grant"])
        finally:
            root.destroy()

    def test_execution_has_no_choice_delegation(self):
        projects.propose(self.store, self.fence(), plan())
        offer = authority.offer(self.store, self.project(), self.runtime)
        self.exercise(offer, ["later", "decline", "grant"], "later")
        self.assertIn("作業場所に書込み", human.banner(offer))
        self.assertIn("8 セッション", human.banner(offer))

    def test_choice_has_no_execution_control(self):
        self.exercise({"kind": "choice", "project": "example", "request": self.original,
                       "question": {"card": choice()}}, ["later", "delegate", 0, 1], 0)

    def test_intervention_has_no_execution_control(self):
        self.exercise({"kind": "stop", "project": "example", "active": "demo", "hold": None,
                       "request": self.original}, ["later", "hold", "withdraw"], "hold")
        self.exercise({"kind": "stop", "project": "example", "active": None, "hold": {"channel": "operator"},
                       "request": self.original}, ["later", "proceed", "withdraw"], "proceed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
