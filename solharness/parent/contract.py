"""Compile a parent's proposed milestones to existing, closed Sol job contracts."""
from ..common import array, as_bytes, fields, ident, number, relative, require, text
from ..context import preflight
from ..spec import PRESETS, ancestors, is_writer, normalize, preset
from .policy import SOURCES, screen_check

STRATEGIES = {
    "review": ("review",),
    "design": ("research", "architecture"),
    "diagnose": ("debugging",),
    "debug_fix": ("debugging", "implementation", "verification"),
    "refactor": ("analysis", "planning", "implementation", "review", "verification"),
    "integrate": ("integration", "verification"),
    "verify": ("verification",),
}
LISTS = ("scope", "non_goals", "constraints", "reserved", "prohibited", "escalate", "completion")
# Keep the parent-supplied boundary separate from the child's assignment.
LABELS = dict(zip(LISTS, ("Scope", "Non-goal", "Constraint", "Reserved for human",
                          "Prohibited", "Stop and report if", "Completion condition")))


def _selection(value, allowed, label, *, required=False):
    keys = [ident(item) for item in array(value, minimum=int(required))]
    require(len(set(keys)) == len(keys) and set(keys) <= set(allowed), "invalid " + label)
    return keys


def _stages(step):
    require(("strategy" in step) != ("stages" in step), "use one strategy or a custom DAG")
    if "stages" in step:
        stages = array(step["stages"], minimum=1)
    else:
        key = ident(step["strategy"])
        if key in PRESETS:
            stages = preset(key)
        else:
            require(key in STRATEGIES, "unknown strategy")
            stages = []
            for phase in STRATEGIES[key]:
                stages.append({"id": phase, "phase": phase,
                               "needs": [stages[-1]["id"]] if stages else []})
    writes = [relative(p) for p in array(step.get("writes", []))]
    focus = [relative(p) for p in array(step.get("focus", []))]
    result = []
    for stage in stages:
        require(isinstance(stage, dict) and isinstance(stage.get("phase"), str), "missing phase")
        stage = {"focus": focus, **stage}
        if is_writer(stage):
            own = [relative(p) for p in array(stage.get("writes", writes), minimum=1)]
            require(not writes or all(any(p == r or p.startswith(r + "/") for r in writes) for p in own),
                    "stage expands milestone write scope")
            stage["writes"] = own
        result.append(stage)
    require(not writes or any(map(is_writer, result)), "read-only steps cannot request writes")
    return result


def _baseline(items, spec, writing):
    # Each negative control runs the *same* read-only command as the postcondition.
    # A nonzero exit alone could just be a missing executable or a broken environment.
    checks = {c["id"]: c for c in spec["checks"]}
    used = {s["id"].casefold() for s in spec["stages"] + spec["checks"]}
    result = []
    for index, item in enumerate(array(items, 32), 1):
        fields(item, required=("check", "exit", "expect"))
        name = ident(item["check"])
        check = checks.get(name)
        require(writing and check and check["sandbox"] == "read-only", "baseline needs a read-only change check")
        require(name not in {b["check"] for b in result}, "duplicate baseline")
        code = number(item["exit"], 1, 124, "expected failure exit")
        marker = text(item["expect"], 512)
        require(code != 71 and marker != check["expect"], "use distinct failure and success signals")
        key = f"before.{index}"
        require(key not in used, "baseline name collides with a stage or check")
        result.append({"check": name, "exit": code, "expect": marker, "id": key})
    return result


def _compile_step(doc, raw, checks, constraints):
    fields(raw, required=("id", "goal"), optional=("needs", "optional", "strategy", "stages", "writes",
                                                  "focus", "covers", "checks", "attempts", "baseline"))
    key = ident(raw["id"])
    optional = raw.get("optional", False)
    require(type(optional) is bool, "optional must be boolean")
    stages = _stages(raw)
    writing = any(map(is_writer, stages))
    require(not optional or not writing, "optional investigation must be read-only")
    reqs = doc["requirements"]
    covers = _selection(raw.get("covers", list(reqs)), reqs, "requirement subset", required=True)
    mandatory_checks = writing or key == doc["final"]
    ids = _selection(raw.get("checks", list(checks) if mandatory_checks else []), checks, "check subset")
    if key == doc["final"]:
        require(set(covers) == reqs.keys() and set(ids) == checks.keys() and not optional,
                "the mandatory final milestone must cover the entire contract")
    goal = text(raw["goal"], 4096)
    spec = normalize({"intent": doc["objective"] + "\nMilestone: " + goal,
                      "requirements": {k: reqs[k]["criterion"] for k in covers},
                      "constraints": constraints, "protected": doc["protected"], "stages": stages,
                      "checks": [checks[k] for k in ids],
                      "limits": dict(doc["limits"], max_sessions=min(doc["limits"]["max_sessions"], 256))})
    origins = {k: {"source": reqs[k]["source"], "ref": reqs[k]["ref"]} for k in covers}
    flight = preflight(spec, origins=origins)
    if writing:
        require(not flight["no_machine_check"], "every change criterion needs independent check coverage")
        for s in spec["stages"]:
            for path in s["writes"]:
                require(not any(path == p or path.startswith(p + "/") for p in doc["protected"]),
                        "writer cannot target a protected input")
    baseline = _baseline(raw.get("baseline", []), spec, writing)
    attempts = number(raw.get("attempts", 2), 1, 8, "attempts")
    runs = len(baseline) + len(spec["checks"]) * (1 + (spec["limits"]["repairs"] if writing else 0))
    return {"id": key, "goal": goal, "strategy": raw.get("strategy", "custom"),
            "baseline": baseline, "attempts": attempts, "origins": origins,
            "max_check_runs": runs + attempts - 1 if runs else 0,
            "optional": optional, "needs": [ident(i) for i in array(raw.get("needs", []), 32)],
            "sessions": flight["max_planned_sessions"], "spec": spec}


