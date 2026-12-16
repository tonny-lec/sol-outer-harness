"""Bounded inspection surfaces for a replacement parent or a human."""
from collections import Counter
import os
import re
import subprocess
import tempfile

from .common import decode, encode, number, require, text
from .context import active_artifacts, retired_claims
from .control import batch
from .engine import context_for
from .runner import Codex
from .spec import MODEL, EFFORT, itinerary
from .workspace import artifact, observe


def preview(store, job_id, stage_id=None):
    job = store.get(job_id)
    candidates = ([s for s in itinerary(job)["stages"] if s["id"] == stage_id]
                  if stage_id else batch(job))
    require(candidates, "no such stage or job already complete")
    stage = candidates[0]
    snap = observe(job)
    require(snap.id == job["expected"], "workspace drift; revise before previewing")
    if stage["phase"] == "check":
        return {"stage": stage["id"], "check": stage}
    bundle = context_for(store, job, stage, store.home / "turn-preview0" / stage["id"])
    return {"stage": stage["id"], "prompt": bundle.prompt, "manifest": bundle.manifest,
            "preview": True}


def retrieve(store, job_id, attempt_id, path):
    job = store.get(job_id)
    a = store.attempt(job_id, attempt_id)
    require(a["revision"] == job["revision"] and attempt_id in job["done"].values(),
            "artifact does not belong to an accepted attempt of this revision")
    expected = active_artifacts(a, retired_claims(store.accepted(job))).get(path)
    require(expected, "not a declared artifact of this attempt")
    require(observe(job).id == job["expected"], "workspace changed")
    return artifact(job["repo"], path, expected)


def records(store, job_id, query, after, limit):
    number(limit, 1, 100, "limit")
    number(after, 0, 10**8, "cursor")
    if query:
        text(query, 256)
    job = store.get(job_id)
    result, position = [], 0
    accepted = store.accepted(job)
    retired = retired_claims(accepted)
    for attempt in accepted:
        report = attempt["result"].get("report")
        if not report:
            continue
        for group in ("records", "evidence"):
            for index, item in enumerate(report[group], 1):
                position += 1
                key = f"A{attempt['id']}.{group[0]}{index}"
                if key in retired or position <= after or query.casefold() not in encode(item).casefold():
                    continue
                result.append({"attempt": attempt["id"], "stage": attempt["stage"],
                               "id": key, "group": group,
                               "workspace": attempt["after"], "value": item})
                if len(result) == limit:
                    return {"records": result, "next": position, "revision": job["revision"]}
    return {"records": result, "next": None, "revision": job["revision"]}


def metrics(store, job_id, revision=None):
    phases, outcomes, usage = Counter(), Counter(), Counter()
    unknown = total = peak = offloaded = elapsed = 0
    first, last = None, None
    with store.measurements(job_id, revision) as (latest, counts, attempts):
        for row in attempts:
            result = row["result"] or {}
            first = first if first is not None else row["started"]
            if row["finished"] is not None:
                last = row["finished"]
            phases[row["phase"]] += 1
            outcomes[result.get("outcome", "active")] += 1
            elapsed += result.get("process", {}).get("elapsed_ms", 0)
            if row["phase"] == "check":
                continue
            reported = result.get("usage", {})
            usage.update(reported)
            if not {"input_tokens", "output_tokens"} <= reported.keys():
                unknown += 1
            context = row["context"]
            size = context.get("bytes", 0)
            peak = max(peak, size)
            total += size
            offloaded += context.get("offloaded", 0)
    return {"id": job_id, "revision": revision, "latest_revision": latest,
            "first_started": first, "last_finished": last, "sum_process_ms": elapsed,
            "sessions": phases.total() - phases["check"], "checks": phases["check"],
            "phases": phases, "outcomes": outcomes, "reported_usage": usage,
            "sessions_without_usage": unknown, "repairs": counts.get("repair", 0),
            "recoveries": counts.get("recovered", 0), "prompt_bytes": total,
            "max_prompt_bytes": peak, "offloaded_entries": offloaded}


def doctor(*, full=False):
    runtime = Codex()
    with tempfile.TemporaryDirectory() as tmp:
        env = {"HOME": tmp, "CODEX_HOME": tmp, "PATH": os.environ["PATH"], "TMPDIR": tmp}

        def call(*args):
            p = subprocess.run([runtime.binary, *args], cwd=tmp, env=env, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=12)
            require(p.returncode == 0, "Codex capability check failed")
            return p.stdout.decode()

        version = text(call("--version").strip(), 128)
        help_text = call("exec", "--help")
        catalog = decode(call("debug", "models", "--bundled"))
        require(isinstance(catalog, dict) and isinstance(catalog.get("models"), list),
                "invalid bundled model list")
        model = next((m for m in catalog["models"] if isinstance(m, dict) and m.get("slug") == MODEL), None)
        require(model, "Sol missing from the bundled CLI catalog")
        levels = model.get("supported_reasoning_levels")
        require(isinstance(levels, list) and any(isinstance(level, dict) and level.get("effort") == EFFORT
                                                for level in levels),
                "low effort missing from the bundled CLI catalog")
        required = [(help_text, ("--ephemeral", "--json", "--output-schema", "--output-last-message",
                                 "--sandbox"))]
        if full:
            required.extend(((help_text, ("--cd", "--model", "-c", "--config", "--image")),
                             (call("sandbox", "--help"), ("-P", "--include-managed-config"))))
        for usage, flags in required:
            for flag in flags:
                require(re.search(r"(?:^|\s)" + re.escape(flag) + r"(?=\s|,|=|$)", usage),
                        "required CLI option unavailable: " + flag)
        return {"cli": version, "model": MODEL, "effort": EFFORT, "catalog": "bundled",
                "default_window": model.get("context_window"), "max_window": model.get("max_context_window"),
                "account_access_tested": False, "model_called": False}
