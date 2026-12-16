import os
from unittest.mock import patch

from solharness.common import Problem
from solharness.workspace import capture, private_home, artifact, delta
from support import WorkCase


class SnapshotTest(WorkCase):
    def test_dirty_unborn_index_content_modes_renames_and_ignores(self):
        empty = capture(self.repo)
        name = "  日本語 file.txt"
        p = self.repo / name
        p.write_text("X")
        a = capture(self.repo)
        self.assertNotEqual(a.id, empty.id)
        self.assertEqual(delta(empty, a)["paths"], [name])
        self.assertEqual(a.id, capture(self.repo).id)
        self.git("add", "--", name)
        b = capture(self.repo)
        self.assertNotEqual(a.id, b.id)
        p.write_text("Y")
        c = capture(self.repo)
        self.assertNotEqual(b.id, c.id)
        p.chmod(0o755)
        d = capture(self.repo)
        self.assertNotEqual(c.id, d.id)
        p.rename(self.repo / "new.txt")
        e = capture(self.repo)
        self.assertEqual(set(delta(d, e)["paths"]), {name, "new.txt"})
        (self.repo / ".gitignore").write_text("dist/\n")
        f = capture(self.repo)
        (self.repo / "dist").mkdir()
        (self.repo / "dist/app").write_text("generated")
        self.assertEqual(capture(self.repo).id, f.id)
        self.assertEqual(self.git("ls-files", "-z"), name + "\0")

    def test_git_environment_does_not_redirect(self):
        (self.repo / "original").write_text("1")
        expected = capture(self.repo)
        with patch.dict(os.environ, GIT_DIR=str(self.root), GIT_WORK_TREE=str(self.root)):
            self.assertEqual(expected.id, capture(self.repo).id)
        nested = self.repo / "inner"
        nested.mkdir()
        with self.assertRaises(Problem):
            capture(nested)

    def test_no_state_in_a_repository_or_through_an_alias(self):
        alias = self.root / "link"
        alias.symlink_to(self.repo, target_is_directory=True)
        for directory in (self.repo, self.repo / ".state", alias / "state", self.repo / ".git" / "x"):
            with self.assertRaises(Problem):
                private_home(directory)
        self.assertFalse((self.repo / ".state").exists())
        self.assertFalse((self.repo / "state").exists())
        self.assertEqual(private_home(self.home).stat().st_mode & 0o777, 0o700)
        (self.home / "work.sqlite3").symlink_to(self.repo / "data")
        with self.assertRaises(Problem):
            private_home(self.home)
        self.assertFalse((self.repo / "data").exists())

    def test_symlinks_and_private_artifacts(self):
        marker = self.root / "offsite"
        marker.write_text("out of scope")
        (self.repo / "link").symlink_to(marker)
        (self.repo / "doc").write_text("ok")
        (self.repo / ".env").write_text("protected")
        snap = capture(self.repo)
        self.assertEqual(artifact(self.repo, "doc", snap.files["doc"])["text"], "ok")
        for name in (".env", "link", ".git/HEAD", "../offsite", str(marker)):
            with self.assertRaises(Problem):
                artifact(self.repo, name, snap.files["doc"])
        (self.repo / "doc").write_text("changed")
        with self.assertRaises(Problem):
            artifact(self.repo, "doc", snap.files["doc"])
        (self.repo / "dir").mkdir()
        (self.repo / "dir/a").write_text("A")
        self.git("add", "--", "dir/a")
        (self.repo / "dir").rename(self.root / "moved")
        (self.repo / "dir").symlink_to(self.root / "moved")
        with self.assertRaises(Problem):
            capture(self.repo)

    def test_branch_change_alone_changes_identity(self):
        snap = capture(self.repo)
        self.git("symbolic-ref", "HEAD", "refs/heads/another")
        self.assertNotEqual(capture(self.repo).id, snap.id)

    def test_submodule_source_edits_and_git_changes_are_distinct(self):
        child = self.repo / "part"
        child.mkdir()
        self.git("init", "-q", "-b", "fixture", repo=child)
        # A synthetic gitlink in the temporary index. No commit or shared remote.
        self.git("update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",part")
        before = capture(self.repo)
        (child / "logic.py").write_text("value = 1")
        edited = capture(self.repo)
        self.assertEqual(delta(before, edited)["paths"], ["part"])
        self.assertFalse(delta(before, edited)["git_changed"])
        self.assertEqual(delta(before, edited, protected=["part"])["outside_scope"], ["part"])
        self.git("symbolic-ref", "HEAD", "refs/heads/other", repo=child)
        switched = capture(self.repo)
        self.assertTrue(delta(edited, switched)["git_changed"])
        (child / "AGENTS.md").write_text("project guidance")
        self.assertTrue(delta(switched, capture(self.repo))["guidance_changed"])
        (child / ".gitignore").write_text("fixtures/\n")
        (child / "fixtures").mkdir()
        ordinary = capture(self.repo)
        protected = capture(self.repo, protected=["part"])
        (child / "fixtures/oracle").write_text("ignored")
        self.assertEqual(capture(self.repo).id, ordinary.id)
        self.assertNotEqual(capture(self.repo, protected=["part"]).id, protected.id)

    def test_ignored_root_instructions_still_affect_the_execution(self):
        (self.repo / ".gitignore").write_text("AGENTS.md\n.codex/\nbuild/\n")
        start = capture(self.repo)
        (self.repo / "AGENTS.md").write_text("first")
        added = capture(self.repo)
        self.assertNotEqual(start.id, added.id)
        self.assertTrue(delta(start, added)["guidance_changed"])
        (self.repo / ".codex").mkdir()
        (self.repo / ".codex/config.toml").write_text("# config")
        config = capture(self.repo)
        self.assertNotEqual(added.id, config.id)
        self.assertTrue(delta(added, config)["guidance_changed"])

    def test_selected_images_are_materialized_from_validated_regular_files(self):
        from solharness.workspace import prepare_images
        (self.repo / "plain.png").write_bytes(b"invalid")
        (self.repo / "secret.png").symlink_to(self.root / "file")
        snap = capture(self.repo)
        for name in ("plain.png", "secret.png", "missing.png"):
            with self.assertRaises(Problem):
                prepare_images(self.repo, [name], self.root, snap)
