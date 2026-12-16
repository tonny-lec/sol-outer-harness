"""Instructions for the CLI parser. No parsing path supplies a positive operator response."""
import argparse
from pathlib import Path

from ..common import Problem, ident, require
from ..control import recover
from . import authority, inspection, ledger, projects
from .assessment import assess
from .contract import compile_plan
from .execution import dispatch
from .human import dialog
from .ledger import Fence
from .policy import decide


def register(subs):
    operator = subs.add_parser("human", help="open local decision, consent or stop controls")
    operator.add_argument("project")
    operator.add_argument("--at", type=int, required=True)
    mode = operator.add_mutually_exclusive_group()
    mode.add_argument("--question")
    mode.add_argument("--intervene", action="store_true")

    cmds = subs.add_parser("parent", help="manage a durable project across fresh sessions")
    ops = cmds.add_subparsers(dest="operation", required=True)

    def command(name, help_text, *, project=True, write=False, data=False):
        sub = ops.add_parser(name, help=help_text)
        if project:
            sub.add_argument("project")
        if write:
            sub.add_argument("--by", required=True, help="parent session label")
            sub.add_argument("--at", required=True, type=int, help="project version from brief")
        if data:
            sub.add_argument("--input", default="-", help="file or - for stdin (default)")
        return sub

    def page(sub, limit=20):
        sub.add_argument("--after", type=int, default=0)
        sub.add_argument("--limit", type=int, default=limit)

    command("decide", "classify a decision without granting authority", project=False, data=True)
    command("validate", "compile a project draft offline", project=False, data=True)
    page(command("list", "find projects for handoff", project=False))
    start = command("open", "preserve an original natural language request (plain UTF-8)", data=True)
    start.add_argument("--repo", type=Path, required=True)
    start.add_argument("--by", required=True)
    brief = command("brief", "bounded current status and next decision")
    brief.add_argument("--require-complete", action="store_true")
    watch = command("watch", "wait for a project or child event")
    watch.add_argument("--cursor", required=True)
    watch.add_argument("--timeout", type=int, default=30)
    page(command("history", "list past actions"))
    command("event", "read an action by sequence").add_argument("seq", type=int)
    show = command("show", "fetch only a selected project section")
    show.add_argument("section", choices=("intent", "plan", "draft", "grant", "memory",
                                          "questions", "milestones", "done"))
    page(show, 8)
    command("proposal", "inspect exact authorization scope without granting it")
    command("trace", "trace one requirement to checks, evidence and decisions").add_argument("criterion")
    command("metrics", "aggregate project usage and operating events")
    command("take", "fence a previous parent; --by is the successor", write=True)
    plan = command("plan", "propose a complete version of the delegation", write=True, data=True)
    plan.add_argument("--reason", help="required when replacing a previous proposal")
    plan.add_argument("--refresh", action="store_true", help="rebase an unchanged plan onto new physical inputs")
    for name, label in (("record", "add or supersede a sourced decision, observation or risk"),
                        ("ask", "record a batch of decision cards"),
                        ("reply", "record an attributed answer, never execution permission"),
                        ("choose", "exercise a bounded choice delegated through the operator interface"),
                        ("pause", "pause the assigned runner"), ("stop", "cancel this milestone"),
                        ("hold", "hold the whole project until explicit release"),
                        ("proceed", "release a parent-originated project hold"),
                        ("amend", "change intent and revoke execution"), ("withdraw", "end this request"),
                        ("assess", "independently evaluate or retire a job")):
        command(name, label, write=True, data=True)
    assign = command("dispatch", "materialize an eligible authorized milestone", write=True)
    assign.add_argument("step")
    assign.add_argument("--note", action="append", type=int, default=[], help="active note event number")
    for name in ("run", "resume"):
        run = command(name, "start or resume the current delegation", write=True)
        run.add_argument("--once", action="store_true")
        run.add_argument("--detach", action="store_true")
        run.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    command("recover", "reconcile a dead supervisor", write=True).add_argument("--observed", required=True)


def offline(args, load):
    if args.operation == "decide":
        return decide(load(args.input)), 0
    plan = compile_plan(load(args.input))
    return {"kind": plan["kind"], "required_sessions": plan["required_sessions"], "final": plan["final"],
            "milestones": {k: {"sessions": v["sessions"], "needs": v["needs"], "optional": v["optional"]}
                           for k, v in plan["steps"].items()}, "limits": plan["limits"]}, 0


def _operator(store, args):
    key = ident(args.project)
    if args.question is not None:
        return authority.operator_decision(store, key, args.at, ident(args.question), dialog)
    if args.intervene:
        return authority.operator_stop(store, key, args.at, dialog)
    return authority.authorize(store, key, args.at, None, dialog)


def execute(store, args, load, read, run):
    ledger.initialize(store)
    if args.command == "human":
        return _operator(store, args), 0
    op = args.operation
    if op == "list":
        return ledger.listing(store, args.after, args.limit), 0
    key = ident(args.project)
    if op == "open":
        try:
            original = read(args.input).decode("utf-8")
        except UnicodeError as exc:
            raise Problem("expected a UTF-8 request") from exc
        return ledger.create(store, key, args.by, args.repo, original), 0
    if op == "brief":
        result = inspection.brief(store, key, None)
        return result, int(args.require_complete and not result["completed"])
    if op == "watch":
        return inspection.watch(store, key, args.cursor, args.timeout, None), 0
    if op == "show":
        return inspection.show(store, key, args.section, args.after, args.limit), 0
    if op == "history":
        return ledger.history(store, key, args.after, args.limit), 0
    if op == "event":
        return ledger.detail(store, key, args.seq), 0
    if op == "proposal":
        return authority.offer(store, ledger.get(store, key), None), 0
    if op == "trace":
        return inspection.trace(store, key, ident(args.criterion), None), 0
    if op == "metrics":
        return inspection.measures(store, key), 0
    fence = Fence(key, ident(args.by), args.at)
    if op == "take":
        return ledger.take(store, fence), 0
    if op == "plan":
        return projects.propose(store, fence, load(args.input), reason=args.reason, refresh=args.refresh), 0
    if op == "record":
        return projects.record(store, fence, load(args.input)), 0
    if op == "ask":
        return projects.ask(store, fence, load(args.input)), 0
    if op in ("reply", "choose"):
        return projects.resolve(store, fence, op, load(args.input)), 0
    if op in ("pause", "stop", "amend", "withdraw", "hold", "proceed"):
        return projects.intervene(store, fence, op, load(args.input)), 0
    if op == "dispatch":
        return dispatch(store, fence, args.step, None, args.note), 0
    if op == "assess":
        return assess(store, fence, load(args.input), None), 0
    p = ledger.get(store, key)
    ledger.assert_fence(p, fence, terminal=op == "recover")
    require(p["active"], "no active delegation")
    if op == "recover":
        recover(store, p["active"], args.observed, fence=fence)
        return ledger.receipt(ledger.get(store, key)), 0
    require(op in ("run", "resume"), "unknown execution request")
    args.job = p["active"]
    return run(store, args, fence=fence)
