"""A bounded working set for a replacement parent. Fetch details by reference."""
from contextlib import closing
import re
import time
from threading import Event

from ..common import Problem, as_bytes, number, require
from ..control import RETRYABLE, waiting_gates
from ..process import alive
from .assessment import add_cost, cost
from .authority import snapshot
from .contract import available
from .execution import candidates, stalled
from .ledger import cursor, detail, get, load, receipt
from .projects import blocked

BRIEF_BYTES = 12288


def _next(p, job, freshness, ready, pending):
    if job and job["owner"]:
        if not alive(job["owner"]["pid"]):
            return "inspect_and_recover"
        return "stopping" if job["control"] else "monitor"
    if p["withdrawn"]:
        return "withdrawn"
    if p["hold"]:
        return "await_operator_resume" if p["hold"]["channel"] == "operator" else "on_hold"
    if job:
        if p["requires_plan"] or freshness is not True or job["managed"].get("fault"):
            return "abandon_and_replan"
        if blocked(p, job["managed"]["step"]):
            return "resolve_decision"
        if job["state"] == "complete":
            return "inspect_and_assess"
        if (job["state"] == "cancelled" or stalled(p, job)
                or (job["managed"]["unknown_usage"] and job["spec"]["limits"]["max_tokens"])):
            return "inspect_and_retire"
        if job["state"] == "blocked":
            return "inspect_before_retry" if job["reason"] in RETRYABLE else "inspect_and_retire"
        if waiting_gates(job):
            return "await_operator" if p.get("deferred") else "operator_gate"
        if not job["grant"]:
            return "inspect_and_retire"
        return "resume" if job["state"] == "paused" else "run"
    if p["requires_plan"]:
        return "plan"
    if not p["grant"]:
        if pending and not any(not s["needs"] and not blocked(p, k) and available(p, s) >= s["sessions"]
                               for k, s in p["plan"]["steps"].items()):
            return "resolve_decision"
        return "await_operator" if p.get("deferred") else "review_proposal"
    if freshness is not True:
        return "inspect_and_replan"
    if p["closure"]:
        return "report"
    if ready:
        return "dispatch"
    return "resolve_decision" if pending else "replan_or_stop"


def _authorization(p, job, fresh):
    if p["withdrawn"]:
        return "withdrawn"
    if p["hold"]:
        return "held"
    if p["requires_plan"] or (job and job["managed"].get("fault")):
        return "needs_plan"
    if not p["grant"]:
        return "unapproved"
    if job and job["owner"]:
        return "stopping" if job["control"] else "running"
    if fresh is not True:
        return "stale"
    if p["closure"]:
        return "closed"
    if job and waiting_gates(job):
        return "gate"
    return "scoped"


def _child(store, job):
    if not job:
        return None
    meta = job["managed"]
    last = []
    for row in store.active(job["id"]):
        last.append({"attempt": row["id"], "stage": row["stage"], "started": row["started"],
                     "events": (row["progress"] or {}).get("counts", {}).get("events")})
    owner = job["owner"]
    return {"id": job["id"], "step": meta["step"], "state": job["state"], "reason": job["reason"],
            "check_runs": meta["check_runs"], "max_check_runs": meta["max_check_runs"],
            "review_findings": len(meta["review_findings"]),
            "done": len(job["done"]), "calls": job["calls"], "repairs": job["repairs"],
            "heartbeat": owner["heartbeat"] if owner else None, "running": last, "last": job["last"],
            "expected": job["expected"], "fault": meta.get("fault"),
            "control": job["control"]["kind"] if job["control"] else None,
            "gates": waiting_gates(job)[:8]}


def _snapshot(store, p, job, runtime):
    if not p["grant"] or (job and job["owner"]):
        return None, None, None
    try:
        observed, current = snapshot(store, p, runtime)
    except (Problem, OSError):
        return False, None, "inputs_unavailable"
    if current != p["grant"]["runtime"]:
        return False, observed, "runtime_changed"
    if observed != (job or p)["expected"]:
        return False, observed, "workspace_changed"
    return True, observed, None


