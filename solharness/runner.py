"""Adapter to the local Codex executable. Only one fresh turn per attempt."""
from collections import Counter
import hashlib
import os
from pathlib import Path
import shutil
import stat

from .common import Problem, as_bytes, decode, digest, number, require
from .process import execute
from .spec import MODEL, EFFORT, is_writer, response, schema
from .workspace import image_path

OVERRIDES = (
    'model_provider="openai"', f'model_reasoning_effort="{EFFORT}"', 'approval_policy="never"',
    "agents.enabled=false", "memories.use_memories=false", "memories.generate_memories=false",
    "sandbox_workspace_write.network_access=false",
    "sandbox_workspace_write.exclude_slash_tmp=true",
    "sandbox_workspace_write.exclude_tmpdir_env_var=true",
    "sandbox_workspace_write.writable_roots=[]",
)


def session_command(binary, repo, stage, folder):
    argv = [binary, "exec", "--ephemeral", "--json", "--model", MODEL,
            "--cd", str(repo), "--sandbox", "workspace-write" if is_writer(stage) else "read-only"]
    for value in OVERRIDES:
        argv.extend(("-c", value))
    argv.extend(("-c", f'web_search="{stage["web_search"]}"'))
    for i, name in enumerate(stage["images"]):
        argv.extend(("--image", str(image_path(folder, i, name))))
    return [*argv, "--output-schema", str(folder / "schema.json"),
            "--output-last-message", str(folder / "answer.json"), "-"]


def check_command(binary, check):
    profile = ":read-only" if check["sandbox"] == "read-only" else ":workspace"
    return [binary, "sandbox", "-P", profile, "--include-managed-config", "--", *check["argv"]]


def _hash(message):
    try:
        return hashlib.sha256(message.strip().encode()).hexdigest()
    except UnicodeError as exc:
        raise Problem("invalid Unicode in Codex event") from exc


class UnexpectedAgent(Problem):
    """The CLI reported a change to the authorized model or agent topology."""


class Events:
    """An item error can be a deprecation warning. A failed turn is terminal."""
    def __init__(self):
        self.state = "initial"
        self.counts = Counter()
        self.usage = {}
        self.final_hash = None
        self.thread = None

    def line(self, raw):
        event = decode(raw)
        require(isinstance(event, dict) and isinstance(event.get("type"), str), "invalid JSONL event")
        kind = event["type"]
        self.counts["events"] += 1
        require(self.counts["events"] <= 100000, "event count exceeded limit")
        if kind == "thread.started":
            require(self.state == "initial" and isinstance(event.get("thread_id"), str)
                    and event["thread_id"], "unexpected thread start")
            self.state = "thread"
            self.thread = _hash(event["thread_id"])
        elif kind == "turn.started":
            require(self.state == "thread", "unexpected turn start")
            self.state = "turn"
        elif kind == "turn.completed":
            require(self.state == "turn", "unexpected turn completion")
            usage = event.get("usage")
            require(isinstance(usage, dict), "usage missing")
            for key in ("input_tokens", "output_tokens", "cached_input_tokens",
                        "cache_write_input_tokens", "reasoning_output_tokens"):
                if key in usage or key in ("input_tokens", "output_tokens"):
                    self.usage[key] = number(usage.get(key), 0, 10**12, "usage")
            self.state = "completed"
        elif kind in ("turn.failed", "error"):
            self.state = "failed"
        elif kind in ("item.started", "item.updated", "item.completed"):
            item = event.get("item")
            require(isinstance(item, dict), "invalid event item")
            label = item.get("type")
            if label == "error":
                message = item.get("message", "")
                if isinstance(message, str) and message.lstrip().casefold().startswith("model rerouted:"):
                    raise UnexpectedAgent("model rerouting reported")
                if item.get("severity") == "warning":
                    label = "warning"
            if label in ("sub_agent_activity", "collab_tool_call"):
                raise UnexpectedAgent("unexpected subagent activity")
            if kind != "item.completed":
                return
            if label == "agent_message":
                require(self.state == "turn" and isinstance(item.get("text"), str), "invalid agent message")
                self.final_hash = _hash(item["text"])
            if label in ("command_execution", "file_change", "mcp_tool_call", "web_search",
                         "agent_message", "reasoning", "todo_list", "error", "warning",
                         "hook_prompt", "tool_call", "function_call_output"):
                self.counts[label] += 1
            else:
                self.counts["unknown"] += 1
        else:
            self.counts["unknown"] += 1

    def stats(self):
        return {"thread_hash": self.thread, "counts": dict(self.counts), "usage": self.usage}

    def finish(self, message):
        require(self.state == "completed", "turn did not complete")
        require(self.final_hash == _hash(message), "final event and output file disagree")
        return self.stats()


