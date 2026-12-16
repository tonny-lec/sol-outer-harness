"""Short-lived supervisor for one job. It never needs the delegating process."""
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
import tempfile
from threading import Event
import time

from .common import Problem, now, require
from .context import assemble
from .control import apply_control, batch, claim, disqualify, owned, release
from .process import group_alive
from .runner import UnexpectedAgent
from .scheduler import accept, transition
from .spec import is_writer, itinerary
from .workspace import delta, observe, prepare_images


def context_for(store, job, stage, folder):
    return assemble(itinerary(job), stage, job["revision"], job["expected"], store.accepted(job),
                    folder, paths=job["paths"], feedback=job["feedback"].get(stage["id"], []),
                    handoff=job.get("managed", {}).get("handoff", []),
                    origins=job.get("managed", {}).get("origins"))


def _prepare(store, job, root, before):
    plans = []
    for stage in batch(job):
        folder = root / stage["id"]
        folder.mkdir(mode=0o700)
        bundle = None
        if stage["phase"] != "check":
            bundle = context_for(store, job, stage, folder)
            bundle.manifest["images"] = prepare_images(job["repo"], stage["images"], folder, before)
            if bundle.records:
                (folder / "records.jsonl").write_text(bundle.records, encoding="utf-8")
        plans.append((stage, folder, bundle))
    return plans


def _start(store, job_id, token, plans, before, runtime_id):
    with store.edit(job_id) as (tx, job):
        owned(job, token)
        if job["control"]:
            # Recheck any revised protected paths outside this transaction.
            return []
        if job["expected"] != before.id or job["grant"]["runtime"] != runtime_id:
            job["grant"] = None
            release(tx, job, "blocked", "workspace_changed" if job["expected"] != before.id else "runtime_changed")
            return []
        transition(tx, job)
        if not job["owner"]:
            return []
        launches = []
        job["last"] = []
        for stage, folder, bundle in plans:
            meta = bundle.manifest if bundle else {"phase": "check"}
            aid = tx.start(job, stage["id"], meta["phase"], meta)
            job["last"].append(aid)
            if bundle:
                job["calls"] += 1
            elif job.get("managed"):
                job["managed"]["check_runs"] += 1
            launches.append((stage, aid, folder, bundle))
        return launches


def _invoke(store, runtime, job, token, stop, stage, aid, folder, bundle):
    def register(pid):
        with store.edit(job["id"]) as (tx, current):
            owned(current, token)
            require(not current["control"] and not stop.is_set(), "interrupted before launch")
            tx.register(current, aid, pid)

    last = 0
    seen_thread = None

    def progress(stats):
        nonlocal last, seen_thread
        thread = stats.get("thread_hash")
        if thread != seen_thread or time.monotonic() - last >= 1:
            with store.edit(job["id"]) as (tx, current):
                owned(current, token)
                if thread and thread != seen_thread and tx.used_thread(current, aid, thread):
                    raise UnexpectedAgent("Codex thread reused across attempts")
                tx.progress(current, aid, stats)
            seen_thread = thread
            last = time.monotonic()

    repo = Path(job["repo"])
    try:
        if bundle:
            return runtime.session(repo, stage, job["spec"], folder, bundle.prompt,
                                   register, stop.is_set, progress)
        checked = runtime.check(repo, stage, register, stop.is_set)
        if probe := stage.get("baseline"):
            process = checked.get("process", {})
            reproduced = (checked["outcome"] == "changes_requested" and not process.get("reason")
                          and process.get("exit") == probe["exit"] and process.get("matched"))
            return {"outcome": "done" if reproduced else "baseline_mismatch",
                    "process": process, "baseline_for": probe["check"], "covers": []}
        return checked
    except UnexpectedAgent as exc:
        stop.set()
        return {"outcome": "unexpected_agent", "reason": str(exc)}
    except Problem as exc:
        return {"outcome": "failed", "reason": str(exc)}


def _dispatch(store, job, token, runtime, launches, interrupt):
    stop = Event()
    with ThreadPoolExecutor(max_workers=len(launches)) as pool:
        tasks = [pool.submit(_invoke, store, runtime, job, token, stop, *launch) for launch in launches]
        last = time.monotonic()
        try:
            while wait(tasks, timeout=0.15).not_done:
                current = store.get(job["id"])
                owned(current, token)
                if current["control"] or interrupt():
                    stop.set()
                if time.monotonic() - last >= 2:
                    with store.edit(job["id"]) as (_, current):
                        owned(current, token)
                        current["owner"]["heartbeat"] = now()
                    last = time.monotonic()
            return [(launch[0], launch[1], task.result()) for launch, task in zip(launches, tasks)]
        finally:
            stop.set()