def _build(store, p, job, runtime, marker):
    fresh, observed, reason = _snapshot(store, p, job, runtime)
    ready = candidates(p) if fresh else []
    spent = add_cost(p["spent"], cost(store, job["id"])) if job else p["spent"]
    unanswered = [q for q in p["questions"].values() if not q.get("resolution")]
    memory = {k: v for k, v in p["memory"].items() if int(k) >= p["intent_event"]}
    risks = [(int(k), v) for k, v in memory.items()
             if v["kind"] in ("risk", "unknown", "assumption", "counterexample")]
    doc, grant = p["plan"], p["grant"]
    complete = bool(p["closure"] and fresh and p["closure"]["workspace"] == observed)
    result = dict(receipt(p), repo=p["repo"], cursor=marker, observed=observed, fresh=fresh, stale_reason=reason,
                  next=_next(p, job, fresh, ready, unanswered), child=_child(store, job), spent=spent,
                  limits=doc["limits"] if doc else None, approval_event=grant["event"] if grant else None,
                  authorization=_authorization(p, job, fresh),
                  plan_event=p["plan_event"], ready=ready, done=len(p["done"]),
                  milestones=len(doc["steps"]) if doc else 0, requirements=len(doc["requirements"]) if doc else 0,
                  open_questions=len(unanswered), risks=len(risks), active_notes=len(memory),
                  review_findings=sum(len(item["review_findings"]) for item in p["done"].values()),
                  intent_event=p["intent_event"],
                  disposition=p["closure"]["kind"] if complete else None, completed=complete,
                  assessment_event=p["closure"]["event"] if p["closure"] else None,
                  ready_to_release=bool(complete and p["closure"]["ready_to_release"]),
                  release_authorized=False, withdrawn=p["withdrawn"], hold=p["hold"], requires_plan=p["requires_plan"])
    # Size by serialized UTF-8 bytes. Long paths are exceptional but do not elide
    # the safety-critical fields or silently mark a clipped list as exhaustive.
    preview = {"request": p["request"][:500], "objective": doc["objective"][:280] if doc else None,
               "questions": [{"id": q["card"]["id"], "subject": q["card"]["subject"][:120],
                              "delegated": "delegated" in q} for q in unanswered[:4]],
               "risk_notes": [{"event": k, "kind": v["kind"], "text": v["text"][:100]}
                              for k, v in sorted(risks, reverse=True)[:4]],
               "recent": [{"event": i, "kind": p["memory"][str(i)]["kind"],
                           "text": p["memory"][str(i)]["text"][:100]}
                          for i in sorted(map(int, memory), reverse=True)[:3]]}
    result["preview"] = {}
    if len(as_bytes(result)) > BRIEF_BYTES:
        result.pop("repo")
        result["ready"] = ready[:4]
        result["clipped"] = True
    for key, value in preview.items():
        result["preview"][key] = value
        if len(as_bytes(result)) > BRIEF_BYTES:
            del result["preview"][key]
    require(len(as_bytes(result)) <= BRIEF_BYTES, "working set exceeds brief limit")
    return result


def brief(store, key, runtime):
    for _ in range(3):
        marker = cursor(store, key)
        p = get(store, key)
        job = store.get(p["active"]) if p["active"] else None
        result = _build(store, p, job, runtime, marker)
        if cursor(store, key) == marker:
            return result
    raise Problem("project advanced during inspection; retry")


def watch(store, key, marker, timeout, runtime):
    require(isinstance(marker, str) and re.fullmatch(r"[0-9]{1,19}\.[0-9]{1,19}", marker), "invalid cursor")
    deadline = time.monotonic() + number(timeout, 0, 300, "watch timeout")
    signal = Event()
    while cursor(store, key) == marker:
        left = deadline - time.monotonic()
        if left <= 0:
            return {"id": key, "cursor": marker, "changed": False}
        signal.wait(min(0.5, left))
    return dict(brief(store, key, runtime), changed=True)


