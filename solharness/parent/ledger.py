"""Small project snapshots and immutable events sharing the job transaction."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from ..common import decode, encode, ident, now, number, require, text
from ..store import Transaction, _get

MAX_SEQ = 2**63-1


@dataclass(frozen=True)
class Fence:
    project: str
    by: str
    at: int


def initialize(store):
    # Only parent operations need these additive tables. Legacy schema version 1
    # and the existing job rows keep their original meaning.
    with closing(store._connect()) as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='parent_events'").fetchone():
            return
    with store._write() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS parent_projects(id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        conn.execute("""CREATE TABLE IF NOT EXISTS parent_events(
                        project TEXT NOT NULL REFERENCES parent_projects(id),
                        seq INTEGER NOT NULL, at REAL NOT NULL, actor TEXT NOT NULL, channel TEXT NOT NULL,
                        kind TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(project,seq))""")


def load(conn, key):
    row = conn.execute("SELECT data FROM parent_projects WHERE id=?", (ident(key),)).fetchone()
    require(row, "unknown parent project")
    return decode(row[0])


def get(store, key):
    with closing(store._connect()) as conn:
        return load(conn, key)


def active(conn, project):
    key = project["active"]
    require(key, "no active delegation")
    job = _get(conn, key)
    require(job.get("managed", {}).get("project") == project["id"], "unrelated job")
    return job


def assert_fence(p, fence, *, takeover=False, terminal=False):
    require(fence.project == p["id"] and number(fence.at, 1, MAX_SEQ, "version") == p["seq"],
            "stale project version; read brief")
    require(ident(fence.by) == p["owner"] or takeover, "parent changed; read brief")
    require(not p["withdrawn"] or terminal, "project withdrawn")


@contextmanager
def edit(store, fence, *, takeover=False, terminal=False):
    with store._write() as conn:
        p = load(conn, fence.project)
        assert_fence(p, fence, takeover=takeover, terminal=terminal)
        yield Transaction(conn), p


def emit(tx, p, kind, data, *, channel="parent"):
    p["seq"] += 1
    p["updated"] = now()
    p["last"] = kind
    actor = p["owner"] if channel == "parent" else "local-operator"
    tx.conn.execute("INSERT INTO parent_events VALUES (?,?,?,?,?,?,?)",
                    (p["id"], p["seq"], p["updated"], actor, channel, kind, encode(data)))
    tx.conn.execute("UPDATE parent_projects SET data=? WHERE id=?", (encode(p), p["id"]))
    return receipt(p)


def receipt(p):
    return {k: p[k] for k in ("id", "seq", "owner", "revision", "active", "last")}


def create(store, key, by, workspace, request):
    initialize(store)
    root = Path(workspace).expanduser().resolve()
    require(root.is_dir(), "workspace directory missing")
    require(not root.is_relative_to(store.home) and not store.home.is_relative_to(root),
            "workspace and state must be separate")
    text(str(root))
    text(request, 65536)
    p = {"id": ident(key), "owner": ident(by), "repo": str(root), "seq": 0,
         "original": request, "request": request, "revision": 0, "plan": None,
         "plan_event": None, "approved_plan": None, "grant": None, "expected": None,
         "questions": {}, "memory": {}, "intent_event": 1, "used_notes": [],
         "active": None, "done": {}, "attempts": {},
         "spent": {"sessions": 0, "tokens": 0, "unknown": 0, "checks": 0},
         "closure": None, "withdrawn": False, "hold": None, "requires_plan": True, "created": now()}
    with store._write() as conn:
        if conn.execute("SELECT 1 FROM parent_projects WHERE id=?", (key,)).fetchone():
            existing = load(conn, key)
            require(all(existing[k] == p[k] for k in ("repo", "original", "owner")),
                    "parent project identifier already in use")
            return receipt(existing)
        conn.execute("INSERT INTO parent_projects VALUES (?,?)", (key, encode(p)))
        return emit(Transaction(conn), p, "opened", {"request": request, "workspace": str(root)})


def take(store, fence):
    with edit(store, fence, takeover=True, terminal=True) as (tx, p):
        before = p["owner"]
        require(before != fence.by, "already the project owner")
        p["owner"] = fence.by
        return emit(tx, p, "takeover", {"previous": before, "owner": fence.by})


def listing(store, after=0, limit=20):
    number(after, 0, MAX_SEQ, "cursor")
    number(limit, 1, 100, "limit")
    with closing(store._connect()) as conn:
        rows = conn.execute("SELECT rowid,data FROM parent_projects WHERE rowid>? ORDER BY rowid LIMIT ?",
                            (after, limit))
        entries = []
        for row in rows:
            p = decode(row["data"])
            after = row["rowid"]
            entries.append(dict(receipt(p), repo=p["repo"], updated=p["updated"],
                                withdrawn=p["withdrawn"], request=p["request"][:120]))
        return {"projects": entries, "next": after}


def history(store, key, after=0, limit=20):
    number(after, 0, MAX_SEQ, "cursor")
    number(limit, 1, 100, "limit")
    with closing(store._connect()) as conn:
        p = load(conn, key)
        rows = conn.execute("SELECT seq,at,actor,channel,kind FROM parent_events "
                            "WHERE project=? AND seq>? AND seq<=? ORDER BY seq LIMIT ?",
                            (key, after, p["seq"], limit))
        events = [dict(r) for r in rows]
    return {"events": events, "through": p["seq"], "next": events[-1]["seq"] if events else after}


def event(conn, key, seq):
    number(seq, 1, MAX_SEQ, "event")
    row = conn.execute("SELECT * FROM parent_events WHERE project=? AND seq=?", (ident(key), seq)).fetchone()
    require(row, "unknown project event")
    return dict(dict(row), data=decode(row["data"]))


def detail(store, key, seq):
    with closing(store._connect()) as conn:
        return event(conn, key, seq)


def cursor(store, key):
    """One read snapshot, including changes that do not advance the project version."""
    with closing(store._connect()) as conn:
        conn.execute("BEGIN")
        p = load(conn, key)
        child = 0
        if p["active"]:
            child = conn.execute("SELECT coalesce(max(seq),0) FROM events WHERE job=?",
                                 (p["active"],)).fetchone()[0]
        return f"{p['seq']}.{child}"
