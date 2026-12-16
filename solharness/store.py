"""Local, durable work records. All state transitions use short SQLite transactions."""
from contextlib import contextmanager, closing
import os
import sqlite3

from .common import Problem, decode, encode, ident, now, number, require
from .context import preflight
from .spec import normalize
from .workspace import capture, private_home, repo_root


DDL = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, owner TEXT, data TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_runner ON jobs(repo) WHERE owner IS NOT NULL;
CREATE TABLE IF NOT EXISTS revisions (
    job TEXT NOT NULL REFERENCES jobs(id), revision INTEGER NOT NULL, created REAL NOT NULL,
    base TEXT NOT NULL, reason TEXT NOT NULL, spec TEXT NOT NULL, PRIMARY KEY(job, revision)
);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY, job TEXT NOT NULL, revision INTEGER NOT NULL,
    stage TEXT NOT NULL, phase TEXT NOT NULL, before TEXT NOT NULL, after TEXT,
    started REAL NOT NULL, finished REAL, pid INTEGER, context TEXT NOT NULL,
    progress TEXT, result TEXT, changes TEXT,
    FOREIGN KEY(job, revision) REFERENCES revisions(job, revision)
);
CREATE INDEX IF NOT EXISTS by_job ON attempts(job, id);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY, job TEXT NOT NULL, revision INTEGER NOT NULL,
    at REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL,
    FOREIGN KEY(job, revision) REFERENCES revisions(job, revision)
);
CREATE INDEX IF NOT EXISTS by_cursor ON events(job, seq);
PRAGMA user_version = 1;
COMMIT;
"""


def revision(job_id, repo, rev, spec, fingerprint):
    return {"id": job_id, "repo": str(repo), "revision": rev, "spec": spec,
            "expected": fingerprint, "state": "ready", "reason": "approval_required",
            "done": {}, "calls": 0, "usage": {}, "repairs": 0, "feedback": {}, "gates": [],
            "paths": [], "parts": {}, "last": [], "runtime": None, "owner": None, "control": None, "grant": None}


def _unpack(row, keys):
    require(row is not None, "record not found")
    d = dict(row)
    for key in keys:
        if d[key] is not None:
            d[key] = decode(d[key])
    return d


def _get(conn, job_id):
    row = conn.execute("SELECT data FROM jobs WHERE id=?", (ident(job_id),)).fetchone()
    require(row, "unknown job")
    return decode(row["data"])


class Transaction:
    def __init__(self, conn):
        self.conn = conn

    def insert(self, job):
        self.conn.execute("INSERT INTO jobs(id,repo,data) VALUES (?,?,?)",
                          (job["id"], job["repo"], encode(job)))
        self.version(job, "original")

    def save(self, job):
        owner = job["owner"]["token"] if job["owner"] else None
        try:
            self.conn.execute("UPDATE jobs SET owner=?,data=? WHERE id=?", (owner, encode(job), job["id"]))
        except sqlite3.IntegrityError as exc:
            raise Problem("another runner owns this workspace") from exc

    def event(self, job, kind, **data):
        self.conn.execute("INSERT INTO events(job,revision,at,kind,data) VALUES (?,?,?,?,?)",
                          (job["id"], job["revision"], now(), kind, encode(data)))

    def version(self, job, reason):
        self.conn.execute("INSERT INTO revisions VALUES (?,?,?,?,?,?)",
                          (job["id"], job["revision"], now(), job["expected"], reason,
                           encode(job["spec"])))
        self.event(job, "revision", workspace=job["expected"])

    def start(self, job, stage, phase, context):
        cursor = self.conn.execute(
            "INSERT INTO attempts(job,revision,stage,phase,before,started,context) VALUES (?,?,?,?,?,?,?)",
            (job["id"], job["revision"], stage, phase, job["expected"], now(), encode(context)))
        self.event(job, "attempt_started", attempt=cursor.lastrowid, stage=stage, phase=phase)
        return cursor.lastrowid

    def register(self, job, aid, pid):
        cursor = self.conn.execute(
            "UPDATE attempts SET pid=? WHERE id=? AND job=? AND revision=? AND pid IS NULL AND finished IS NULL",
            (pid, aid, job["id"], job["revision"]))
        require(cursor.rowcount == 1, "child registration rejected")

    def progress(self, job, aid, stats):
        cursor = self.conn.execute(
            "UPDATE attempts SET progress=? WHERE id=? AND job=? AND revision=? AND finished IS NULL",
            (encode(stats), aid, job["id"], job["revision"]))
        require(cursor.rowcount == 1, "closed attempt")

    def used_thread(self, job, aid, thread_hash):
        # Check both concurrent and finished attempts, including previous
        # revisions. The first progress write shares this transaction.
        candidates = self.conn.execute(
            "SELECT progress,result FROM attempts WHERE job=? AND id<>? "
            "AND (instr(progress,?)>0 OR instr(result,?)>0)",
            (job["id"], aid, thread_hash, thread_hash))
        return any(data and decode(data).get("thread_hash") == thread_hash
                   for row in candidates for data in row)

    def finish(self, job, aid, after, result, changes):
        cursor = self.conn.execute(
            "UPDATE attempts SET after=?,finished=?,result=?,changes=? "
            "WHERE id=? AND job=? AND revision=? AND finished IS NULL",
            (after, now(), encode(result), encode(changes), aid, job["id"], job["revision"]))
        require(cursor.rowcount == 1, "closed attempt")
        self.event(job, "attempt_finished", attempt=aid, outcome=result["outcome"], workspace=after)

    def active(self, job):
        return [dict(row) for row in self.conn.execute(
            "SELECT id,pid,stage,phase FROM attempts WHERE job=? AND finished IS NULL", (job["id"],))]


class Store:
    def __init__(self, path):
        self.home = private_home(path)
        self.db = self.home / "work.sqlite3"
        with closing(self._connect()) as conn:
            os.chmod(self.db, 0o600)
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            require(version in (0, 1), "unsupported state schema")
            if version == 0:
                conn.executescript(DDL)

    def _connect(self):
        conn = sqlite3.connect(self.db, isolation_level=None, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA synchronous = FULL")
        return conn

    @contextmanager
    def _write(self):
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def create(self, job_id, repo, raw):
        spec = normalize(raw)
        preflight(spec)
        root = repo_root(repo)
        require(not root.is_relative_to(self.home) and not self.home.is_relative_to(root),
                "workspace and state must be separate")
        job = revision(ident(job_id), root, 1, spec, capture(root, protected=spec["protected"]).id)
        with self._write() as conn:
            if conn.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                existing = _get(conn, job_id)
                require(existing["repo"] == str(root) and existing["spec"] == spec,
                        "job identifier already in use for another request")
                return existing
            Transaction(conn).insert(job)
        return job

    @contextmanager
    def edit(self, job_id):
        with self._write() as conn:
            job = _get(conn, job_id)
            tx = Transaction(conn)
            yield tx, job
            tx.save(job)

    def get(self, job_id):
        with closing(self._connect()) as conn:
            return _get(conn, job_id)

    def jobs(self):
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT data FROM jobs ORDER BY rowid DESC LIMIT 100")
            return [{k: j[k] for k in ("id", "state", "revision", "reason")}
                    for j in (decode(row["data"]) for row in rows)]

    def version(self, job_id, rev):
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM revisions WHERE job=? AND revision=?",
                               (job_id, rev)).fetchone()
            return _unpack(row, ["spec"])

    def events(self, job_id, after=0, limit=50):
        number(after, 0, 2**63-1, "cursor")
        number(limit, 1, 200, "limit")
        with closing(self._connect()) as conn:
            _get(conn, job_id)
            rows = conn.execute("SELECT * FROM events WHERE job=? AND seq>? ORDER BY seq LIMIT ?",
                                (job_id, after, limit))
            return [_unpack(row, ["data"]) for row in rows]

    def attempt(self, job_id, aid):
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM attempts WHERE job=? AND id=?", (job_id, aid)).fetchone()
            return _unpack(row, ["context", "result", "progress", "changes"])

    def active(self, job_id):
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT id,pid,stage,phase,started,progress FROM attempts "
                                "WHERE job=? AND finished IS NULL ORDER BY id", (job_id,))
            return [_unpack(row, ["progress"]) for row in rows]

    def accepted(self, job):
        ids = set(job["done"].values())
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT id,stage,phase,revision,after,result FROM attempts "
                                "WHERE job=? AND revision=? AND finished IS NOT NULL ORDER BY id",
                                (job["id"], job["revision"]))
            return [_unpack(row, ["result"]) for row in rows if row["id"] in ids]

    @contextmanager
    def measurements(self, job_id, rev):
        """Stream the ledger from one read snapshot, including superseded attempts."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            latest = _get(conn, job_id)["revision"]
            if rev is not None:
                number(rev, 1, latest, "revision")
            args = (job_id, rev, rev)
            events = conn.execute("SELECT kind, COUNT(*) AS n FROM events WHERE job=? "
                                  "AND (revision=? OR ? IS NULL) GROUP BY kind", args)
            counts = {e["kind"]: e["n"] for e in events}
            rows = conn.execute("SELECT phase,started,finished,context,result FROM attempts "
                                "WHERE job=? AND (revision=? OR ? IS NULL) ORDER BY id", args)
            yield latest, counts, (_unpack(row, ["context", "result"]) for row in rows)
