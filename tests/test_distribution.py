"""Exercise the public installer only in a disposable account, never this user's HOME."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from solharness.parent.authority import authorize
from solharness.store import Store

ROOT = Path(__file__).resolve().parents[1]
REGISTRATION = ".agents/skills/sol-parent"
BUNDLE = ".local/share/sol-outer-harness"

CODEX = """#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

base = Path(__file__).parent
mode = (base / "mode").read_text()
args = sys.argv[1:]
with (base / "calls").open("a") as log:
    print(" ".join(args), file=log)
assert "UNRELATED_CREDENTIAL" not in os.environ
assert "OPENAI_API_KEY" not in os.environ
print("DO-NOT-PRINT", file=sys.stderr)
if args == ["login", "status"]:
    assert (Path(os.environ["CODEX_HOME"]) / "config.toml").is_file()
    print("DO-NOT-PRINT")
    sys.exit(0 if mode == "signed-in" else 1)
assert not (Path(os.environ["CODEX_HOME"]) / "config.toml").exists()
if args == ["--version"]:
    print("codex-cli 0.177.4")
elif args == ["exec", "--help"]:
    print("--json --sandbox --cd --model -c, --config --image --output-last-message --output-schema")
    print("--ephemeral-legacy" if mode == "old" else "--ephemeral")
elif args == ["sandbox", "--help"]:
    print("-P, --permission-profile")
    if mode != "no-sandbox":
        print("--include-managed-config")
elif args == ["debug", "models", "--bundled"]:
    entry = {"slug": "gpt-6.2-sol", "supported_reasoning_levels":
             [{"effort": "medium" if mode == "no-low" else "low"}]}
    print(json.dumps({"models": [] if mode == "no-model" else [entry]}))
else:
    sys.exit(121)
