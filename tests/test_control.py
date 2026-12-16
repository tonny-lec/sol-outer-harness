import os
from unittest.mock import patch

from solharness.common import Problem
from solharness.control import approve, request, proposal, status, claim, recover, summary
from solharness.store import Store
from support import WorkCase
from test_spec import change


class Identity:
    version = "1"

    def identity(self, repo):
        return "runtime-" + self.version


class JobCase(WorkCase):
    def setUp(self):
        super().setUp()
        self.store = Store(self.home)
        self.runtime = Identity()
        self.spec = change()
        self.create()

    def create(self):
        self.store.create("job", self.repo, self.spec)

    def proposal(self):
        return proposal(self.store, "job", self.runtime)

    def approve(self):
        plan = self.proposal()
        return approve(self.store, "job", self.runtime, plan["digest"])

    def take(self, **kwargs):
        return claim(self.store, "job", self.runtime, **kwargs)

    def job(self):
        return self.store.get("job")

    def request(self, kind, **kwargs):
        return request(self.store, "job", kind, **kwargs)


class ControlTest(JobCase):
    def test_bound_approval_idempotent_and_no_unapproved_launch(self):
        with self.assertRaisesRegex(Problem, "approval"):
            self.take()
        plan = self.proposal()
        for key in ("action", "destination", "revision", "scope", "side_effects"):
            self.assertIn(key, plan["grant"])
        with self.assertRaises(Problem):
            approve(self.store, "job", self.runtime, "bogus")
        self.approve()
        self.assertEqual(self.proposal()["digest"], plan["digest"])
        self.approve()
        self.assertEqual(sum(e["kind"] == "approved" for e in self.store.events("job")), 1)
        self.take()
        with self.assertRaises(Problem):
            self.take()
        self.assertEqual(status(self.store, "job")["state"], "running")
        self.assertNotIn("token", str(status(self.store, "job")["owner"]))

    def test_superseded_scope_cannot_run(self):
        self.approve()
        self.runtime.version = "new-version"
        with self.assertRaisesRegex(Problem, "runtime"):
            self.take()
        self.runtime.version = "1"
        (self.repo / "external.py").write_text("change")
        self.assertTrue(status(self.store, "job")["drift"])
        with self.assertRaisesRegex(Problem, "workspace"):
            self.take()
        self.assertFalse(summary(self.store, "job")["verified"])

    def test_workspace_checks_cannot_write_the_state_directory_as_temp(self):
        self.spec["checks"][0]["sandbox"] = "workspace-write"
        self.request("revise", spec=self.spec, reason="build in workspace", revision=1)
        with patch.dict(os.environ, TMPDIR=str(self.root)):
            with self.assertRaisesRegex(Problem, "temporary"):
                self.proposal()

    def test_retraction_preserves_original_and_invalidates_grant(self):
        self.approve()
        previous = self.proposal()
        next_spec = dict(self.spec, intent="修正した要求", constraints=["新しい方針"])
        self.request("revise", spec=next_spec, reason="撤回", revision=1)
        self.assertEqual(self.job()["revision"], 2)
        self.assertEqual(self.store.version("job", 1)["spec"]["intent"], self.spec["intent"])
        self.assertEqual(self.store.version("job", 2)["reason"], "撤回")
        self.assertIsNone(self.job()["grant"])
        with self.assertRaises(Problem):
            approve(self.store, "job", self.runtime, previous["digest"])
        with self.assertRaises(Problem):
            self.request("revise", spec=next_spec, reason="obsolete", revision=1)
        self.assertNotIn(self.spec["intent"], str(self.proposal()))

    def test_pause_cancel_and_dead_owner(self):
        self.approve()
        self.request("pause")
        with self.assertRaises(Problem):
            self.take()
        self.take(resume=True)
        with self.assertRaisesRegex(Problem, "alive"):
            recover(self.store, "job", self.job()["expected"])
        with self.store.edit("job") as (tx, job):
            job["owner"]["pid"] = 100000001
            aid = tx.start(job, "implementation", "implementation", {})
        with self.assertRaises(Problem):
            recover(self.store, "job", "wrong")
        recover(self.store, "job", self.job()["expected"])
        self.assertEqual(self.store.attempt("job", aid)["result"]["outcome"], "interrupted")
        self.assertIsNone(self.job()["owner"])
        self.assertEqual(self.job()["state"], "paused")
        self.assertIsNone(self.job()["grant"])
        self.request("cancel")
        with self.assertRaises(Problem):
            self.take(resume=True)
        self.assertEqual(self.job()["state"], "cancelled")