def _artifacts(result, after):
    output = {}
    for path in result.get("report", {}).get("artifacts", []):
        entry = after.files.get(path)
        if not entry or type(entry[0]) is not int:
            result.update(outcome="failed", reason="artifact_unavailable")
            return
        output[path] = entry
    if output:
        result["artifacts"] = output


def _publish(store, job_id, token, outcomes, before, after, *, once, interrupted, runtime_id):
    original = store.get(job_id)
    protected = original["spec"]["protected"]
    changes = delta(before, after, protected=protected, writes=outcomes[0][0].get("writes", []))
    modified = before.id != after.id
    authorized_writer = len(outcomes) == 1 and is_writer(outcomes[0][0])
    invalid = (changes["git_changed"] or changes["guidance_changed"] or changes["outside_scope"]
               or (modified and not authorized_writer))
    invalid_reason = "scope_changed" if changes["outside_scope"] else "workspace_changed"
    if original["runtime"] != runtime_id:
        invalid, invalid_reason = True, "runtime_changed"
    with store.edit(job_id) as (tx, job):
        owned(job, token)
        control = job["control"] or ({"kind": "pause"} if interrupted else None)
        for stage, aid, result in outcomes:
            if result["outcome"] == "unexpected_agent":
                disqualify(job, "unexpected_agent")
            if (job.get("managed") and stage["phase"] != "check"
                    and not {"input_tokens", "output_tokens"} <= result.get("usage", {}).keys()):
                job["managed"]["unknown_usage"] = True
            for k, n in result.get("usage", {}).items():
                job["usage"][k] = job["usage"].get(k, 0) + n
            if control or invalid:
                result = {"outcome": "interrupted", "reason": control["kind"] if control else invalid_reason,
                          "usage": result.get("usage", {}), "process": result.get("process", {})}
            else:
                _artifacts(result, after)
            tx.finish(job, aid, after.id, result, changes)
        if invalid:
            disqualify(job, invalid_reason)
            job["grant"] = None
        else:
            job["expected"] = after.id
            job["paths"] = list(dict.fromkeys(changes["paths"] + job["paths"]))[:256]
        if control:
            # Keep the workspace owned until the new revision's inputs have
            # been inspected. This never accepts the old attempt.
            if control["kind"] != "revise":
                apply_control(tx, job, control, after.id)
        elif invalid:
            release(tx, job, "blocked", invalid_reason)
        else:
            accept(tx, job, outcomes, once=once)
    return job


def _abort(store, job_id, token, error):
    # Do not release the workspace if a group may still be editing. Explicit
    # recovery checks both the supervisor and every recorded child group.
    with store.edit(job_id) as (tx, job):
        if not job["owner"] or job["owner"]["token"] != token:
            return
        tx.event(job, "supervisor_error", reason=str(error) if isinstance(error, Problem) else "internal_error")
        disqualify(job, "supervisor_error")
        active = tx.active(job)
        if any(a["pid"] and group_alive(a["pid"]) for a in active):
            tx.event(job, "recovery_required")
            return
        for a in active:
            tx.finish(job, a["id"], None, {"outcome": "interrupted", "reason": "supervisor_error"}, {})
        job["grant"] = None
        if job["control"]:
            # The owner may have died during inspection. Preserve the last
            # confirmed fingerprint. Approval will reject any unobserved edits.
            apply_control(tx, job, job["control"], job["expected"])
        else:
            release(tx, job, "blocked", "supervisor_error")


def run(store, job_id, runtime, *, once=False, resume=False, interrupt=lambda: False,
        started=lambda: None, fence=None):
    token = claim(store, job_id, runtime, resume=resume, fence=fence)
    try:
        started()
        while True:
            job = store.get(job_id)
            owned(job, token)
            if interrupt() or job["control"]:
                requested = job["control"]
                observed = observe(job, pending=True).id
                with store.edit(job_id) as (tx, job):
                    owned(job, token)
                    if job["control"] != requested:
                        continue
                    apply_control(tx, job, job["control"] or {"kind": "pause"}, observed)
                return job
            with tempfile.TemporaryDirectory(prefix="turn-", dir=store.home) as directory:
                before = observe(job)
                plans = _prepare(store, job, Path(directory), before)
                launches = _start(store, job_id, token, plans, before, runtime.identity(Path(job["repo"])))
                if not launches:
                    current = store.get(job_id)
                    if current["owner"] and current["owner"]["token"] == token:
                        continue
                    return current
                outcomes = _dispatch(store, job, token, runtime, launches, interrupt)
                after = observe(job)
                job = _publish(store, job_id, token, outcomes, before, after,
                               once=once, interrupted=interrupt(), runtime_id=runtime.identity(Path(job["repo"])))
            if not job["owner"]:
                return job
    except BaseException as exc:
        _abort(store, job_id, token, exc)
        raise
