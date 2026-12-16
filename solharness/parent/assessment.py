"""Separate a successful job from a parent's evidence-based project disposition."""
from ..common import array, fields, number, require, text
from ..context import retired_claims
from ..control import apply_control, summary
from ..inspect import metrics
from ..spec import is_writer
from .authority import require_child, snapshot
from .ledger import active, assert_fence, edit, emit, get


def cost(store, job_id):
    m = metrics(store, job_id)
    return {"sessions": m["sessions"], "checks": m["checks"], "unknown": m["sessions_without_usage"],
            "tokens": sum(m["reported_usage"].get(k, 0) for k in ("input_tokens", "output_tokens"))}


def add_cost(left, right):
    return {k: v + right[k] for k, v in left.items()}


def _proof(store, job, result, data, verify):
    require(result["state"] == "complete" and result["runtime_matches"] is True,
            "only a current completed job can be assessed positively")
    if verify and not result["no_machine_check"]:
        require(result["verified"], "missing current independent verification and checks")
    accepted = store.accepted(job)
    retired = retired_claims(accepted)
    reports = {a["id"] for a in accepted if a["phase"] != "check" and a["after"] == job["expected"]
               and f"A{a['id']}.summary" not in retired}
    spec = job["spec"]
    require(len(result["machine_checks"]) == len(spec["checks"]), "not all machine checks passed")
    require(isinstance(data, dict) and data.keys() == spec["requirements"].keys(),
            "assess every assigned criterion and no others")
    for key, entry in data.items():
        linked = result["acceptance"][key]
        required = ["attempt", "observation", "source"]
        if linked["checks"]:
            required += ["check", "negative", "control"]
        fields(entry, required=required)
        aid = number(entry["attempt"], 1, 2**63-1, "attempt")
        require(aid in (linked["verification"] if verify else reports), "wrong or stale evidence reference")
        text(entry["observation"], 2048)
        text(entry["source"], 1024)
        if linked["checks"]:
            check = number(entry["check"], 1, 2**63-1, "check")
            require(check in linked["checks"], "wrong or stale check reference")
            require(text(entry["negative"], 2048).strip() != text(entry["control"], 2048).strip(),
                    "contrast a counterexample and a passing control")


def _accept(store, p, job, data, runtime):
    observed, identity = snapshot(store, p, runtime)
    require_child(p, job, identity)
    require(observed == job["expected"], "stale workspace")
    doc = p["plan"]
    step = job["managed"]["step"]
    final = step == doc["final"]
    writing = any(map(is_writer, job["spec"]["stages"]))
    verify = writing or (final and doc["kind"] == "change") or any(
        s["phase"] == "verification" for s in job["spec"]["stages"])
    require(not final or all(k in p["done"] for k, s in doc["steps"].items()
                             if not s["optional"] and k != step), "mandatory milestone missing")
    required = ["verdict", "reason", "criteria", "intent", "constraints", "risks"]
    if verify:
        required.extend(("regression", "test_quality"))
    if final:
        required.append("ready_to_release")
    fields(data, required=required)
    for k in ("intent", "constraints", "regression", "test_quality"):
        if k in data:
            text(data[k], 2048)
    for risk in array(data["risks"], 32):
        text(risk, 1024)
    findings = job["managed"]["review_findings"]
    require(not findings or data["risks"], "record remaining review findings in the report")
    if final:
        require(type(data["ready_to_release"]) is bool, "state release readiness separately")
        if doc["kind"] == "change":
            require(observed != p["grant"]["base"], "no observed implementation change; inspect the request")
        else:
            require(not data["ready_to_release"], "report delivery is not a release assessment")
    result = summary(store, job["id"], runtime_id=identity)
    _proof(store, job, result, data["criteria"], verify)
    baseline = {}
    for probe in doc["steps"][step]["baseline"]:
        aid = job["done"].get(probe["id"])
        require(aid, "missing baseline check")
        before = store.attempt(job["id"], aid)
        process = before["result"]["process"]
        require(before["before"] == before["after"] == job["managed"]["base"]
                and before["result"].get("baseline_for") == probe["check"]
                and process["exit"] == probe["exit"] and process["matched"], "incorrect baseline evidence")
        baseline[probe["check"]] = aid
    return {"kind": doc["kind"] if final else "milestone",
            "workspace": observed, "runtime": identity, "verified": result["verified"],
            "job": job["id"], "step": step, "event": p["seq"]+1, "checks": result["machine_checks"],
            "review_findings": findings,
            "acceptance": result["acceptance"], "artifacts": result["artifact_count"], "baseline": baseline,
            "ready_to_release": data.get("ready_to_release", False), "release_authorized": False}


def assess(store, fence, data, runtime):
    require(isinstance(data, dict) and data.get("verdict") in ("accept", "reject", "replan", "abandon"),
            "unknown assessment")
    verdict = data["verdict"]
    text(data.get("reason"), 2048)
    p = get(store, fence.project)
    assert_fence(p, fence, terminal=verdict == "abandon")
    require(p["active"], "no active delegation")
    job = store.get(p["active"])
    require(not job["owner"], "wait for the runner or recover it first")
    step = job["managed"]["step"]
    unsafe_exit = job["managed"].get("fault")
    proof = None
    if verdict == "accept":
        proof = _accept(store, p, job, data, runtime)
    else:
        fields(data, required=("verdict", "reason"))
    spent = cost(store, job["id"])
    with edit(store, fence, terminal=verdict == "abandon") as (tx, current):
        require(job == active(tx.conn, current), "delegation changed during assessment")
        if job["state"] not in ("complete", "cancelled"):
            apply_control(tx, job, {"kind": "cancel"}, job["expected"])
            tx.save(job)
        current["spent"] = add_cost(current["spent"], spent)
        current.update(active=None, expected=job["expected"])
        if proof:
            current["done"][step] = proof
            if step == current["plan"]["final"]:
                current["closure"] = proof
        elif verdict == "replan" or unsafe_exit:
            current.update(grant=None, requires_plan=True)
        return emit(tx, current, "assessed", {"job": job["id"], "step": step, "cost": spent, "fault": unsafe_exit,
                                              "assessment": data, "proof": proof})
