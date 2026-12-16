"""Human/parent operations. Authority is supplied by the trusted local operator."""
import os
from pathlib import Path
import uuid

from .common import digest, now, require, text
from .context import active_artifacts, preflight, retired_claims
from .process import alive, group_alive
from .spec import EFFORT, MODEL, is_writer, itinerary, normalize, ready_batch
from .store import revision as new_revision
from .workspace import capture, observe


RETRYABLE = ("attempt_failed", "blocked")
UNSAFE = frozenset({"scope_changed", "runtime_changed", "workspace_changed",
                    "unexpected_agent", "supervisor_error"})


def batch(job):
    spec, done = itinerary(job), job["done"]
    for probe in job.get("managed", {}).get("baseline", []):
        if probe["id"] not in done:
            c = next(c for c in spec["checks"] if c["id"] == probe["check"])
            return [dict(c, id=probe["id"], phase="check", expect=probe["expect"], baseline=probe)]
    keys = ready_batch(spec, done)
    if keys:
        return [s for s in spec["stages"] if s["id"] in keys]
    return [dict(c, phase="check") for c in spec["checks"] if c["id"] not in done][:1]


def waiting_gates(job):
    return [s["id"] for s in batch(job) if s.get("gate") and s["id"] not in job["gates"]]


def _current(job, snapshot):
    require(job["expected"] == snapshot.id, "workspace changed; inspect it and revise the delegation")


def _runtime(store, job, runtime):
    if any(c["sandbox"] == "workspace-write" for c in job["spec"]["checks"]):
        # The built-in :workspace profile also allows system temporary directories.
        locations = [store.home, Path(__file__).resolve().parents[1],
                     Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve()]
        if hasattr(runtime, "binary"):
            locations.append(Path(runtime.binary).resolve())
        for root in ("/tmp", os.environ.get("TMPDIR")):
            if root:
                require(not any(path.is_relative_to(Path(root).resolve()) for path in locations),
                        "writable checks require the harness, state and Codex outside temporary directories")
    return runtime.identity(Path(job["repo"]))


def _proposal(job, runtime_id):
    require(not job["owner"] and job["state"] in ("ready", "paused", "blocked"),
            "job cannot be approved in this state")
    require(job["state"] != "blocked" or job["reason"] in RETRYABLE,
            "revise the job before requesting approval")
    spec = job["spec"]
    require(not job["done"] or job["runtime"] == runtime_id,
            "runtime changed since accepted work; revise the job to reverify")
    if job["grant"] and job["grant"]["runtime"] == runtime_id and not waiting_gates(job):
        return job["grant"]
    grant = {
        "action": "run_codex_exec_and_listed_checks",
        "destination": {"workspace": job["repo"], "provider": "openai", "model": MODEL, "effort": EFFORT},
        "revision": {"job": job["id"], "number": job["revision"], "workspace": job["expected"],
                     "runtime": runtime_id, "accepted": job["done"], "calls": job["calls"]},
        "scope": {"spec": spec, "parts": job["parts"], "approve_gates": waiting_gates(job)},
        "side_effects": {
            "model_usage": "billable or metered; project content may be sent to the provider",
            "write_stages": [s["id"] for s in spec["stages"] if is_writer(s)],
            "write_checks": [c["id"] for c in spec["checks"] if c["sandbox"] == "workspace-write"],
            "temporary_directory_writes_by_checks": any(
                c["sandbox"] == "workspace-write" for c in spec["checks"]),
            "image_inputs": {s["id"]: s["images"] for s in spec["stages"] if s["images"]},
            "search": {s["id"]: s["web_search"] for s in spec["stages"] if s["web_search"] != "disabled"},
            "native_tools": "use only a reviewed local Codex setup; hooks and integrations have separate permissions",
            "external_writes": False,
        },
    }
    if job.get("managed"):
        grant["scope"]["baseline"] = job["managed"]["baseline"]
        grant["scope"]["max_check_runs"] = job["managed"]["max_check_runs"]
        grant["revision"]["check_runs"] = job["managed"]["check_runs"]
    return {"digest": digest(grant), "grant": grant, "runtime": runtime_id}


def proposal(store, job_id, runtime):
    job = store.get(job_id)
    _current(job, observe(job))
    return _proposal(job, _runtime(store, job, runtime))


def approve(store, job_id, runtime, expected):
    original = store.get(job_id)
    require(not original.get("managed"), "managed delegation; use the human interface")
    snap = observe(original)
    identity = _runtime(store, original, runtime)
    with store.edit(job_id) as (tx, job):
        _current(job, snap)
        plan = _proposal(job, identity)
        require(plan["digest"] == expected, "approval digest does not match the current scope")
        if not job["grant"] or job["grant"]["digest"] != expected:
            gates = waiting_gates(job)
            job["gates"].extend(gates)
            job["grant"] = plan
            if job["state"] == "ready":
                job["reason"] = "approved"
            tx.event(job, "approved", digest=expected, runtime=identity, workspace=snap.id,
                     gates=gates, accepted=job["done"], calls=job["calls"])
    return job


