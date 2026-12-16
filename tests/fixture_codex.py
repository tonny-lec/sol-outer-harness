#!/usr/bin/env python3
"""Deterministic child for CLI integration tests; never contacts a provider."""
import json
import os
from pathlib import Path
import signal
import sys

args = sys.argv[1:]
base = Path(__file__).parent
mode = (base / "mode").read_text()
if args[0] == "sandbox":
    if args[args.index("--") + 1:] != ["python3", "-B", "test.py"]:
        sys.exit(126)
    print("checked")
    sys.exit(0 if Path("fixed.txt").read_text() == "修正後" else 1)

assert args[0] == "exec" and args[-1] == "-"
assert args[args.index("--model") + 1] == "gpt-6.2-sol"
assert 'model_reasoning_effort="low"' in args and "agents.enabled=false" in args
assert "--ephemeral" in args and "--json" in args
assert "UNRELATED_SERVICE_CREDENTIAL" not in os.environ
prompt = sys.stdin.read()
assignment = json.loads(prompt.split("Assignment (JSON)\n", 1)[1].splitlines()[0])
phase = assignment["phase"]
out = Path(args[args.index("--output-last-message") + 1])
assert not out.exists() and not out.is_relative_to(Path.cwd())
thread = "shared-by-mistake" if mode == "same-thread" else str(os.getpid())
print(json.dumps({"type": "thread.started", "thread_id": thread}))
print(json.dumps({"type": "turn.started"}), flush=True)
print("EXCLUDE-THIS-DIAGNOSTIC", file=sys.stderr)
if mode in ("hang", "hang-after-write"):
    if mode == "hang-after-write":
        Path("partial.txt").write_text("work in progress")
    (base / "launched").write_text(str(os.getpid()))
    signal.pause()
if mode == "corrupt":
    print("EXCLUDE-THIS-BAD-EVENT")
    sys.exit(0)
if phase == "implementation":
    (Path.cwd() / "fixed.txt").write_text("修正後")
    assert args[args.index("--sandbox") + 1] == "workspace-write"
else:
    assert args[args.index("--sandbox") + 1] == "read-only"
    if phase in ("verification", "review"):
        assert "WRITER-VERDICT" not in prompt
        assert not (out.parent / "records.jsonl").exists()
report = {"outcome": "done", "summary": "WRITER-VERDICT" if phase == "implementation" else "observed",
          "records": [{"kind": "finding", "source": "fixed.txt", "text": "recorded"}],
          "artifacts": ["fixed.txt"] if phase == "implementation" else [],
          "evidence": [{"requirement": "R1", "observation": "verified", "source": "fixed.txt"}]}
if mode == "long":
    data = out.parent / "records.jsonl"
    if data.exists():
        assert str(data) in prompt
        assert any(json.loads(line)["kind"] == "finding" for line in data.read_text().splitlines())
    report["records"].append({"kind": "finding", "text": "観測" * 380, "source": "fixture"})
answer = json.dumps(report)
out.write_text(answer)
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": answer}}))
if mode != "partial":
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}}))
if mode == "badexit":
    sys.exit(1)
