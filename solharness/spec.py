"""Contracts for delegation, phase selection and structured claims."""
from .common import array, as_bytes, fields, ident, number, relative, require, text

MODEL = "gpt-6.2-sol"
EFFORT = "low"
WRITERS = {"implementation", "testing", "refinement", "integration"}
INDEPENDENT = {"review", "verification"}
PHASES = WRITERS | INDEPENDENT | {"research", "analysis", "architecture", "planning", "debugging"}
RECORDS = ("finding", "decision", "rationale", "plan", "risk", "question", "progress",
           "correction", "dependency", "counterexample", "next_step")
OUTCOMES = ("done", "blocked", "changes_requested", "replan")
# default, lower and upper bounds. These are operating limits, not model limits.
LIMITS = {
    "parallel": (2, 1, 8),
    "session_seconds": (1800, 1, 28800),
    "max_sessions": (24, 1, 256),
    "max_tokens": (0, 0, 10**10),
    "repairs": (1, 0, 5),
    "prompt_bytes": (24576, 2048, 262144),
}
PRESETS = {
    "research": [("research",), ("analysis",)],
    "fix": [("implementation",), ("verification",)],
    "feature": [("research", "analysis"), ("architecture",), ("planning",),
                ("implementation",), ("testing",), ("review", "verification")],
    "project": [("architecture",), ("planning",), ("implementation",), ("testing",),
                ("integration",), ("review", "verification")],
    "audit": [("review", "verification")],
}


def is_writer(stage):
    return stage["phase"] in WRITERS


def preset(name):
    require(isinstance(name, str) and name in PRESETS, "unknown workflow")
    stages, previous = [], []
    for group in PRESETS[name]:
        for phase in group:
            stages.append({"id": phase, "phase": phase, "needs": previous})
        previous = list(group)
    return stages


def ancestors(spec, key):
    by_id = {s["id"]: s for s in spec["stages"]}
    seen, pending = set(), [key]
    while pending:
        current = pending.pop()
        require(current in by_id, "unknown dependency")
        for need in by_id[current]["needs"]:
            require(need != key, "cyclic dependencies")
            if need not in seen:
                seen.add(need)
                pending.append(need)
    return seen


def ready_batch(spec, done):
    """Admit an ordered group of readers or exactly one writer."""
    result = []
    for stage in spec["stages"]:
        if stage["id"] in done or not all(n in done for n in stage["needs"]):
            continue
        if is_writer(stage):
            return result or [stage["id"]]
        result.append(stage["id"])
        if len(result) == spec["limits"]["parallel"]:
            break
    return result


def _stage(s):
    fields(s, required=("id", "phase"),
           optional=("goal", "focus", "needs", "gate", "writes", "split_from", "images", "web_search"))
    require(isinstance(s["phase"], str) and s["phase"] in PHASES, "unknown phase")
    gate = s.get("gate", False)
    require(type(gate) is bool, "gate must be boolean")
    needs = [ident(i) for i in array(s.get("needs", []))]
    require(len(set(needs)) == len(needs), "duplicate dependency")
    writes = [relative(i) for i in array(s.get("writes", []))]
    require(not writes or is_writer(s), "only writing stages may declare writes")
    images = [relative(i) for i in array(s.get("images", []), 4)]
    require(all(i.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) for i in images),
            "select PNG, JPEG or WebP input")
    search = s.get("web_search", "disabled")
    require(search in ("disabled", "cached", "live"), "unsupported web search mode")
    result = {"id": ident(s["id"]), "phase": s["phase"], "gate": gate, "needs": needs, "writes": writes,
              "images": images, "web_search": search,
              "goal": text(s.get("goal", s["phase"]), 4096),
              "focus": [relative(i) for i in array(s.get("focus", []))]}
    if "split_from" in s:
        split = s["split_from"]
        fields(split, required=("stage", "max_parts"))
        require(s["phase"] == "implementation" and ident(split["stage"]) in needs,
                "only implementation may split from a direct prerequisite")
        result["split_from"] = {"stage": split["stage"],
                                "max_parts": number(split["max_parts"], 2, 8, "max_parts")}
    return result


def _check(c, requirements):
    fields(c, required=("id", "argv", "covers"), optional=("timeout", "sandbox", "expect", "share"))
    argv = [text(i, 2048) for i in array(c["argv"], 64, minimum=1)]
    for token in argv:
        flag = token.partition("=")[0].casefold().replace("_", "-")
        require(flag not in ("--api-key", "--password", "--secret", "--token", "--access-token"),
                "do not pass credentials through check arguments")
    share = c.get("share", True)
    require(type(share) is bool, "share must be boolean")
    covers = [ident(i) for i in array(c["covers"], minimum=1)]
    require(set(covers) <= requirements.keys(), "check refers to unknown requirement")
    sandbox = c.get("sandbox", "read-only")
    require(sandbox in ("read-only", "workspace-write"), "invalid check sandbox")
    expect = c.get("expect")
    return {"id": ident(c["id"]), "argv": argv, "covers": covers, "sandbox": sandbox, "share": share,
            "timeout": number(c.get("timeout", 300), 1, 7200, "check timeout"),
            "expect": None if expect is None else text(expect, 512)}


