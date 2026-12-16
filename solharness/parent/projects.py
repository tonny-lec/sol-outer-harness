"""Intake, decision records and interventions. No command here can grant execution."""
from ..common import array, fields, ident, number, require, text
from ..control import apply_control
from .contract import compile_plan, material_changes
from .ledger import active, assert_fence, edit, emit, get, receipt
from .policy import note, question


def blocked(p, step):
    # A decision about an earlier milestone also blocks its dependent consumers.
    required, pending = set(), [step]
    while pending:
        key = pending.pop()
        if key not in required:
            required.add(key)
            pending.extend(p["plan"]["steps"][key]["needs"])
    return [k for k, q in p["questions"].items()
            if not q.get("resolution") and required.intersection(q["card"]["blocks"])]


def _signal(tx, p, action):
    if not p["active"]:
        return
    job = active(tx.conn, p)
    if job["state"] in ("complete", "cancelled"):
        return
    control = {"kind": action}
    if job["owner"]:
        if job["control"] and job["control"]["kind"] == "cancel":
            return
        job["control"] = control
        tx.event(job, "intervention", action=action, project=p["id"])
    elif action == "cancel" or job["state"] == "ready":
        apply_control(tx, job, control, job["expected"])
    tx.save(job)


def invalidate(tx, p):
    p.update(grant=None, closure=None, requires_plan=True)
    _signal(tx, p, "cancel")


def intervene(store, fence, kind, data, *, channel="parent"):
    require(kind in ("pause", "amend", "withdraw", "stop", "hold", "proceed"), "invalid intervention")
    fields(data, required=("reason", "request") if kind == "amend" else ("reason",))
    text(data["reason"], 2048)
    with edit(store, fence) as (tx, p):
        if kind == "hold":
            require(not p["hold"] and not p["closure"], "already held or concluded")
            p["hold"] = {"channel": channel, "event": p["seq"]+1}
            _signal(tx, p, "pause")
        elif kind == "proceed":
            require(p["hold"], "project is not on hold")
            require(p["hold"]["channel"] == "parent" or channel == "operator",
                    "only the operator can release this hold")
            p["hold"] = None
        elif kind == "amend":
            p["request"] = text(data["request"], 65536)
            p["intent_event"] = p["seq"]+1
            for q in p["questions"].values():
                if not q.get("resolution"):
                    q["resolution"] = {"via": "superseded", "event": p["intent_event"]}
            invalidate(tx, p)
        elif kind == "withdraw":
            p["withdrawn"] = True
            invalidate(tx, p)
        else:
            require(p["active"], "no active delegation")
            job = active(tx.conn, p)
            require(job["state"] not in ("complete", "cancelled"), "delegation already ended")
            _signal(tx, p, "pause" if kind == "pause" else "cancel")
        return emit(tx, p, kind, dict(data, job=p["active"]), channel=channel)


def propose(store, fence, draft, *, reason=None, refresh=False, runtime=None):
    doc = compile_plan(draft)
    if refresh:
        from .authority import snapshot
        previous = get(store, fence.project)
        assert_fence(previous, fence)
        require(previous["grant"] and not previous["active"], "no idle approved plan to refresh")
        observed, identity = snapshot(store, previous, runtime)
        require(observed != previous["expected"] or identity != previous["grant"]["runtime"],
                "unchanged live authorization; no refresh required")
    with edit(store, fence) as (tx, p):
        require(not p["active"], "assess or abandon active delegation first")
        steps = doc["steps"]
        for q in p["questions"].values():
            require(q.get("resolution") or set(q["card"]["blocks"]) <= steps.keys(),
                    "cannot remove a milestone with an unresolved question")
        changes = material_changes(p["plan"], doc)
        if p["plan"] and not changes and not p["requires_plan"] and not refresh:
            return dict(receipt(p), unchanged=True)
        if p["plan"]:
            text(reason, 2048)
        elif reason is not None:
            text(reason, 2048)
        limits = doc["limits"]
        spent = p["spent"]
        require(spent["sessions"] + doc["required_sessions"] <= limits["max_sessions"],
                "cumulative session allowance too small")
        require(not limits["max_tokens"] or (not spent["unknown"] and spent["tokens"] < limits["max_tokens"]),
                "cumulative token allowance unavailable or exhausted")
        expired = {}
        for key, q in p["questions"].items():
            if not q.get("resolution") and q.get("delegated"):
                expired[key] = q.pop("delegated")
        p.update(revision=p["revision"] + 1, plan=doc, plan_event=p["seq"] + 1,
                 grant=None, expected=None, done={}, attempts={}, used_notes=[], closure=None, requires_plan=False)
        p.pop("deferred", None)
        return emit(tx, p, "proposed", {"revision": p["revision"], "plan": doc, "draft": draft,
                                        "request": p["request"], "changes": changes, "reason": reason,
                                        "expired_delegations": expired})


