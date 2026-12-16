"""Advisory decision routing. Execution authority is checked separately in the ledger."""
from ..common import array, fields, ident, number, require, text

DENIED = frozenset("""
password_plain password_reversible client_signing_secret sql_injection authorization_skip
secret_or_personal_data_in_code_logs_commits nested_harness_pollution hook_bypass git_force_push
git_reset_hard protected_direct_commit protected_direct_push stage_unlisted_paths
""".split())
APPROVAL = frozenset("""
api_break schema_break dependency_add security_change billing_change irreversible_delete
external_write git_push issue_write pr_write final_merge harness_change lock_add cache_add
readme_add workflow_optin model_run budget_increase grant_expansion
""".split())
ORDINARY = frozenset({"inspect", "technical", "local_change", "prioritize", "verify"})
RESERVED = frozenset("""
product preference priority compatibility operations privacy security risk external
money lock_in rights reserved
""".split())
SOURCES = ("request", "answer", "rule", "observation", "judgment", "assumption", "hypothesis")
COSTS = ("low", "medium", "high")


def screen_check(argv):
    """Catch obvious category mistakes in direct argv. This cannot vet the program's internals."""
    binary = argv[0].rsplit("/", 1)[-1].casefold()
    words = argv[1:]
    command = words[0] if words else ""
    if binary == "git":
        # Only direct inspection subcommands are meaningful as acceptance checks.
        # Refuse alternate command dispatch through git's configuration flags.
        require(command in ("diff", "diff-files", "diff-index", "diff-tree", "grep", "log", "ls-files",
                            "ls-tree", "rev-parse", "rev-list", "show", "status", "version", "--version"),
                "use a direct Git inspection command for an acceptance check")
    if binary in ("codex", "sol"):
        require(command in ("--version", "--help"), "a check may not start or control another agent")
    if binary == "gh":
        require(command in ("--version", "--help") or words[:2] in (
            ["issue", "view"], ["issue", "list"], ["pr", "view"], ["pr", "list"], ["pr", "diff"]),
            "publishing and remote changes cannot be acceptance checks")
    if binary in ("npm", "pnpm", "yarn", "cargo", "poetry", "uv", "twine"):
        require(command not in ("publish", "unpublish", "upload"), "publishing cannot be an acceptance check")


def _enum(value, choices):
    require(isinstance(value, str) and value in choices, "invalid decision category")
    return value


def decide(data):
    fields(data, required=("action", "intent", "authority", "knowledge", "impacts", "reversible",
                           "verifiable", "delay", "attention"))
    action = _enum(data["action"], ORDINARY | DENIED | APPROVAL)
    authority = _enum(data["authority"], ("within", "outside", "unknown", "forbidden"))
    intent = _enum(data["intent"], ("derived", "unclear", "changes"))
    knowledge = _enum(data["knowledge"], ("known", "discoverable", "uncertain", "preference"))
    impacts = {_enum(i, RESERVED | {"local", "wide"}) for i in array(data["impacts"], 16, minimum=1)}
    require(all(type(data[k]) is bool for k in ("reversible", "verifiable")), "expected boolean")
    delay, attention = (COSTS.index(_enum(data[k], COSTS)) for k in ("delay", "attention"))

    def result(route, reason):
        return {"route": route, "reason": reason, "authorizes_execution": False,
                "timing": ("batch" if delay < attention else "now") if route == "ask" else None,
                "reserved_impacts": sorted(impacts & RESERVED)}

    # Neither urgency nor a claimed positive answer can override hard boundaries.
    if action in DENIED or authority == "forbidden":
        return result("deny", "prohibited_by_policy")
    if action in APPROVAL or authority == "outside":
        return result("approval", "check_exact_operation_grant_or_stop")
    if authority == "unknown":
        return result("investigate", "establish_authority_without_acting")
    if intent == "changes" or "reserved" in impacts:
        return result("ask", "human_retained_scope")
    if knowledge == "discoverable":
        return result("investigate", "consult_sources_and_test")
    if knowledge == "preference" or intent == "unclear" or impacts & RESERVED or not data["reversible"]:
        return result("ask", "value_or_material_consequence")
    if not data["verifiable"]:
        return result("investigate", "find_independent_evidence")
    if knowledge == "uncertain":
        if "wide" in impacts:
            return result("investigate", "reduce_blast_radius")
        if delay < attention:
            return result("defer", "continue_independent_work")
        return result("assume", "record_reversal_and_revisit_condition")
    return result("decide", "technical_within_scope")


def question(data):
    fields(data, required=("id", "blocks", "subject", "why", "delay_effect", "decision", "checked",
                           "options", "recommend", "reason"))
    ident(data["id"])
    steps = [ident(v) for v in array(data["blocks"], 32, minimum=1)]
    require(len(set(steps)) == len(steps), "duplicate blocked step")
    require(decide(data["decision"])["route"] == "ask", "not a human preference decision")
    for name in ("subject", "why", "delay_effect", "reason"):
        text(data[name], 1024)
    fields(data["checked"], required=("spec", "code", "history", "primary", "probe"))
    for item in data["checked"].values():
        text(item, 1024)
    options = array(data["options"], 6, minimum=2)
    for option in options:
        fields(option, required=("choice", "impact"))
        text(option["choice"], 256)
        text(option["impact"], 1024)
    require(len({o["choice"] for o in options}) == len(options), "duplicate options")
    number(data["recommend"], 0, len(options)-1, "recommend")
    return data


def note(data):
    fields(data, required=("kind", "text", "source", "ref"), optional=("revisit", "supersedes"))
    _enum(data["kind"], ("finding", "decision", "risk", "assumption", "hypothesis", "progress",
                          "correction", "counterexample", "dependency", "unknown"))
    _enum(data["source"], SOURCES)
    text(data["text"])
    text(data["ref"], 1024)
    if "revisit" in data or data["source"] == "assumption" or data["kind"] == "assumption":
        text(data.get("revisit"), 1024)
    if "supersedes" in data or data["kind"] == "correction":
        number(data.get("supersedes"), 1, 2**63-1, "supersedes")
    return data
