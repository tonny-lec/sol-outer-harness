"""Attenuate a grant into one job, then fence every launch and recovery."""
import uuid

from ..common import array, as_bytes, digest, ident, number, require
from ..context import assemble, preflight
from ..control import _proposal, apply_control, release, waiting_gates
from ..store import revision
from .authority import require_child, require_grant, snapshot
from .contract import allocation, available
from .ledger import assert_fence, edit, emit, get, load
from .projects import blocked


def candidates(p):
    if not p["grant"] or p["requires_plan"] or p["active"] or p["closure"] or p["withdrawn"] or p["hold"]:
        return []
    return [k for k, step in p["plan"]["steps"].items() if k not in p["done"]
            and set(step["needs"]) <= p["done"].keys() and not blocked(p, k)
            and available(p, step) >= step["sessions"]
            and p["attempts"].get(k, 0) < step["attempts"]]


def _handoff(p, notes):
    keys = [str(number(s, 1, p["seq"], "note")) for s in array(notes, 8)]
    require(len(keys) == len(set(keys)) and set(keys) <= p["memory"].keys(),
            "handoff must cite distinct current notes")
    require(all(int(s) >= p["intent_event"] for s in keys), "note predates the current objective")
    result = [dict(p["memory"][s], event=int(s),
                   workspace_matches=p["memory"][s]["workspace"] == p["expected"]) for s in keys]
    require(len(as_bytes(result)) <= 8192, "select a smaller handoff")
    return result


def dispatch(store, fence, key, runtime, notes=None):
    key = ident(key)
    p = get(store, fence.project)
    assert_fence(p, fence)
    require(p["grant"], "no current execution grant")
    observed, identity = snapshot(store, p, runtime)
    with edit(store, fence) as (tx, p):
        require_grant(p, identity)
        require(p["expected"] == observed, "workspace changed; replan")
        require(key in candidates(p), "milestone not eligible; inspect prerequisites, decisions and budgets")
        doc = p["plan"]
        step = doc["steps"][key]
        spec = allocation(p, step)
        preflight(spec, origins=step["origins"])
        handoff = _handoff(p, [] if notes is None else notes)
        if handoff:
            for stage in spec["stages"]:
                assemble(spec, stage, 1, observed, [], None, handoff=handoff, origins=step["origins"])
        job = revision("m-" + uuid.uuid4().hex, p["repo"], 1, spec, observed)
        job["managed"] = {"project": p["id"], "step": key, "revision": p["revision"],
                          "kind": doc["kind"], "review_findings": [],
                          "grant": p["grant"]["digest"], "spec_digest": digest(spec),
                          "baseline": step["baseline"], "base": observed, "origins": step["origins"],
                          "max_check_runs": step["max_check_runs"], "check_runs": 0,
                          "handoff": handoff, "blocked_signatures": [], "unknown_usage": False}
        p["active"] = job["id"]
        p["used_notes"] = sorted(set(p["used_notes"]) | {n["event"] for n in handoff})
        p["attempts"][key] = p["attempts"].get(key, 0) + 1
        if waiting_gates(job):
            job["reason"] = "gate"
        else:
            job.update(grant=_proposal(job, identity), reason="approved")
        tx.insert(job)
        tx.event(job, "delegated", project=p["id"], revision=p["revision"], step=key,
                 digest=p["grant"]["digest"])
        return emit(tx, p, "dispatched", {"job": job["id"], "step": key, "limits": spec["limits"],
                    "workspace": observed, "handoff": [n["event"] for n in handoff],
                    "grant": p["grant"]["digest"], "gates": waiting_gates(job)})


def _failure(job):
    return digest([job["expected"], job["reason"], sorted(job["done"]), job["repairs"]])


def stalled(p, job):
    if job["state"] != "blocked":
        return False
    meta = job["managed"]
    counts = p["attempts"][meta["step"]]
    maximum = p["plan"]["steps"][meta["step"]]["attempts"]
    return counts >= maximum or _failure(job) in meta["blocked_signatures"]


def admit(tx, job, fence, runtime_id):
    """Runs inside control.claim, in the very same transaction as acquiring the workspace."""
    p = load(tx.conn, fence.project)
    assert_fence(p, fence)
    require_child(p, job, runtime_id)
    require(not job["control"], "pending intervention")
    meta = job["managed"]
    require(not meta["unknown_usage"] or not job["spec"]["limits"]["max_tokens"],
            "cannot resume under a token limit with unknown usage")
    if job["state"] == "blocked":
        require(not stalled(p, job), "no progress or retry allowance exhausted; inspect and replan")
        meta["blocked_signatures"].append(_failure(job))
        p["attempts"][meta["step"]] += 1
    emit(tx, p, "started", {"job": job["id"], "step": meta["step"], "from": job["state"],
                           "grant": job["grant"]["digest"]})


def reconcile(tx, job, fence, observed, attempts):
    """Never adopt unconfirmed edits into an approved plan, even on a dead writer."""
    p = load(tx.conn, fence.project)
    assert_fence(p, fence, terminal=True)
    require(p["active"] == job["id"] and job["managed"]["project"] == p["id"], "not the current child")
    if any(a["phase"] != "check" for a in attempts):
        job["managed"]["unknown_usage"] = True
    if job["managed"].get("fault"):
        release(tx, job, "blocked", job["managed"]["fault"])
        p.update(requires_plan=True, grant=None)
    elif not p["grant"] or (job["control"] and job["control"]["kind"] == "cancel"):
        apply_control(tx, job, {"kind": "cancel"}, observed)
    elif observed != job["expected"]:
        release(tx, job, "blocked", "workspace_changed")
        p.update(requires_plan=True, grant=None)
    else:
        release(tx, job, "paused", "recovered")
        if not waiting_gates(job):
            job["grant"] = _proposal(job, p["grant"]["runtime"])
    emit(tx, p, "recovered", {"job": job["id"], "workspace": observed, "state": job["state"]})