"""


def run(args, env, cwd, *, code=0, data=""):
    result = subprocess.run(args, cwd=cwd, env=env, timeout=45, text=True, input=data, capture_output=True)
    if "DO-NOT-PRINT" in result.stdout + result.stderr:
        raise AssertionError("private diagnostics escaped the installer")
    if result.returncode != code:
        raise AssertionError((args[1:5], result.returncode, result.stdout[:500], result.stderr[:500]))
    return result.stdout


class InstallTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "業務 account"
        self.cli = self.home / ".local/bin/sol"
        self.skill = self.home / REGISTRATION
        self.app = self.home / BUNDLE
        self.state = self.home / ".local/state/sol-outer"
        self.config = self.home / ".codex/config.toml"
        self.config.parent.mkdir(parents=True)
        self.config.write_text("# managed separately\n")
        (self.home / ".zshrc").write_text("# original shell\n")
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.mode = self.bin / "mode"
        self.mode.write_text("offline")
        (self.bin / "codex").write_text(CODEX)
        (self.bin / "codex").chmod(0o700)
        self.env = {"HOME": str(self.home), "CODEX_HOME": str(self.config.parent),
                    "PATH": f"{self.bin}:{self.cli.parent}:{os.environ['PATH']}",
                    "TMPDIR": str(self.base), "LANG": "en_US.UTF-8",
                    "UNRELATED_CREDENTIAL": "DO-NOT-PRINT", "OPENAI_API_KEY": "DO-NOT-PRINT"}
        self.repo = self.base / "existing project"
        self.repo.mkdir()
        run(["git", "init", "-q", "-b", "fixture"], self.env, self.repo)
        (self.repo / "invoice.py").write_text("# existing changes\n")
        self.source = ROOT

    def intact(self):
        self.assertEqual(sorted(p.name for p in self.repo.iterdir()), [".git", "invoice.py"])
        self.assertEqual((self.repo / "invoice.py").read_text(), "# existing changes\n")
        self.assertEqual(self.config.read_text(), "# managed separately\n")
        self.assertEqual((self.home / ".zshrc").read_text(), "# original shell\n")
        self.assertFalse((self.home / ".codex/AGENTS.md").exists())

    def sol(self, *args, data=""):
        return json.loads(run([self.cli, *args], self.env, self.repo, data=data))

    def checkout(self):
        remote = self.base / "private source"
        self.remote = remote
        remote.mkdir()
        paths = (ROOT / "distribution/files.txt").read_text().splitlines()
        for path in paths:
            dest = remote / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / path, dest)
        run(["git", "init", "-q", "-b", "fixture"], self.env, remote)
        run(["git", "add", "--", *paths], self.env, remote)
        run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
             "commit", "-qm", "distribution fixture"], self.env, remote)
        self.source = self.base / "別 PC の clone"
        run(["git", "clone", "--no-checkout", "--quiet", "--no-local", remote, self.source], self.env, self.base)
        self.switch_to_fixture_revision()
        self.assertTrue((self.source / "install.py").is_file())

    def switch_to_fixture_revision(self):
        revision = run(["git", "rev-parse", "HEAD"], self.env, self.remote).strip()
        run(["git", "switch", "--detach", revision], self.env, self.source)
        self.assertEqual(run(["git", "rev-parse", "HEAD"], self.env, self.source).strip(), revision)
        self.assertEqual(run(["git", "status", "--porcelain"], self.env, self.source), "")

    def assert_active(self, version):
        release = self.app / "releases" / version
        self.assertEqual(self.cli.resolve(strict=True), release / "sol")
        self.assertEqual(self.skill.resolve(strict=True), release / "parent" / REGISTRATION)
        self.assertEqual((self.skill / "SKILL.md").resolve().parents[4], release)
        self.assertIn("references/jobs.md", (self.skill / "SKILL.md").read_text())
        self.assertTrue((self.skill / "references/jobs.md").is_file())
        self.assertTrue((release / "parent/examples/review.json").is_file())
        self.intact()

    def installer(self, *args, code=0):
        output = run([sys.executable, "-I", "-B", self.source / "install.py", *args, "--json"],
                     self.env, self.repo, code=code)
        body = json.loads(output)
        self.assertEqual(body["ok"], code == 0)
        self.assertIs(body["model_called"], False)
        self.assertIs(body["account_access_tested"], False)
        return body

    def fault(self, scenario, *args):
        # Faults exist only in this subprocess. Production accepts no test flags.
        script = """
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
import install
from distribution.layout import Layout

scenario = sys.argv[2]
sys.argv = ["install.py", *sys.argv[3:], "--json"]
orig_link, orig_switch, orig_activate = Path.symlink_to, Path.replace, Layout.activate

def link(self, target, *args, **kw):
    if scenario == "register" and self.name == "sol-parent":
        raise PermissionError("injected second registration failure")
    return orig_link(self, target, *args, **kw)

def switch(self, target):
    if scenario == "switch" and self.name == "current":
        raise OSError("injected switch failure")
    return orig_switch(self, target)

def activate(self, *args):
    if scenario == "concurrent":
        (self.app / "another-file").write_text("preserve")
    return orig_activate(self, *args)

