"""Admission, feedback and publication rules. No model or shell calls here."""
from .control import batch, release, waiting_gates
from .spec import ancestors, is_writer, itinerary


def exceeds_budget(job, stages):
    count = sum(s["phase"] != "check" for s in stages)
    if meta := job.get("managed"):
        if meta["check_runs"] + len(stages) - count > meta["max_check_runs"]:
            return True
    limits = job["spec"]["limits"]
    used = sum(job["usage"].get(k, 0) for k in ("input_tokens", "output_tokens"))
    return count and (job["calls"] + count > limits["max_sessions"]
                      or (limits["max_tokens"] and (used >= limits["max_tokens"]
                                                     or job.get("managed", {}).get("unknown_usage"))))


def transition(tx, job, *, once=False):
    todo = batch(job)
    if not todo:
        job["grant"] = None
        release(tx, job, "complete", "plan_complete")
    elif exceeds_budget(job, todo):
        job["grant"] = None
        release(tx, job, "blocked", "budget")
    elif waiting_gates(job):
        job["grant"] = None
        release(tx, job, "ready", "gate")
    elif once:
        release(tx, job, "ready", "checkpoint")


def _counterexample(stage, aid, result):
    failure = {"attempt": aid, "stage": stage["id"]}
    if stage["phase"] == "check":
        failure.update(requirements=stage["covers"], exit=result["process"]["exit"],
                       matched=result["process"]["matched"])
        if stage["share"]:
            failure["expect"] = stage["expect"]
    else:
        report = result["report"]
        failure["summary"] = report["summary"]
        failure["examples"] = [r for r in report["records"] if r["kind"] == "counterexample"][:3]
    return failure


def _repair(tx, job, failures):
    spec = itinerary(job)
    if job["repairs"] >= spec["limits"]["repairs"]:
        return False
    # A product failure must not be "fixed" by sending it only to the test author.
    candidates = {s["id"] for s in spec["stages"] if is_writer(s)
                  and s["phase"] != "testing" and s["id"] in job["done"]}
    for stage, _, _ in failures:
        if is_writer(stage) and stage["phase"] != "testing":
            candidates = {stage["id"]}
        elif stage["phase"] != "check":
            candidates.intersection_update(ancestors(spec, stage["id"]))
    if not candidates:
        return False
    target = max(candidates, key=lambda k: job["done"].get(k, 0))
    affected = {s["id"] for s in spec["stages"] if target in ancestors(spec, s["id"])}
    affected.add(target)
    affected.update(c["id"] for c in spec["checks"])
    for key in affected:
        job["done"].pop(key, None)
        job["feedback"].pop(key, None)
    for stage in job["spec"]["stages"]:
        if stage.get("split_from", {}).get("stage") in affected:
            job["parts"].pop(stage["id"], None)
    job["gates"] = [k for k in job["gates"] if k not in affected]
    job["repairs"] += 1
    job["feedback"][target] = [_counterexample(*f) for f in failures]
    tx.event(job, "repair", target=target, failures=[aid for _, aid, _ in failures],
             invalidated=sorted(affected))
    return True


def _apply_plan(tx, job, planner, aid, report):
    for stage in job["spec"]["stages"]:
        split = stage.get("split_from")
        if split and split["stage"] == planner:
            items = [r["text"] for r in report["records"] if r["kind"] == "plan"]
            if 2 <= len(items) <= split["max_parts"]:
                job["parts"][stage["id"]] = {"attempt": aid, "items": items}
                tx.event(job, "split", target=stage["id"], source=aid, count=len(items))
            else:
                tx.event(job, "split_skipped", target=stage["id"], source=aid, count=len(items))


def accept(tx, job, outcomes, *, once):
    failures = []
    for stage, aid, result in outcomes:
        key = stage["id"]
        # A review-only deliverable may be a list of defects. Preserve the
        # original negative verdict. Never promote it to verification evidence.
        finding = (job.get("managed", {}).get("kind") == "report" and not job["spec"]["checks"]
                   and all(s["phase"] == "review" for s in job["spec"]["stages"])
                   and result["outcome"] == "changes_requested"
                   and result.get("report", {}).get("outcome") == "changes_requested")
        if finding:
            job["managed"]["review_findings"].append(aid)
            tx.event(job, "review_findings", attempt=aid)
        if result["outcome"] == "done" or finding:
            job["done"][key] = aid
            job["feedback"].pop(key, None)
            if stage["phase"] == "planning":
                _apply_plan(tx, job, key, aid, result["report"])
        else:
            failures.append((stage, aid, result))
    if failures:
        kinds = {result["outcome"] for _, _, result in failures}
        if "baseline_mismatch" in kinds:
            job["grant"] = None
            release(tx, job, "blocked", "baseline_mismatch")
            return
        if "unexpected_agent" in kinds:
            job["grant"] = None
            release(tx, job, "blocked", "unexpected_agent")
            return
        if kinds == {"changes_requested"} and _repair(tx, job, failures):
            transition(tx, job, once=once)
            return
        if "replan" in kinds or len(kinds) > 1:
            reason = "replan"
        elif kinds == {"changes_requested"}:
            reason = "changes_requested"
        elif kinds == {"blocked"}:
            reason = "blocked"
        else:
            reason = "attempt_failed"
        release(tx, job, "blocked", reason)
    else:
        transition(tx, job, once=once)
