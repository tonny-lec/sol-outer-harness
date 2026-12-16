"""Model-free process and handoff stress test. The only codex in PATH is a fixture."""
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LongRun(unittest.TestCase):
    def test_replace_parent_at_every_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo, home, tools = root / "dev", root / "state", root / "bin"
            repo.mkdir()
            tools.mkdir()
            (tools / "mode").write_text("long")
            (tools / "git").symlink_to(shutil.which("git"))
            (tools / "python3").symlink_to(sys.executable)
            cli = tools / "codex"
            shutil.copy(ROOT / "tests/fixture_codex.py", cli)
            cli.chmod(0o700)
            env = {"HOME": str(root), "PATH": str(tools), "LANG": "en_US.UTF-8", "TMPDIR": str(root)}
            self.assertEqual(shutil.which("codex", path=env["PATH"]), str(cli))
            subprocess.run(["git", "init", "-q", "-b", "fixture"], env=env, cwd=repo, check=True, timeout=10)

            def call(*args):
                p = subprocess.run([sys.executable, "-I", "-B", ROOT / "sol", "--home", home, *args],
                                   env=env, cwd=root, timeout=15, capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, (p.stderr, p.stdout[:280]))
                return json.loads(p.stdout)

            stages, needs = [], []
            for n in range(10):
                branches = []
                for phase in ("research", "analysis"):
                    key = f"{phase}{n}"
                    stages.append({"id": key, "phase": phase, "needs": needs})
                    branches.append(key)
                needs = [f"work{n}"]
                stages.append({"id": needs[0], "phase": "implementation", "needs": branches})
            for phase in ("review", "verification"):
                stages.append({"id": phase, "phase": phase, "needs": needs})
            spec = {"intent": "Observe bounded context and durable handoffs.", "requirements": {"R1": "fixture"},
                    "stages": stages, "limits": {"max_sessions": 32, "prompt_bytes": 4096, "repairs": 0},
                    "checks": [{"id": "independent", "argv": ["python3", "-B", "test.py"],
                                "covers": ["R1"], "expect": "checked", "share": False}]}
            source = root / "assignment.json"
            source.write_text(json.dumps(spec))
            start = time.monotonic()
            call("create", "--repo", repo, "--id", "chain", "--spec", source)
            plan = call("proposal", "chain")
            call("approve", "chain", "--allow-model", "--digest", plan["digest"])
            for count in range(1, 24):
                step = call("run", "chain", "--once")
                if step["state"] == "complete":
                    break
                self.assertEqual(step["state"], "ready")
            result = call("result", "chain", "--require-verified")
            metrics = call("metrics", "chain")
            self.assertEqual(metrics["sessions"], 32)
            self.assertEqual(metrics["checks"], 1)
            self.assertEqual(metrics["sessions_without_usage"], 0)
            self.assertEqual(metrics["reported_usage"], result["usage"])
            self.assertEqual(result["plan"]["remaining_sessions"], 0)
            self.assertEqual(result["plan"]["remaining_checks"], 0)
            self.assertEqual(result["calls"], 32)
            self.assertEqual(count, 22)
            self.assertEqual(len(set(result["done"].values())), 33)
            self.assertTrue(result["verified"])
            with sqlite3.connect(f"file:{home}/work.sqlite3?mode=ro", uri=True) as db:
                rows = db.execute("SELECT context, result FROM attempts WHERE phase != 'check' ORDER BY id")
                attempts = [(json.loads(c), json.loads(r)) for c, r in rows]
            self.assertTrue(all(a["outcome"] == "done" for _, a in attempts))
            self.assertEqual(len({a["thread_hash"] for _, a in attempts}), 32)
            self.assertLessEqual(max(c["bytes"] for c, _ in attempts), 4096)
            self.assertEqual(metrics["prompt_bytes"], sum(c["bytes"] for c, _ in attempts))
            self.assertEqual(metrics["offloaded_entries"], sum(c["offloaded"] for c, _ in attempts))
            self.assertGreater(max(c["offloaded"] for c, _ in attempts), 80)
            self.assertTrue(all(c["independent"] and not c["selected"] for c, _ in attempts[-2:]))
            self.assertEqual({p.name for p in repo.iterdir()}, {".git", "fixed.txt"})
            self.assertFalse(list(home.glob("turn-*")))
            cursor, events = 0, []
            while True:
                page = call("events", "chain", "--after", str(cursor), "--limit", "19")
                if not page["events"]:
                    break
                self.assertGreater(page["next"], cursor)
                cursor = page["next"]
                events.extend(page["events"])
            self.assertEqual(len(events), len({e["seq"] for e in events}))
            self.assertEqual(events[-1]["kind"], "complete")
            print(json.dumps({
                "mode": "scripted children, no model", "batches": count, "fresh_sessions": len(attempts),
                "check_attempts": 1, "events": len(events), "elapsed_seconds": round(time.monotonic() - start, 2),
                "max_prompt_bytes": max(c["bytes"] for c, _ in attempts),
                "max_offloaded_entries": max(c["offloaded"] for c, _ in attempts),
                "result_bytes": len(json.dumps(result, ensure_ascii=False).encode()),
                "database_bytes": (home / "work.sqlite3").stat().st_size,
            }))


if __name__ == "__main__":
    unittest.main(verbosity=2)