def normalize(raw):
    fields(raw, required=("intent", "requirements"),
           optional=("workflow", "stages", "checks", "constraints", "limits", "protected"))
    require(("workflow" in raw) != ("stages" in raw), "provide exactly one of workflow or stages")
    reqs = raw["requirements"]
    require(isinstance(reqs, dict) and 1 <= len(reqs) <= 64, "provide 1 to 64 requirements")
    limits = raw.get("limits", {})
    fields(limits, optional=LIMITS)
    limits = {k: number(limits.get(k, default), lo, hi, k) for k, (default, lo, hi) in LIMITS.items()}
    stages = preset(raw["workflow"]) if "workflow" in raw else raw["stages"]
    spec = {"intent": text(raw["intent"], 16384),
            "requirements": {ident(k): text(v) for k, v in reqs.items()},
            "constraints": [text(c) for c in array(raw.get("constraints", []))],
            "protected": [relative(p) for p in array(raw.get("protected", []))],
            "limits": limits, "stages": [_stage(s) for s in array(stages, minimum=1)],
            "checks": [_check(c, reqs) for c in array(raw.get("checks", []), 32)]}
    ids = [s["id"] for s in spec["stages"] + spec["checks"]]
    roles = {s["id"]: s["phase"] for s in spec["stages"]}
    split_planners = set()
    for stage in spec["stages"]:
        if split := stage.get("split_from"):
            require(roles.get(split["stage"]) == "planning", "split_from needs a planning stage")
            require(split["stage"] not in split_planners, "each split needs a dedicated planner")
            split_planners.add(split["stage"])
            ids.extend(ident(f"{stage['id']}.part{i}") for i in range(1, split["max_parts"]))
    require(len(ids) == len({k.casefold() for k in ids}), "stage and check IDs must be distinct")
    graph = {s["id"]: ancestors(spec, s["id"]) for s in spec["stages"]}
    writers = {s["id"] for s in spec["stages"] if is_writer(s)}
    if writers:
        require(any(s["phase"] == "verification" and writers <= graph[s["id"]]
                    for s in spec["stages"]), "verification must depend on all writers")
        require(spec["checks"], "a change needs at least one independent acceptance command")
    else:
        require(all(c["sandbox"] == "read-only" for c in spec["checks"]),
                "read-only workflow cannot run writable checks")
    require(limits["max_sessions"] >= len(ids) - len(spec["checks"]), "max_sessions is smaller than the plan")
    require(len(as_bytes(spec)) <= 262144, "specification too large")
    return spec


def itinerary(job):
    """Expand only the number and focus of pre-authorized serial pieces."""
    spec = job["spec"]
    if not job["parts"]:
        return spec
    stages = []
    for stage in spec["stages"]:
        split = job["parts"].get(stage["id"])
        if not split:
            stages.append(stage)
            continue
        previous = stage["needs"]
        total = len(split["items"])
        for i, suggestion in enumerate(split["items"], 1):
            key = stage["id"] if i == total else f"{stage['id']}.part{i}"
            piece = {"number": i, "total": total, "from_attempt": split["attempt"], "suggestion": suggestion}
            stages.append(dict(stage, id=key, needs=previous, piece=piece))
            previous = [key]
    return dict(spec, stages=stages)


def schema():
    def obj(properties):
        return {"type": "object", "additionalProperties": False, "required": list(properties),
                "properties": properties}

    def many(items):
        return {"type": "array", "items": items}

    string = {"type": "string"}
    return obj({
        "outcome": {"type": "string", "enum": list(OUTCOMES)},
        "summary": string,
        "records": many(obj({"kind": {"type": "string", "enum": list(RECORDS)},
                             "text": string, "source": string})),
        "evidence": many(obj({"requirement": string, "observation": string, "source": string})),
        "artifacts": many(string),
    })


def response(data, spec, phase):
    """Enforce the contract locally too. A valid claim is not proof of success."""
    fields(data, required=schema()["required"])
    require(data["outcome"] in OUTCOMES, "unsupported outcome")
    text(data["summary"])
    for item in array(data["records"]):
        fields(item, required=("kind", "text", "source"))
        require(item["kind"] in RECORDS, "invalid record kind")
        text(item["text"])
        text(item["source"], 1024)
    covered = set()
    for item in array(data["evidence"], 128):
        fields(item, required=("requirement", "observation", "source"))
        key = ident(item["requirement"])
        require(key in spec["requirements"], "unknown requirement in evidence")
        covered.add(key)
        text(item["observation"])
        text(item["source"], 1024)
    if phase == "verification" and data["outcome"] == "done":
        require(covered == spec["requirements"].keys(), "verification must address every requirement")
    for path in array(data["artifacts"], 128):
        relative(path)
    require(len(as_bytes(data)) <= 131072, "final report too large")
    return data