def claim(store, job_id, runtime, *, resume=False, fence=None):
    original = store.get(job_id)
    require(bool(original.get("managed")) == (fence is not None), "wrong execution interface for this job")
    snap = observe(original)
    identity = _runtime(store, original, runtime)
    with store.edit(job_id) as (tx, job):
        require(not job["owner"], "job already running")
        if resume:
            require(job["state"] in ("paused", "blocked"), "job is not paused or blocked")
            if job["state"] == "blocked":
                require(job["reason"] in RETRYABLE, "revise the job before resuming")
        else:
            require(job["state"] == "ready", "job is not ready")
        _current(job, snap)
        require(job["grant"] and not waiting_gates(job), "explicit model approval required")
        require(identity == job["grant"]["runtime"], "runtime changed; inspect a new proposal")
        if fence is not None:
            from .parent.execution import admit
            admit(tx, job, fence, identity)
        token = uuid.uuid4().hex
        job.update(owner={"pid": os.getpid(), "token": token, "heartbeat": now()}, state="running", runtime=identity,
                   reason="running", control=None)
        tx.event(job, "started", resumed=resume, digest=job["grant"]["digest"])
    return token


def owned(job, token):
    require(job["owner"] and job["owner"]["token"] == token, "runner no longer owns this job")


def disqualify(job, reason):
    """A later pause or cancellation must not erase the reason for invalidation."""
    if job.get("managed"):
        job["managed"].setdefault("fault", reason)
        job["grant"] = None


def release(tx, job, state, reason):
    if reason in UNSAFE:
        disqualify(job, reason)
    job.update(owner=None, control=None, state=state, reason=reason)
    tx.event(job, state, reason=reason)


def apply_control(tx, job, control, observed):
    kind = control["kind"]
    if kind == "revise":
        replacement = new_revision(job["id"], job["repo"], job["revision"] + 1, control["spec"], observed)
        job.clear()
        job.update(replacement)
        tx.version(job, control["reason"])
    elif kind == "pause":
        release(tx, job, "paused", "paused")
    else:
        job["grant"] = None
        release(tx, job, "cancelled", "cancelled")


def request(store, job_id, kind, *, spec=None, reason=None, revision=None):
    require(kind in ("pause", "cancel", "revise"), "invalid control request")
    control = {"kind": kind}
    original = store.get(job_id)
    require(not original.get("managed"), "managed delegation; use the parent interface")
    if kind == "revise":
        require(type(revision) is int, "revision required")
        control.update(reason=text(reason), spec=normalize(spec))
        preflight(control["spec"], revision + 1)
    # A running writer may be changing files. Its owner takes the snapshot after stopping.
    snap = None
    if not original["owner"] and kind == "revise":
        snap = capture(original["repo"], protected=control["spec"]["protected"])
    with store.edit(job_id) as (tx, job):
        require(revision is None or revision == job["revision"], "request refers to an older revision")
        require(job["state"] != "cancelled", "job is cancelled")
        require(job["state"] != "complete" or kind == "revise", "job already complete")
        require(not job["control"] or kind == "cancel", "another intervention is pending")
        if job["owner"]:
            job["control"] = control
            tx.event(job, "intervention", action=kind)
        else:
            if kind == "revise":
                require(snap, "runner ended during request; recheck status")
            if kind == "pause":
                require(job["state"] in ("ready", "paused"), "only an active or ready job can pause")
            apply_control(tx, job, control, snap.id if snap else job["expected"])
    return job


def recover(store, job_id, observed, *, fence=None):
    original = store.get(job_id)
    require(bool(original.get("managed")) == (fence is not None), "wrong recovery interface for this job")
    snap = observe(original)
    require(observed == snap.id, "inspect the current workspace before recovery")
    next_id = observe(original, pending=True).id if original["control"] else snap.id
    with store.edit(job_id) as (tx, job):
        owner = job["owner"]
        require(owner and owner == original["owner"], "runner changed or already released")
        require(original["control"] == job["control"], "intervention changed during recovery; retry")
        require(not alive(owner["pid"]), "runner is alive")
        active = tx.active(job)
        require(not any(a["pid"] and group_alive(a["pid"]) for a in active), "a child group is alive")
        for a in active:
            tx.finish(job, a["id"], snap.id, {"outcome": "interrupted", "reason": "owner_lost"}, {})
        tx.event(job, "recovered", workspace=snap.id)
        job["grant"] = None
        if fence is not None:
            from .parent.execution import reconcile
            reconcile(tx, job, fence, snap.id, active)
        elif job["control"] and job["control"]["kind"] != "pause":
            apply_control(tx, job, job["control"], next_id)
        elif snap.id != job["expected"]:
            apply_control(tx, job, {"kind": "revise", "spec": job["spec"],
                                    "reason": "recovered with unconfirmed workspace changes"}, snap.id)
            release(tx, job, "paused", "recovered")
        else:
            release(tx, job, "paused", "recovered")
    return job


