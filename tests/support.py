import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class WorkCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "dev project"
        self.repo.mkdir()
        self.home = self.root / "state"
        self.git("init", "-q", "-b", "fixture")

    def git(self, *args, repo=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["HOME"] = str(self.root)
        return subprocess.run(["git", *args], cwd=repo or self.repo, text=True, capture_output=True,
                              env=env, timeout=10, check=True).stdout