def compile_plan(raw):
    fields(raw, required=("objective", "requirements", "steps"),
           optional=(*LISTS, "protected", "limits", "checks", "final"))
    doc = {name: [text(v, 2048) for v in array(raw.get(name, []))] for name in LISTS}
    doc["objective"] = text(raw["objective"], 8192)
    doc["protected"] = [relative(p) for p in array(raw.get("protected", []))]
    reqs = raw["requirements"]
    require(isinstance(reqs, dict) and 1 <= len(reqs) <= 64, "provide 1 to 64 requirements")
    for key, value in reqs.items():
        ident(key)
        fields(value, required=("criterion", "source", "ref"))
        require(value["source"] in SOURCES, "unknown requirement provenance")
        text(value["criterion"])
        text(value["ref"], 1024)
    doc["requirements"] = reqs
    constraints = [f"{LABELS[name]}: {value}" for name in LISTS for value in doc[name]]
    checks = {}
    for item in array(raw.get("checks", []), 32):
        require(isinstance(item, dict), "invalid check")
        name = ident(item.get("id"))
        require(name not in checks, "duplicate check")
        checks[name] = item
    limits = raw.get("limits", {})
    require(isinstance(limits, dict), "invalid limits")
    total = number(limits.get("max_sessions", 24), 1, 10000, "cumulative max_sessions")
    doc["limits"] = dict(limits, max_sessions=total)
    steps = array(raw["steps"], 32, minimum=1)
    require(all(isinstance(s, dict) for s in steps), "invalid milestone")
    doc["final"] = ident(raw.get("final", steps[-1].get("id")))
    compiled = [_compile_step(doc, s, checks, constraints) for s in steps]
    by_id = {s["id"]: s for s in compiled}
    require(len({s["id"].casefold() for s in compiled}) == len(steps), "duplicate milestone")
    require(doc["final"] in by_id, "unknown final milestone")
    required = {s["id"] for s in compiled if not s["optional"]}
    for step in compiled:
        need = step["needs"]
        require(len(need) == len(set(need)) and set(need) <= required,
                "dependencies must be distinct mandatory milestones")
    graph = {"stages": compiled}
    chain = ancestors(graph, doc["final"]) | {doc["final"]}
    require(chain == required, "final milestone must depend on all mandatory milestones")
    doc["required_sessions"] = sum(s["sessions"] for s in compiled if not s["optional"])
    require(doc["required_sessions"] <= total, "budget too small for required milestones")
    final = by_id[doc["final"]]["spec"]
    doc["limits"] = dict(final["limits"], max_sessions=total)
    doc["checks"] = final["checks"]
    for check in doc["checks"]:
        screen_check(check["argv"])
    doc["steps"] = by_id
    change = any(is_writer(s) for step in compiled for s in step["spec"]["stages"])
    if change:
        require(any(s["phase"] == "verification" for s in final["stages"]),
                "a change requires final independent verification")
        require(not preflight(final)["no_machine_check"], "final checks must cover all requirements")
        require(all(c["expect"] for c in doc["checks"]), "change checks need an expected signal")
    doc["kind"] = "change" if change else "report"
    require(len(as_bytes(doc)) <= 1048576, "compiled plan exceeds one MiB")
    return doc


def material_changes(before, after):
    return sorted(key for key in (before or {}).keys() | after.keys()
                  if (before or {}).get(key) != after.get(key))


def available(p, selected):
    """Reserve enough calls for every remaining mandatory milestone, including splits."""
    doc = p["plan"]
    reserve = sum(s["sessions"] for k, s in doc["steps"].items()
                  if k != selected["id"] and not s["optional"] and k not in p["done"])
    left = doc["limits"]["max_sessions"] - p["spent"]["sessions"] - reserve
    cap = doc["limits"]["max_tokens"]
    if cap and (p["spent"]["unknown"] or p["spent"]["tokens"] >= cap):
        return 0
    return min(256, left)


def allocation(p, step):
    limits = dict(step["spec"]["limits"], max_sessions=available(p, step))
    require(limits["max_sessions"] >= step["sessions"], "insufficient unreserved budget")
    if limits["max_tokens"]:
        limits["max_tokens"] -= p["spent"]["tokens"]
    return dict(step["spec"], limits=limits)