Path.symlink_to, Path.replace, Layout.activate = link, switch, activate
raise SystemExit(install.main())
"""
        output = run([sys.executable, "-I", "-B", "-c", script, str(self.source), scenario, *args],
                     self.env, self.repo, code=2)
        self.assertFalse(json.loads(output)["ok"])

    def test_publication_does_not_leave_half_an_install_or_a_failed_version(self):
        self.checkout()
        self.fault("register")
        self.assertFalse(os.path.lexists(self.cli))
        self.assertFalse(os.path.lexists(self.skill))
        self.assertFalse(os.path.lexists(self.app))
        first = self.installer()["current"]
        with (self.source / "sol").open("a") as f:
            f.write("\n# next revision\n")
        self.fault("switch", "update")
        self.assert_active(first)
        self.assertEqual(self.installer("status")["releases"], [first])
        self.fault("concurrent", "update")
        self.assert_active(first)
        self.assertEqual((self.app / "another-file").read_text(), "preserve")

    def test_unprintable_or_sensitive_path_never_enters_diagnostic(self):
        for part in ("invalid\x1b[2K", "token=DO-NOT-PRINT"):
            self.env["SOL_HOME"] = str(self.home / part)
            self.installer("status", code=2)
            self.assertFalse(self.app.exists())

    def test_check_does_not_install_or_call_a_model(self):
        self.assertTrue((ROOT / "install.py").is_file(), "no user installer exposed")
        result = self.installer("check")
        self.assertEqual(result["authentication"], "not_checked")
        self.assertEqual(result["display"], "not_checked")
        self.assertEqual(result["model"], "gpt-6.2-sol")
        self.assertEqual(result["effort"], "low")
        self.assertEqual(result["smoke"], "review_proposal")
        self.assertRegex(result["git"], r"^[0-9]+\.[0-9]+")
        self.assertFalse(self.app.exists())
        self.assertFalse(self.state.exists())
        self.assertFalse(os.path.lexists(self.cli))
        self.assertFalse(os.path.lexists(self.skill))
        self.assertNotIn("login status", (self.bin / "calls").read_text())
        self.intact()

    def test_clone_install_switch_rollback_uninstall_and_preserve_records(self):
        self.checkout()
        initial = self.installer("check")["candidate"]
        self.assertEqual(len(initial), 64)
        self.installer("--expect", "f"*64, code=2)
        self.installer("--dry-run")
        self.assertFalse(self.app.exists())
        first = self.installer("--expect", initial)
        self.assertEqual(first["current"], initial)
        self.assertTrue(first["changed"])
        self.assertEqual(first["path"], "ready")
        self.assert_active(initial)
        self.assertFalse(self.installer()["changed"])
        self.assertEqual(self.installer("smoke")["smoke"], "review_proposal")
        self.assertFalse(self.state.exists())
        self.assertEqual(run(["git", "status", "--porcelain"], self.env, self.source), "")

        original = "集計処理をレビューしてください。"
        opened = self.sol("parent", "open", "audit", "--repo", self.repo, "--by", "first", data=original)
        self.sol("parent", "plan", "audit", "--by", "first", "--at", str(opened["seq"]),
                 "--input", self.source / "parent/examples/review.json")
        self.assertEqual(self.sol("parent", "brief", "audit")["next"], "review_proposal")
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
        db = self.state / "work.sqlite3"
        before = db.read_bytes()
        self.assertEqual(db.stat().st_mode & 0o777, 0o600)

        # The unmodified, working installation survives a broken new checkout.
        launcher = self.source / "sol"
        old = launcher.read_bytes()
        launcher.write_text("#!/usr/bin/env python3\nraise SystemExit(11)\n")
        self.installer("update", code=2)
        self.assert_active(initial)
        launcher.write_bytes(old)
        (self.remote / "sol").write_bytes(old + b"\n# tested update\n")
        run(["git", "add", "--", "sol"], self.env, self.remote)
        run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
             "commit", "-qm", "second fixture version"], self.env, self.remote)
        run(["git", "fetch", "origin"], self.env, self.source)
        self.switch_to_fixture_revision()
        self.assert_active(initial)
        self.installer(code=2)  # changing the active release is a separate decision
        planned = self.installer("update", "--dry-run")
        self.assertTrue(planned["would_change"])
        self.assert_active(initial)
        updated = self.installer("update", "--expect", planned["candidate"])
        second = updated["current"]
        self.assertNotEqual(initial, second)
        self.assertEqual(updated["previous"], initial)
        self.assert_active(second)
        self.assertEqual(set(self.installer("status")["releases"]), {initial, second})
        self.assertFalse(self.installer("update")["changed"])
        self.installer("rollback", "0"*64, code=2)
        self.installer("rollback", initial, "--dry-run")
        self.assert_active(second)
        self.installer("rollback", initial)
        self.assert_active(initial)
        self.assertEqual(db.read_bytes(), before)
        self.assertEqual(self.sol("parent", "show", "audit", "intent")["original"], original)

        # The managed copy remains usable even after the source tree is moved.
        self.source = self.source.rename(self.base / "移動後")
        self.installer("smoke")
        self.installer("uninstall", "--dry-run")
        self.assert_active(initial)
        clone, self.source = self.source, self.app / "current"
        self.assertTrue(self.installer("uninstall")["changed"])
        self.source = clone
        self.assertFalse(self.installer("uninstall")["changed"])
        self.assertFalse(os.path.lexists(self.cli))
        self.assertFalse(os.path.lexists(self.skill))
        self.assertFalse(os.path.lexists(self.app))
        self.assertEqual(before, db.read_bytes())
        self.installer()
        self.assertEqual(self.sol("parent", "show", "audit", "intent")["original"], original)
        self.assertIsNone(self.sol("parent", "show", "audit", "grant")["grant"])
        self.installer("uninstall")
        self.intact()

    def test_authentication_is_explicit_sanitized_and_does_not_prove_entitlement(self):
        self.assertEqual(self.installer("check", "--auth", code=2)["authentication"], "unconfirmed")
        self.mode.write_text("signed-in")
        self.assertEqual(self.installer("check", "--auth")["authentication"], "credentials_present")
        self.assertEqual((self.bin / "calls").read_text().splitlines().count("login status"), 2)
        self.assertFalse(self.app.exists())
        self.intact()

    def test_incompatible_cli_never_activates(self):
        for mode, detail in (("old", "--ephemeral"), ("no-model", "Sol"), ("no-low", "low"),
                             ("no-sandbox", "--include-managed-config")):
            with self.subTest(mode=mode):
                self.mode.write_text(mode)
                self.assertIn(detail, self.installer(code=2)["error"])
                self.assertFalse(self.app.exists())
                self.assertFalse(os.path.lexists(self.cli))
                self.assertFalse(os.path.lexists(self.skill))
                self.intact()

    def test_original_doctor_and_full_distribution_check_are_distinct(self):
        self.mode.write_text("no-sandbox")
        original = json.loads(run([ROOT / "sol", "doctor"], self.env, self.repo))
        self.assertEqual(original["effort"], "low")
        self.assertNotIn("sandbox --help", (self.bin / "calls").read_text())
        run([ROOT / "sol", "doctor", "--full"], self.env, self.repo, code=2)
        self.assertIn("sandbox --help", (self.bin / "calls").read_text())
        self.assertFalse(self.state.exists())

    def test_broken_parent_skill_cannot_replace_the_command(self):
        self.checkout()
        version = self.installer()["current"]
        skill = self.source / "parent" / REGISTRATION / "SKILL.md"
        skill.write_text(skill.read_text().replace("name: sol-parent", "name: changed-name"))
        self.installer("update", code=2)
        self.assert_active(version)
        self.assertEqual(self.installer("status")["releases"], [version])

    def test_smoke_rejects_expanded_effects_in_a_valid_example(self):
        self.checkout()
        draft = self.source / "parent/examples/review.json"
        plan = json.loads(draft.read_text())
        step = plan["steps"][0]
        del step["strategy"]
        step["stages"] = [{"id": "inspect", "phase": "review", "web_search": "live"}]
        draft.write_text(json.dumps(plan, ensure_ascii=False))
        self.assertEqual(json.loads(run([self.source / "sol", "parent", "validate", "--input", draft],
                                        self.env, self.repo))["kind"], "report")
        rejected = self.installer(code=2)
        self.assertIn("承認案", rejected["error"])
        self.assertFalse(self.app.exists())
        self.assertFalse(self.state.exists())
        self.assertTrue(all(not line.startswith("exec ") or line == "exec --help"
                            for line in (self.bin / "calls").read_text().splitlines()))

    def test_conflicts_refuse_even_dangling_symlinks(self):
        for path in (self.cli, self.skill, self.config.parent / "skills/sol-parent", self.app):
            with self.subTest(path=path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(self.base / "gone")
                self.installer(code=2)
                self.assertEqual(path.readlink(), self.base / "gone")
                for other in (self.app, self.cli, self.skill):
                    if path != other:
                        self.assertFalse(os.path.lexists(other))
                path.unlink()
        self.skill.mkdir()
        (self.skill / "SKILL.md").write_text("local")
        self.installer(code=2)
        self.assertEqual((self.skill / "SKILL.md").read_text(), "local")
        self.assertFalse(self.app.exists())
        self.intact()

    def test_uninstall_never_removes_a_replacement_or_user_file(self):
        release = self.installer()["current"]
        self.cli.unlink()
        self.cli.write_text("user command")
        self.installer("uninstall", code=2)
        self.assertEqual(self.cli.read_text(), "user command")
        self.assertTrue(self.skill.is_symlink())
        self.cli.unlink()
        self.assertTrue(self.installer()["changed"])
        self.assert_active(release)
        (self.app / "keep.txt").write_text("user data")
        self.installer("uninstall", code=2)
        self.assertEqual((self.app / "keep.txt").read_text(), "user data")
        (self.app / "keep.txt").unlink()
        (self.skill / "SKILL.md").write_text("# edited locally")
        self.installer("uninstall", code=2)
        self.assertEqual((self.skill / "SKILL.md").read_text(), "# edited locally")
        self.assertTrue(self.cli.is_symlink())
        self.intact()

    def test_git_or_redirected_destination_is_out_of_scope(self):
        (self.home / ".local").symlink_to(self.repo)
        self.installer(code=2)
        self.assertFalse(self.skill.exists())
        (self.home / ".local").unlink()
        (self.home / ".agents").mkdir()
        (self.home / ".agents/.git").write_text("gitdir: elsewhere")
        self.installer(code=2)
        self.assertFalse(self.app.exists())
        self.intact()

    def test_state_precedence_and_active_runner(self):
        self.env["XDG_STATE_HOME"] = str(self.home / "xdg")
        self.assertEqual(self.installer("check")["state"], str(self.home / "xdg/sol-outer"))
        self.env["SOL_HOME"] = str(self.repo / "state")
        self.installer(code=2)
        self.env["SOL_HOME"] = str(self.home / "custom")
        first = self.installer()
        self.assertEqual(first["state"], self.env["SOL_HOME"])
        self.sol("list")
        db = self.home / "custom/work.sqlite3"
        self.assertTrue(db.exists())
        with sqlite3.connect(db) as conn:
            conn.execute("INSERT INTO jobs(id,repo,owner,data) VALUES('one','test','active','{}')")
        data = db.read_bytes()
        self.installer("uninstall", code=2)
        self.assertEqual(db.read_bytes(), data)
        self.assert_active(first["current"])
        self.assertFalse(self.state.exists())
        self.intact()

    def test_runtime_update_marks_old_grant_stale(self):
        self.checkout()
        self.installer()
        self.sol("parent", "open", "audit", "--repo", self.repo, "--by", "first",
                 data="計算をレビューする")
        example = self.source / "parent/examples/review.json"
        proposed = self.sol("parent", "plan", "audit", "--by", "first", "--at", "1", "--input", example)
        # The test simulates a human on the same runtime, without invoking a model or real UI.
        with patch.dict(os.environ, self.env, clear=True):
            authorize(Store(self.state), "audit", proposed["seq"], None, lambda _: "grant")
        approved = self.sol("parent", "brief", "audit")
        self.assertEqual(approved["authorization"], "scoped")
        with (self.source / "solharness/context.py").open("a") as stream:
            stream.write("\n# new runtime\n")
        self.installer("update")
        stale = self.sol("parent", "brief", "audit")
        self.assertEqual(stale["authorization"], "stale")
        self.assertEqual(stale["next"], "inspect_and_replan")
        run([self.cli, "parent", "dispatch", "audit", "inspect", "--by", "first",
             "--at", str(stale["seq"])], self.env, self.repo, code=2)
        self.sol("parent", "plan", "audit", "--by", "first", "--at", str(stale["seq"]),
                 "--refresh", "--reason", "利用中の版が変わったため", "--input", example)
        follow = self.sol("parent", "brief", "audit")
        self.assertEqual(follow["next"], "review_proposal")
        self.assertEqual(follow["spent"]["sessions"], 0)
        self.assertIsNone(follow["approval_event"])
        self.intact()

    def test_no_codex_or_missing_path_and_shadowed_path(self):
        for tool in ("git", "python3"):
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.env["PATH"] = str(self.bin)
        installed = self.installer()
        self.assertEqual(installed["path"], "missing")
        other = self.bin / "sol"
        other.write_text("#!/bin/sh\nexit 111\n")
        other.chmod(0o700)
        self.assertEqual(self.installer("smoke")["path"], "shadowed")
        self.assert_active(installed["current"])
        (self.bin / "codex").unlink()
        self.assertIn("codex", self.installer("smoke", code=2)["error"])
        self.installer("uninstall")
        self.assertTrue(other.is_file())
        self.installer(code=2)
        self.assertFalse(os.path.lexists(self.cli))
        self.intact()

    def test_only_indexed_regular_files_and_unmodified_tree(self):
        self.checkout()
        index = self.source / "distribution/files.txt"
        original = index.read_bytes()
        index.write_bytes(b".\n" + original)
        self.installer(code=2)
        index.write_bytes(b"../private\n" + original)
        self.installer(code=2)
        index.write_bytes(original)
        sample = self.source / "parent/examples/review.json"
        backup = sample.rename(self.base / "other.json")
        sample.symlink_to(backup)
        self.installer(code=2)
        sample.unlink()
        backup.rename(sample)
        (self.source / "private-notes.txt").write_text("DO-NOT-PRINT")
        (self.source / "solharness/local-notes.txt").write_text("DO-NOT-PRINT")
        (self.source / "solharness/do_not_package.py").write_text("raise Exception()")
        version = self.installer()["current"]
        release = self.app / "releases" / version
        self.assertEqual({str(p.relative_to(release)) for p in release.rglob("*") if p.is_file()},
                         set(original.decode().splitlines()))
        (release / "empty").mkdir()
        self.installer("uninstall", code=2)
        self.assertTrue((release / "empty").is_dir())
        self.assert_active(version)

    def test_refuse_insecure_state_and_unowned_installation(self):
        self.app.mkdir(parents=True, mode=0o700)
        self.installer(code=2)
        self.assertFalse(list(self.app.iterdir()))
        self.app.rmdir()
        self.state.mkdir(parents=True)
        self.state.chmod(0o755)
        self.installer(code=2)
        self.state.chmod(0o700)
        unreadable = self.state / "work.sqlite3"
        unreadable.write_bytes(b"existing content is preserved")
        self.installer(code=2)
        self.assertEqual(unreadable.read_bytes(), b"existing content is preserved")
        self.assertFalse(self.app.exists())
        self.env["SOL_HOME"] = "relative"
        self.installer(code=2)
        self.env["SOL_HOME"] = str(self.app / "state")
        self.installer(code=2)
        self.assertFalse(self.app.exists())
        self.intact()

    def test_nonstandard_wal_state_never_creates_sqlite_side_files(self):
        self.installer()
        self.sol("list")
        db = self.state / "work.sqlite3"
        conn = sqlite3.connect(db)
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode = WAL").fetchone()[0], "wal")
        finally:
            conn.close()
        content = db.read_bytes()
        self.assertEqual(list(self.state.iterdir()), [db])
        self.installer("uninstall", code=2)
        self.assertEqual(list(self.state.iterdir()), [db])
        self.assertEqual(db.read_bytes(), content)
        self.assertTrue(self.skill.is_symlink())