def show(store, key, section, after=0, limit=8):
    p = get(store, key)
    number(after, 0, 2**63-1, "cursor")
    number(limit, 1, 32, "limit")
    if section == "intent":
        return {k: p[k] for k in ("id", "repo", "original", "request", "revision", "withdrawn")}
    if section == "draft":
        require(p["plan_event"], "no proposal recorded")
        return detail(store, key, p["plan_event"])["data"]["draft"]
    if section in ("memory", "questions"):
        if section == "memory":
            values = [dict(p["memory"][str(k)], event=k) for k in sorted(map(int, p["memory"])) if k > after]
            next_after = values[min(limit, len(values))-1]["event"] if values else after
        else:
            values = sorted(p["questions"].values(), key=lambda q: (q["opened"], q["card"]["id"]))[after:]
            next_after = after + min(limit, len(values))
        return {section: values[:limit], "next": next_after, "more": len(values) > limit, "seq": p["seq"]}
    if section == "milestones":
        require(p["plan"], "no plan")
        return {"final": p["plan"]["final"], "steps": {
            k: {"strategy": s["strategy"], "needs": s["needs"], "optional": s["optional"],
                "attempts": p["attempts"].get(k, 0), "allowed": s["attempts"], "sessions": s["sessions"],
                "blocked_by": blocked(p, k), "assessment_event": p["done"].get(k, {}).get("event")}
            for k, s in p["plan"]["steps"].items()}}
    require(section in ("plan", "grant", "done"), "unknown project section")
    return {"seq": p["seq"], "historical": True, section: p[section]}


def trace(store, key, criterion, runtime):
    """Trace one requirement without replaying all prompts or disclosing other criteria."""
    p = get(store, key)
    doc = p["plan"]
    require(doc and criterion in doc["requirements"], "unknown requirement")
    status = brief(store, key, runtime)
    require(status["seq"] == p["seq"], "project advanced; reread trace")
    result = {"id": key, "revision": p["revision"], "seq": p["seq"], "requirement": criterion,
              "definition": doc["requirements"][criterion], "plan_event": p["plan_event"],
              "intent_event": p["intent_event"], "approval_event": status["approval_event"],
              "project_completed": status["completed"], "steps": {}}
    for name, step in doc["steps"].items():
        if criterion not in step["spec"]["requirements"]:
            continue
        checks = [c["id"] for c in step["spec"]["checks"] if criterion in c["covers"]]
        row = {"checks": checks, "optional": step["optional"], "state": "pending"}
        if status["child"] and status["child"]["step"] == name:
            row.update(job=p["active"], state=status["child"]["state"])
        if proof := p["done"].get(name):
            evidence = detail(store, key, proof["event"])
            assessment = evidence["data"]["assessment"]["criteria"][criterion]
            current = status["fresh"] and proof["workspace"] == status["observed"]
            row.update(job=proof["job"], event=proof["event"], assessed_by=evidence["actor"],
                       state="current" if current else "historical", evidence=assessment,
                       baseline={k: n for k, n in proof["baseline"].items() if k in checks})
        result["steps"][name] = row
    return result


def measures(store, key):
    """Operational counters. Semantic success and parent token use require independent labels."""
    with closing(store._connect()) as conn:
        conn.execute("BEGIN")
        p = load(conn, key)
        counts = {r[0]: r[1] for r in conn.execute(
            "SELECT kind,count(*) FROM parent_events WHERE project=? GROUP BY kind", (key,))}
        active = p["active"]
        closed = None
        if p["closure"]:
            closed = conn.execute("SELECT at FROM parent_events WHERE project=? AND seq=?",
                                  (key, p["closure"]["event"])).fetchone()[0]
    spent = add_cost(p["spent"], cost(store, active)) if active else p["spent"]
    require(get(store, key)["seq"] == p["seq"], "project advanced; read metrics again")
    return {"id": key, "seq": p["seq"], "recorded_at_start": p["created"],
            "elapsed_to_recorded_assessment_ms": round((closed-p["created"])*1000) if closed else None,
            "counts": counts, "questions": len(p["questions"]), "spent": spent,
            "completed_independently_scored": None, "parent_context_tokens": None, "monetary_cost": None}