def status(store, job_id, *, inspect=True, runtime_id=None):
    job = store.get(job_id)
    observed = observe(job).id if inspect else None
    return _view(store, job, observed, runtime_id)


def _view(store, job, observed, runtime_id):
    owner = job["owner"]
    job_id = job["id"]
    spec = itinerary(job)
    plan = {"sessions": len(spec["stages"]), "checks": len(spec["checks"]),
            "remaining_sessions": sum(s["id"] not in job["done"] for s in spec["stages"]),
            "remaining_checks": sum(c["id"] not in job["done"] for c in spec["checks"])}
    drift = observed != job["expected"] if observed else None
    expected_runtime = job["grant"]["runtime"] if job["grant"] else job["runtime"]
    matches = runtime_id == expected_runtime if runtime_id is not None and expected_runtime else None
    stale = (drift or matches is False) and job["state"] == "complete"
    state = "stale" if stale else job["state"]
    reason = "workspace_changed" if drift else "runtime_changed"
    return {"id": job_id, "repo": job["repo"], "revision": job["revision"], "state": state, "plan": plan,
            "reason": reason if stale else job["reason"], "runtime_matches": matches,
            "expected": job["expected"], "observed": observed, "drift": drift,
            "approved": bool(job["grant"]) and not drift and matches is not False,
            "gates": waiting_gates(job),
            "control": job["control"]["kind"] if job["control"] else None,
            "owner": {"pid": owner["pid"], "alive": alive(owner["pid"]),
                      "heartbeat": owner["heartbeat"]} if owner else None,
            "done": job["done"], "active": store.active(job_id),
            "last_attempts": job["last"],
            "next": [s["id"] for s in batch(job)] if state not in ("cancelled", "complete", "stale") else [],
            "calls": job["calls"], "repairs": job["repairs"], "usage": job["usage"]}


def summary(store, job_id, *, runtime_id=None):
    job = store.get(job_id)
    snapshot = observe(job)
    info = _view(store, job, snapshot.id, runtime_id)
    evidence = store.accepted(job)
    retired = retired_claims(evidence)
    findings = set(job.get("managed", {}).get("review_findings", []))
    current = [a for a in evidence if a["after"] == snapshot.id
               and (a["result"]["outcome"] == "done" or a["id"] in findings)
               and not info["drift"] and info["runtime_matches"] is not False]
    current_ids = {a["id"] for a in current}
    final = [a for a in current if a["phase"] == "verification"]
    checks = [a for a in current if a["phase"] == "check" and a["result"]["process"]["exit"] == 0
              and a["result"]["process"]["matched"] and not a["result"]["process"].get("reason")]
    acceptance = {}
    for key in job["spec"]["requirements"]:
        acceptance[key] = {
            "checks": [a["id"] for a in checks if key in a["result"]["covers"]],
            "verification": [a["id"] for a in final if any(
                item["requirement"] == key and f"A{a['id']}.e{i}" not in retired
                for i, item in enumerate(a["result"]["report"]["evidence"], 1))],
        }
    unchecked = [r for r, proof in acceptance.items() if not proof["checks"]]
    verified = (info["state"] == "complete" and not unchecked and not findings
                and all(p["verification"] for p in acceptance.values())
                and len(checks) == len(job["spec"]["checks"]))
    files = {}
    reports = []
    for a in evidence:
        for path, meta in active_artifacts(a, retired).items():
            if not info["drift"] and snapshot.files.get(path) == meta:
                files[path] = {"attempt": a["id"], "path": path, "sha256": meta[1]}
        report = a["result"].get("report")
        if report and f"A{a['id']}.summary" not in retired:
            reports.append({"attempt": a["id"], "stage": a["stage"], "current": a["id"] in current_ids,
                            "summary": report["summary"][:320]})
    problems = []
    for aid in job["last"]:
        attempt = store.attempt(job_id, aid)
        result = attempt["result"]
        if result and result["outcome"] != "done":
            problems.append({"attempt": aid, "stage": attempt["stage"], "outcome": result["outcome"],
                             "reason": result.get("reason"), "exit": result.get("process", {}).get("exit"),
                             "summary": result.get("report", {}).get("summary", "")[:320]})
    latest = store.get(job_id)
    require(all(job[k] == latest[k] for k in ("revision", "state", "done", "expected", "last")),
            "job advanced while reading; retry")
    return dict(info, verified=verified, independent_attempts=[a["id"] for a in final],
                machine_checks=[a["id"] for a in checks], no_machine_check=unchecked,
                acceptance=acceptance, problems=problems, reports=reports[-8:],
                artifact_count=len(files), artifacts=list(files.values())[:128])