def record(store, fence, data):
    note(data)
    with edit(store, fence) as (tx, p):
        if old := data.get("supersedes"):
            require(str(old) in p["memory"], "only active notes can be superseded")
            del p["memory"][str(old)]
        require(len(p["memory"]) < 512, "consolidate older notes with supersedes")
        p["memory"][str(p["seq"] + 1)] = dict(data, revision=p["revision"], workspace=p["expected"])
        if data["kind"] == "counterexample" or old in p["used_notes"]:
            # Do not continue or reuse a verdict in the face of known contradictory evidence.
            invalidate(tx, p)
        return emit(tx, p, "recorded", data)


def ask(store, fence, cards):
    cards = [question(card) for card in array(cards, 8, minimum=1)]
    with edit(store, fence) as (tx, p):
        require(not p["closure"], "reopen the objective before raising another question")
        for card in cards:
            key = card["id"]
            require(key not in p["questions"], "decision ID already used")
            if p["plan"] and not p["requires_plan"]:
                require(set(card["blocks"]) <= p["plan"]["steps"].keys(), "unknown blocked milestone")
            p["questions"][key] = {"card": card, "opened": p["seq"]+1, "revision": p["revision"]}
        require(len(p["questions"]) <= 256, "too many decision cards")
        if p["active"]:
            job = active(tx.conn, p)
            if blocked(p, job["managed"]["step"]):
                _signal(tx, p, "pause")
        return emit(tx, p, "questions", {"ids": [c["id"] for c in cards], "cards": cards})


def resolve(store, fence, mode, data):
    """A preference can guide work, but never changes any executable specification."""
    require(mode in ("reply", "select", "delegate", "choose"), "invalid decision mode")
    local = mode in ("select", "delegate")
    if mode == "reply":
        fields(data, required=("id", "answer", "ref"))
        text(data["answer"], 2048)
        text(data["ref"], 1024)
    elif mode == "delegate":
        fields(data, required=("id",))
    elif mode == "select":
        fields(data, required=("id", "index"))
    else:
        fields(data, required=("id", "index", "reason"))
        text(data["reason"], 1024)
    with edit(store, fence) as (tx, p):
        key = ident(data["id"])
        q = p["questions"].get(key)
        require(q and not q.get("resolution"), "question is missing or resolved")
        decision = q["card"]["decision"]
        if mode == "reply":
            require("reserved" not in decision["impacts"] and not q.get("delegated"),
                    "record the reserved selection through the operator interface")
        if mode == "delegate":
            require(not q.get("delegated"), "already delegated")
            q["delegated"] = p["seq"]+1
        else:
            if mode in ("choose", "select"):
                require(mode == "select" or q.get("delegated"), "human has not delegated this decision")
                number(data["index"], 0, len(q["card"]["options"])-1, "choice")
            q["resolution"] = {"via": mode, "event": p["seq"]+1, **data}
            if decision["intent"] == "changes":
                invalidate(tx, p)
        return emit(tx, p, mode, dict(data, revision=p["revision"]), channel="operator" if local else "parent")
