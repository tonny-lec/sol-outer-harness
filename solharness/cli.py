"""Stable JSON commands shared by operators and parent agents."""
import argparse
import os
from pathlib import Path
import selectors
import signal
import sqlite3
import subprocess
import sys
from threading import Event
import uuid

from .common import Problem, decode, encode, ident, number, require
from .context import preflight
from .control import approve, proposal, recover, request, status, summary
from .engine import run
from .inspect import doctor, metrics, preview, records, retrieve
from .parent import commands as parent
from .runner import Codex
from .spec import normalize, schema
from .store import Store
from .workspace import default_home


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        raise Problem("invalid CLI arguments; use --help")


def parser():
    p = Parser(prog="sol", description="Delegate work to fresh Sol / low sessions. No model runs on create.")
    p.add_argument("--home", default=default_home(),
                   help="private state directory outside any Git repository")
    subs = p.add_subparsers(required=True, dest="command")

    def command(name, description, *, job=True):
        sub = subs.add_parser(name, help=description)
        if job:
            sub.add_argument("job")
        return sub

    command("doctor", "check local CLI and its bundled model list offline", job=False).add_argument(
        "--full", action="store_true", help="also check the adapter's exec and sandbox options")
    command("schema", "print the structured turn output schema", job=False)
    command("validate", "inspect a delegation without Git, a model or a state store", job=False).add_argument(
        "--spec", required=True, help="JSON file or - for stdin")
    command("list", "list the most recent 100 jobs", job=False)
    create = command("create", "validate and record a new assignment", job=False)
    create.add_argument("--repo", type=Path, required=True)
    create.add_argument("--id")
    create.add_argument("--spec", required=True, help="JSON file or - for stdin")
    command("show", "show an immutable specification").add_argument("--revision", type=int)
    command("preview", "preview a prompt without a model").add_argument("--stage")
    command("status", "inspect progress").add_argument("--quick", action="store_true",
                                                      help="omit live workspace inspection")
    command("result", "inspect current evidence").add_argument("--require-verified", action="store_true")
    command("metrics", "aggregate all attempts, including failures and earlier revisions").add_argument(
        "--revision", type=int, help="only count this revision")
    for name in ("events", "records"):
        sub = command(name, "read " + name + " using a cursor")
        sub.add_argument("--after", type=int, default=0)
        sub.add_argument("--limit", type=int, default=20)
        if name == "records":
            sub.add_argument("--query", default="")
    command("attempt", "inspect a phase report, provenance or check").add_argument("attempt", type=int)
    artifact = command("artifact", "retrieve a declared, unchanged text file")
    artifact.add_argument("attempt", type=int)
    artifact.add_argument("path")
    command("proposal", "inspect the exact scope requiring approval")
    approval = command("approve", "record explicit operator consent for this digest")
    approval.add_argument("--digest", required=True)
    approval.add_argument("--allow-model", action="store_true", required=True,
                          help="authorize metered model use within the reviewed scope")
    for name in ("run", "resume"):
        sub = command(name, "run authorized work" if name == "run" else "resume paused or retryable work")
        sub.add_argument("--once", action="store_true", help="checkpoint after one batch")
        sub.add_argument("--detach", action="store_true", help="run independently of the calling process")
        sub.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    command("pause", "interrupt safely and preserve workspace")
    command("cancel", "stop this job without rolling back files")
    revise = command("revise", "supersede requirements and fence any running attempt")
    revise.add_argument("--revision", required=True, type=int, help="current revision")
    revise.add_argument("--spec", required=True, help="complete replacement JSON file or -")
    revise.add_argument("--reason", required=True)
    command("recover", "reconcile a dead runner after inspecting the workspace").add_argument(
        "--observed", required=True, help="live fingerprint returned by status")
    parent.register(subs)
    return p


def _read(path):
    if path == "-":
        data = sys.stdin.buffer.read(262145)
    else:
        with Path(path).open("rb") as f:
            data = f.read(262145)
    require(len(data) <= 262144, "specification exceeds 256 KiB")
    return data


def _load(path):
    return decode(_read(path))


def _brief(job):
    return {key: job[key] for key in ("id", "revision", "state", "reason", "expected")}


