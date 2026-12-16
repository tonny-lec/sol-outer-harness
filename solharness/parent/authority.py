"""Build the exact human offer and bind its result to a workspace and runtime."""
from ..common import digest, require
from ..control import _proposal, _runtime, waiting_gates
from ..runner import Codex
from ..spec import EFFORT, MODEL, is_writer
from ..workspace import capture
from .contract import allocation, material_changes
from .ledger import Fence, active, assert_fence, detail, edit, emit, get, receipt
from .projects import blocked, intervene, resolve


def snapshot(store, p, runtime):
    plan = p["plan"]
    tree = capture(p["repo"], protected=plan["protected"])
    identity = _runtime(store, {"repo": p["repo"], "spec": plan}, runtime if runtime is not None else Codex())
    return tree.id, identity


def envelope(p, base, runtime_id, spent):
    doc = p["plan"]
    searches, images, paths, gates = {}, {}, {}, {}
    for key, step in doc["steps"].items():
        for stage in step["spec"]["stages"]:
            if is_writer(stage):
                paths.setdefault(key, {})[stage["id"]] = stage["writes"]
            if stage["web_search"] != "disabled":
                searches.setdefault(key, {})[stage["id"]] = stage["web_search"]
            if stage["images"]:
                images.setdefault(key, {})[stage["id"]] = stage["images"]
            if stage["gate"]:
                gates.setdefault(key, []).append(stage["id"])
    return {
        "action": "delegate_listed_milestones_with_codex_exec_and_checks",
        "destination": {"workspace": p["repo"], "provider": "openai", "model": MODEL, "effort": EFFORT},
        "scope": {"request": p["request"], "plan": doc},
        "revision": {"project": p["id"], "number": p["revision"], "base": base,
                     "runtime": runtime_id, "spent_at_grant": spent},
        "side_effects": {"metered_model_use": True, "provider_receives_project_context": True,
                         "write_paths": paths, "check_commands": doc["checks"], "image_inputs": images,
                         "search": searches, "additional_gates": gates, "external_writes": False,
                         "parent_can_supply_scoped_notes": True, "trusted_local_integrations": True},
    }


def require_grant(p, runtime_id):
    require(not p["hold"], "project on hold")
    grant = p["grant"]
    require(grant and not p["requires_plan"] and not p["withdrawn"] and not p["closure"],
            "no current execution grant")
    require(grant["runtime"] == runtime_id, "runtime changed; replan")
    expected = envelope(p, grant["base"], runtime_id, grant["spent"])
    require(grant["digest"] == digest(expected), "project scope changed")


def require_child(p, job, runtime_id):
    require_grant(p, runtime_id)
    binding = job.get("managed", {})
    require(not binding.get("fault"), "unsafe execution; retire and replan")
    require(job["id"] == p["active"] and job["repo"] == p["repo"] and p["id"] == binding.get("project")
            and p["grant"]["digest"] == binding.get("grant")
            and binding["revision"] == p["revision"] and digest(job["spec"]) == binding["spec_digest"],
            "unrelated delegation or superseded grant")
    key = binding["step"]
    step = p["plan"]["steps"].get(key)
    require(step and key not in p["done"] and set(step["needs"]) <= p["done"].keys()
            and binding["kind"] == p["plan"]["kind"]
            and binding["base"] == p["expected"] and job["revision"] == 1
            and binding["baseline"] == step["baseline"] and binding["origins"] == step["origins"]
            and binding["max_check_runs"] == step["max_check_runs"]
            and job["spec"] == allocation(p, step), "delegation differs from approved milestone")
    require(not blocked(p, key), "resolve the blocking human decision first")


