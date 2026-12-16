"""Validate the deliverable and name its exact revision even outside a Git checkout."""
import json
from pathlib import Path
import re
import stat
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))

from solharness.common import decode, require
from solharness.context import preflight
from solharness.parent.contract import compile_plan
from solharness.spec import normalize
from distribution.payload import INDEX, SKILL, Payload, fingerprint, read_file


def revision(files):
    return fingerprint({path.relative_to(ROOT).as_posix(): read_file(path, 4 * 1024 * 1024) for path in files})


def main():
    entry = ROOT / "sol"
    require(entry.stat().st_mode & stat.S_IXUSR, "sol must be executable")
    installer = ROOT / "install.py"
    require(installer.stat().st_mode & stat.S_IXUSR, "install.py must be executable")
    programs = [entry, installer, *ROOT.glob("distribution/*.py"),
                *ROOT.glob("solharness/**/*.py"), *ROOT.glob("tests/**/*.py")]
    examples = sorted(ROOT.glob("examples/**/*.json"))
    drafts = sorted(ROOT.glob("parent/examples/*.json"))
    guidance = [ROOT / "AGENTS.md", *sorted(ROOT.glob("parent/**/*.md"))]
    interface = ROOT / "parent/.agents/skills/sol-parent/agents/openai.yaml"
    documents = sorted(ROOT.glob("docs/**/*.md")) + guidance
    files = [*programs, *examples, *drafts, *documents, interface, ROOT / INDEX]
    payload = Payload.read(ROOT)
    require(set(payload.files) == {p.relative_to(ROOT).as_posix() for p in files},
            "distribution/files.txt and the verified sources must match")
    require(revision(files) == payload.version, "inconsistent release identity")
    skill = (ROOT / SKILL / "SKILL.md").read_text(encoding="utf-8")
    metadata = re.match(r'^---\nname: sol-parent\ndescription: ("[^\n]+")\n---\n', skill)
    require(metadata and 1 <= len(json.loads(metadata[1]).strip()) <= 1024,
            "invalid sol-parent skill metadata")
    for name in ("decisions", "finish", "jobs"):
        require(f"(references/{name}.md)" in skill, "missing skill guide")
    for path in files:
        require(path.is_file() and path.resolve() == path, "invalid source path")
    for path in programs:
        compile(path.read_bytes(), str(path), "exec")
    for path in examples:
        preflight(normalize(decode(path.read_bytes())))
    for path in drafts:
        compile_plan(decode(path.read_bytes()))
    links = 0
    for path in documents:
        source = path.read_text(encoding="utf-8")
        for target in re.findall(r"\[[^\]\n]*\]\(([^)]+)\)", source):
            if target.startswith("https://"):
                continue
            to = (path.parent / target.split("#")[0]).resolve()
            require(to in files, f"unresolved local link in {path.name}: {target}")
            links += 1
    print(json.dumps({"programs": len(programs), "examples": len(examples), "drafts": len(drafts),
                      "documents": len(documents), "local_links": links,
                      "distribution_files": len(payload.files),
                      "implementation_sha256": revision([*programs, *examples, *drafts, *guidance, interface,
                                                          ROOT / INDEX]),
                      "deliverable_sha256": payload.version}))


if __name__ == "__main__":
    main()