def _detach(store, args):
    executable = Path(__file__).resolve().parents[1] / "sol"
    command = [sys.executable, "-I", "-B", str(executable), "--home", str(store.home), args.command]
    if args.command == "parent":
        command.extend([args.operation, args.project, "--by", args.by, "--at", str(args.at)])
    else:
        command.append(args.job)
    command.append("--worker")
    if args.once:
        command.append("--once")
    p = subprocess.Popen(command, start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    with p.stdout, selectors.DefaultSelector() as selector:
        selector.register(p.stdout, selectors.EVENT_READ)
        require(selector.select(timeout=155), "background startup pending; inspect status")
        ack = p.stdout.readline(4096)
    if not ack:
        raise Problem("background worker did not start; inspect status and events")
    reply = decode(ack)
    if "error" in reply:
        raise Problem(reply["error"])
    return reply


def _run(store, args, *, fence=None):
    if args.detach:
        require(not args.worker, "invalid worker options")
        return _detach(store, args), 0
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    def started():
        if args.worker:
            ack = encode({"id": args.job, "state": "running", "pid": os.getpid()})
            try:
                os.write(sys.stdout.fileno(), (ack + "\n").encode())
            except BrokenPipeError:
                # Ownership and authorization are durable even if the caller
                # exits before consuming its one-line acknowledgement.
                with store.edit(args.job) as (tx, job):
                    tx.event(job, "parent_disconnected")
            # No long-lived stdout pipe to the parent.
            with open(os.devnull, "w") as stream:
                os.dup2(stream.fileno(), sys.stdout.fileno())

    op = args.operation if fence else args.command
    job = run(store, args.job, Codex(), once=args.once, resume=op == "resume", fence=fence,
              interrupt=stop.is_set, started=started)
    return _brief(job), 0 if job["state"] in ("ready", "complete") else 1


def _identity(store, key):
    # Historical inspection must work when the CLI is no longer installed.
    try:
        return Codex().identity(Path(store.get(key)["repo"]))
    except (Problem, OSError):
        return "unavailable"


def dispatch(args):
    op = args.command
    if op == "doctor":
        return doctor(full=args.full), 0
    if op == "schema":
        return schema(), 0
    if op == "validate":
        return preflight(normalize(_load(args.spec))), 0
    if op == "parent" and args.operation in ("decide", "validate"):
        return parent.offline(args, _load)
    store = Store(args.home)
    if op in ("parent", "human"):
        return parent.execute(store, args, _load, _read, _run)
    if op == "list":
        return {"jobs": store.jobs()}, 0
    if op == "create":
        job = store.create(args.id or uuid.uuid4().hex, args.repo, _load(args.spec))
        return _brief(job), 0
    key = ident(args.job)
    if op == "show":
        rev = args.revision if args.revision is not None else store.get(key)["revision"]
        return store.version(key, number(rev, 1, 2**63-1, "revision")), 0
    if op == "preview":
        return preview(store, key, args.stage), 0
    if op == "status":
        identity = None if args.quick else _identity(store, key)
        return status(store, key, inspect=not args.quick, runtime_id=identity), 0
    if op == "events":
        events = store.events(key, args.after, args.limit)
        return {"events": events, "next": events[-1]["seq"] if events else args.after}, 0
    if op == "records":
        return records(store, key, args.query, args.after, args.limit), 0
    if op == "metrics":
        return metrics(store, key, args.revision), 0
    if op == "result":
        result = summary(store, key, runtime_id=_identity(store, key))
        return result, int(args.require_verified and not result["verified"])
    if op in ("attempt", "artifact"):
        aid = number(args.attempt, 1, 2**63-1, "attempt")
        if op == "attempt":
            return store.attempt(key, aid), 0
        return retrieve(store, key, aid, args.path), 0
    if op == "proposal":
        return proposal(store, key, Codex()), 0
    if op == "approve":
        require(args.allow_model, "explicit model approval required")
        return _brief(approve(store, key, Codex(), args.digest)), 0
    if op in ("run", "resume"):
        return _run(store, args)
    if op == "revise":
        job = request(store, key, op, revision=args.revision, reason=args.reason, spec=_load(args.spec))
    elif op in ("pause", "cancel"):
        job = request(store, key, op)
    else:
        job = recover(store, key, args.observed)
    return dict(_brief(job), pending=job["control"]["kind"] if job["control"] else None), 0


def main():
    args = None
    try:
        args = parser().parse_args()
        reply, code = dispatch(args)
        print(encode(reply))
        return code
    except (Problem, OSError, sqlite3.Error, subprocess.TimeoutExpired) as exc:
        target = sys.stdout if getattr(args, "worker", False) else sys.stderr
        message = str(exc) if isinstance(exc, Problem) else f"local operation failed ({type(exc).__name__})"
        print(encode({"error": message}), file=target, flush=True)
        return 2
