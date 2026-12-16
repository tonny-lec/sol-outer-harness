from solharness.store import Store
from solharness.common import Problem
from support import WorkCase
from test_spec import change


class StoreTest(WorkCase):
    def setUp(self):
        super().setUp()
        self.store = Store(self.home)
        self.store.create("job", self.repo, change())

    def test_reopen_and_idempotency(self):
        other = Store(self.home)
        self.assertEqual(self.store.get("job"), other.get("job"))
        self.assertEqual(other.create("job", self.repo, change())["revision"], 1)
        self.assertEqual(len(other.events("job")), 1)
        with self.assertRaises(Problem):
            other.create("job", self.repo, dict(change(), intent="different"))
        self.assertEqual(other.version("job", 1)["spec"]["intent"], change()["intent"])
        self.assertFalse(any(p.name != ".git" for p in self.repo.iterdir()))

    def test_rollback_and_exclusive_runner(self):
        self.store.create("other", self.repo, change())
        with self.assertRaises(ValueError):
            with self.store.edit("job") as (tx, job):
                job["owner"] = {"token": "first"}
                tx.event(job, "uncommitted")
                raise ValueError("rollback")
        self.assertIsNone(self.store.get("job")["owner"])
        with self.store.edit("job") as (tx, job):
            job["owner"] = {"token": "first"}
        with self.assertRaisesRegex(Problem, "workspace"):
            with self.store.edit("other") as (tx, job):
                job["owner"] = {"token": "second"}
        self.assertIsNone(self.store.get("other")["owner"])
        self.assertEqual(self.store.events("job", after=1), [])

    def test_revision_and_attempt_provenance(self):
        with self.store.edit("job") as (tx, job):
            aid = tx.start(job, "implementation", "implementation", {"bytes": 1})
            tx.register(job, aid, 123)
            tx.finish(job, aid, job["expected"], {"outcome": "failed", "reason": "timeout"}, {})
        attempt = self.store.attempt("job", aid)
        self.assertEqual(attempt["revision"], 1)
        self.assertEqual(attempt["result"]["reason"], "timeout")
        self.assertEqual(attempt["stage"], "implementation")
        self.assertEqual(attempt["before"], attempt["after"])
        self.assertIsNotNone(attempt["finished"])
        with self.assertRaises(Problem):
            self.store.attempt("unrelated", aid)
        with self.assertRaises(Problem):
            with self.store.edit("job") as (tx, job):
                tx.finish(job, aid, job["expected"], {"outcome": "done"}, {})
        self.assertEqual(self.store.attempt("job", aid), attempt)