def environment(*, for_check=False):
    keys = {"HOME", "PATH", "USER", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TZ",
            "XDG_CONFIG_HOME", "XDG_DATA_HOME", "CODEX_HOME"}
    if for_check:
        keys.update(("VIRTUAL_ENV", "JAVA_HOME", "GOPATH", "RUSTUP_HOME", "CARGO_HOME"))
    return {k: os.environ[k] for k in keys if k in os.environ}


def _last(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= 262144,
                    "missing or oversized final answer")
            return stream.read(262145).decode()
    except (OSError, UnicodeError) as exc:
        raise Problem("missing or unreadable final answer") from exc


class Codex:
    def __init__(self):
        binary = shutil.which("codex")
        require(binary, "codex not in PATH")
        self.binary = str(Path(binary).resolve())

    def identity(self, repo):
        path = Path(self.binary)
        package = Path(__file__).resolve().parent
        require(not package.is_relative_to(repo), "the harness must be outside the target")
        require(not path.is_relative_to(repo), "Codex executable must be outside the target")
        info = path.stat()
        # Include configuration identity, not the contents of the user's credentials.
        home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve()
        require(not home.is_relative_to(repo), "CODEX_HOME must be outside the target")
        configs = {}
        for name in ("config.toml", "AGENTS.md", "AGENTS.override.md", "hooks.json"):
            path = home / name
            if path.is_file():
                details = path.stat()
                configs[name] = (details.st_dev, details.st_ino, details.st_size, details.st_ctime_ns)
        implementation = {p.relative_to(package.parent).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in [package.parent / "sol", *package.rglob("*.py")]}
        return digest([self.binary, info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns,
                       environment(for_check=True), str(home), configs,
                       OVERRIDES, schema(), implementation])

    def session(self, repo, stage, spec, folder, prompt, register, stop, progress):
        (folder / "schema.json").write_bytes(as_bytes(schema()))
        events = Events()

        def read(raw):
            events.line(raw)
            progress(events.stats())

        stats = execute(session_command(self.binary, repo, stage, folder), repo, environment(),
                        timeout=spec["limits"]["session_seconds"], register=register,
                        data=prompt.encode(), on_line=read, stop=stop)
        result = {"process": stats, **events.stats()}
        if stats["reason"] or stats["exit"] != 0:
            return dict(result, outcome="failed", reason=stats["reason"] or "codex_exit")
        try:
            message = _last(folder / "answer.json")
            events.finish(message)
            report = response(decode(message), spec, stage["phase"])
        except Problem as exc:
            return dict(result, outcome="failed", reason=str(exc))
        return dict(result, outcome=report["outcome"], report=report)

    def check(self, repo, check, register, stop):
        stats = execute(check_command(self.binary, check), repo, environment(for_check=True),
                        timeout=check["timeout"], register=register, stop=stop, expect=check["expect"])
        if stats["reason"] or not 0 <= stats["exit"] < 125 or stats["exit"] == 71:
            return {"outcome": "failed", "process": stats, "reason": stats["reason"] or "check_runtime"}
        ok = stats["exit"] == 0 and stats["matched"]
        return {"outcome": "done" if ok else "changes_requested", "process": stats,
                "covers": check["covers"], "reason": "" if ok else "check_failed"}