def offer(store, p, runtime):
    require(not p["hold"], "project on hold")
    require(p["plan"] and not p["requires_plan"] and not p["withdrawn"] and not p["closure"],
            "a current plan is required")
    observed, identity = snapshot(store, p, runtime)
    if p["active"]:
        job = store.get(p["active"])
        require_child(p, job, identity)
        require(not job["owner"] and job["expected"] == observed, "runner active or workspace changed")
        if not waiting_gates(job):
            require(job["grant"], "inspect the active job; no gate to approve")
            return {"kind": "already_granted", "digest": job["grant"]["digest"]}
        gate = _proposal(job, identity)
        return {"kind": "gate", "project": p["id"], "seq": p["seq"], "step": job["managed"]["step"],
                "original": p["original"], "request": p["request"], **gate}
    if p["grant"]:
        require_grant(p, identity)
        require(observed == p["expected"], "workspace changed; replan")
        return {"kind": "already_granted", "digest": p["grant"]["digest"]}
    grant = envelope(p, observed, identity, p["spent"])
    prior = detail(store, p["id"], p["approved_plan"])["data"] if p["approved_plan"] else None
    current = detail(store, p["id"], p["plan_event"])["data"]
    changes = material_changes(prior["plan"], p["plan"]) if prior else []
    if prior and prior["request"] != p["request"]:
        changes.append("request")
    return {"kind": "contract", "project": p["id"], "seq": p["seq"], "original": p["original"],
            "runtime": identity, "digest": digest(grant), "grant": grant, "changes": changes,
            "previous": prior, "reason": current["reason"]}


def authorize(store, key, at, runtime, dialog):
    """Only the local operator adapter supplies the decision, never the parent command parser."""
    p = get(store, key)
    fence = Fence(key, p["owner"], at)
    assert_fence(p, fence)
    offered = offer(store, p, runtime)
    if offered["kind"] == "already_granted":
        return dict(receipt(p), unchanged=True, digest=offered["digest"])
    decision = dialog(offered)
    require(decision in ("grant", "decline", "later"), "invalid operator response")
    if decision != "grant":
        with edit(store, fence) as (tx, current):
            current["deferred"] = offered["digest"]
            return emit(tx, current, decision, {"digest": offered["digest"]}, channel="operator")
    # The UI may stay open for hours. Re-read both physical inputs, the exact
    # milestone (including gate state) and the parent fence before committing.
    checked = offer(store, get(store, key), runtime)
    require(checked["kind"] == offered["kind"] and checked["digest"] == offered["digest"],
            "offer changed while operator was reviewing it")
    with edit(store, fence) as (tx, current):
        current.pop("deferred", None)
        if offered["kind"] == "contract":
            require(not current["active"] and not current["grant"], "project already authorized")
            base = checked["grant"]["revision"]["base"]
            current["grant"] = {"digest": checked["digest"], "base": base, "runtime": checked["runtime"],
                                "spent": current["spent"].copy(), "event": current["seq"] + 1}
            current.update(expected=base, approved_plan=current["plan_event"])
            return emit(tx, current, "authorized", {"plan_event": current["plan_event"],
                        "grant": current["grant"], "reviewed": checked["grant"]}, channel="operator")
        job = active(tx.conn, current)
        require_child(current, job, checked["runtime"])
        proposal = _proposal(job, checked["runtime"])
        gates = waiting_gates(job)
        require(gates and proposal["digest"] == checked["digest"], "gate changed")
        job["gates"].extend(gates)
        job.update(grant=proposal, reason="approved")
        tx.event(job, "approved", digest=proposal["digest"], gates=gates, project=current["id"])
        tx.save(job)
        return emit(tx, current, "gate", {"job": job["id"], "gates": gates,
                                         "digest": checked["digest"], "reviewed": checked["grant"]},
                    channel="operator")


def operator_decision(store, key, at, question_id, dialog):
    p = get(store, key)
    fence = Fence(key, p["owner"], at)
    assert_fence(p, fence)
    q = p["questions"].get(question_id)
    require(q and not q.get("resolution"), "question missing or resolved")
    decision = dialog({"kind": "choice", "project": key, "request": p["request"], "question": q})
    if decision == "later":
        return dict(receipt(p), unchanged=True)
    if decision == "delegate":
        return resolve(store, fence, "delegate", {"id": question_id})
    return resolve(store, fence, "select", {"id": question_id, "index": decision})


def operator_stop(store, key, at, dialog):
    p = get(store, key)
    fence = Fence(key, p["owner"], at)
    assert_fence(p, fence)
    result = dialog({"kind": "stop", "project": key, "request": p["request"], "active": p["active"],
                     "hold": p["hold"]})
    if result == "later":
        return dict(receipt(p), unchanged=True)
    require(result in ("hold", "proceed", "withdraw"), "invalid operator intervention")
    return intervene(store, fence, result, {"reason": "local operator intervention"}, channel="operator")
