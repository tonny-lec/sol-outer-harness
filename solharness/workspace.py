"""Observe the target Git tree without checking out, staging or cleaning anything."""
import contextlib
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import time

from .common import Problem, digest, relative, require, text

ROOT_GUIDANCE = ("AGENTS.md", "AGENTS.override.md", ".codex/config.toml", ".codex/hooks.json")


def default_home():
    return os.environ.get("SOL_HOME") or str(
        Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "sol-outer")


def check_home(path):
    """Apply the store's safety checks without provisioning a directory or database."""
    home = Path(path).expanduser().resolve()
    for ancestor in (home, *home.parents):
        require(not os.path.lexists(ancestor / ".git") and ancestor.name.casefold() != ".git",
                "state must be outside Git repositories")
    if not home.exists():
        return home
    info = home.stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "use a private state directory (0700)")
    for suffix in ("", "-journal", "-wal", "-shm"):
        db = home / ("work.sqlite3" + suffix)
        if os.path.lexists(db):
            st = db.lstat()
            require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid(),
                    "unsafe state file")
    return home


def private_home(path):
    home = check_home(path)
    if not home.exists():
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        return check_home(home)
    return home


def _git(root, *args, allow=()):
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR", "XDG_CONFIG_HOME")
           if k in os.environ}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    try:
        p = subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=30,
                           stdin=subprocess.DEVNULL, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Problem("cannot inspect Git workspace") from exc
    require(p.returncode == 0 or p.returncode in allow, "cannot inspect Git workspace")
    return p.stdout


def repo_root(path):
    root = Path(path).expanduser().resolve()
    require(root.is_dir(), "workspace missing")
    top = _git(root, "rev-parse", "--show-toplevel").removesuffix(b"\n")
    require(root == Path(os.fsdecode(top)).resolve(), "specify the Git workspace root")
    text(str(root), 4096)
    return root


@contextlib.contextmanager
def _parent(root, name):
    parts = name.split("/")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for directory in parts[:-1]:
            nxt = os.open(directory, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        yield fd, parts[-1]
    finally:
        os.close(fd)


def _read(root, name, deadline, *, collect=False, limit=262144):
    """Never follow an intermediate or final symlink when reading file contents."""
    with _parent(root, name) as (parent, leaf):
        st = os.stat(leaf, dir_fd=parent, follow_symlinks=False)
        if stat.S_ISLNK(st.st_mode):
            require(not collect, "symbolic links cannot be exported")
            target = os.fsencode(os.readlink(leaf, dir_fd=parent))
            return ["link", hashlib.sha256(target).hexdigest()], None
        require(stat.S_ISREG(st.st_mode), "unsupported file in workspace")
        if collect:
            require(st.st_nlink == 1 and st.st_size <= limit, "unsafe or large artifact")
        sha, data = hashlib.sha256(), bytearray()
        fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            require(os.path.samestat(st, os.fstat(fd)), "workspace changed during inspection")
            while chunk := stream.read(1024 * 1024):
                require(time.monotonic() < deadline, "workspace scan timed out")
                sha.update(chunk)
                if collect:
                    require(len(data) + len(chunk) <= limit, "artifact too large")
                    data.extend(chunk)
            end = os.fstat(fd)
            require(st.st_ctime_ns == end.st_ctime_ns and st.st_size == end.st_size,
                    "file changed during inspection")
        return [stat.S_IMODE(st.st_mode), sha.hexdigest()], data


@dataclass(frozen=True)
class Snapshot:
    id: str
    git: str
    files: dict
    guidance: str


def _within(path, prefixes):
    return any(path == prefix or path.startswith(prefix + "/") for prefix in prefixes)


def observe(job, *, pending=False):
    control = job["control"] if pending else None
    spec = control["spec"] if control and control["kind"] == "revise" else job["spec"]
    return capture(job["repo"], protected=spec["protected"])


def capture(path, *, protected=(), _depth=0, _deadline=None, _include_ignored=False):
    require(_depth <= 8, "nested submodule depth exceeded")
    deadline = _deadline or time.monotonic() + 120
    root = repo_root(path)
    index = _git(root, "ls-files", "--stage", "-z")
    tracked = {}
    for entry in index.split(b"\0"):
        if entry:
            header, name = entry.split(b"\t", 1)
            mode, _, stage = header.split()
            require(stage == b"0", "resolve unmerged index entries before delegation")
            tracked[name] = mode
    excludes = [] if _include_ignored else ["--exclude-standard"]
    others = _git(root, "ls-files", "--others", *excludes, "-z")
    names = set(tracked).union(filter(None, others.split(b"\0")))
    if protected:
        # Include files hidden by .gitignore or the developer's global excludes.
        # Use literal paths, even if a name begins with a colon or contains a glob.
        extra = _git(root, "--literal-pathspecs", "ls-files", "--others", "-z", "--", *protected)
        names.update(filter(None, extra.split(b"\0")))
    # A project may intentionally ignore its local developer instructions.
    names.update(os.fsencode(name) for name in ROOT_GUIDANCE if os.path.lexists(root / name))
    files, child_git, guidance = {}, {}, {}
    try:
        for raw in sorted(names):
            require(time.monotonic() < deadline, "workspace scan timed out")
            require(not raw.endswith(b"/"), "untracked nested repository needs a separate workspace")
            name = relative(raw.decode("utf-8"))
            try:
                if tracked.get(raw) == b"160000":
                    child = root / name
                    require(child.resolve() == child, "unsafe submodule path")
                    if (child / ".git").exists():
                        nested = capture(child, _depth=_depth + 1, _deadline=deadline,
                                         _include_ignored=_include_ignored or _within(name, protected))
                        files[name] = ["gitlink", nested.id]
                        child_git[name] = nested.git
                        guidance[name] = nested.guidance
                    else:
                        require(not child.exists() or (child.is_dir() and not any(child.iterdir())),
                                "uninitialized submodule contains unobserved files")
                        files[name] = ["gitlink", "uninitialized"]
                else:
                    files[name], _ = _read(root, name, deadline)
            except FileNotFoundError:
                require(raw in tracked, "workspace changed during inspection")
                files[name] = ["deleted", None]
            if any(part.casefold() in (".agents", ".codex", "agents.md", "agents.override.md")
                   for part in name.split("/")):
                guidance[name] = files[name]
    except (OSError, UnicodeError) as exc:
        raise Problem("unreadable file or unsafe workspace path") from exc

    head = _git(root, "rev-parse", "--verify", "-q", "HEAD", allow=(1,))
    branch = _git(root, "symbolic-ref", "-q", "HEAD", allow=(1,))
    identity = root.stat()
    git = digest([identity.st_dev, identity.st_ino, hashlib.sha256(index).hexdigest(),
                  head.hex(), branch.hex(), _git(root, "rev-parse", "--absolute-git-dir").hex()])
    if child_git:
        git = digest([git, child_git])
    return Snapshot(digest([git, files]), git, files, digest(guidance))


def delta(before, after, *, protected=(), writes=()):
    paths = sorted(name for name in before.files.keys() | after.files.keys()
                   if before.files.get(name) != after.files.get(name))
    outside = [p for p in paths if _within(p, protected) or (writes and not _within(p, writes))]
    return {"paths": paths[:256], "count": len(paths), "git_changed": before.git != after.git,
            "guidance_changed": before.guidance != after.guidance, "outside_scope": outside[:64]}


def _public_path(path):
    relative(path)
    for part in path.casefold().split("/"):
        require(not part.startswith((".env", ".aws", ".ssh", ".gnupg", ".codex", ".netrc"))
                and not part.endswith((".pem", ".p12", ".key", ".pfx", ".kdbx"))
                and part not in ("credentials", "auth.json", "id_ed25519", "id_rsa", ".npmrc"),
                "sensitive artifact path")


def image_path(folder, index, name):
    return folder / f"image-{index}{Path(name).suffix.lower()}"


def prepare_images(repo, images, folder, snapshot):
    """Use the inspected bytes, never an agent-supplied path outside the tree."""
    hashes = {}
    for i, name in enumerate(images):
        _public_path(name)
        expected = snapshot.files.get(name)
        require(expected and type(expected[0]) is int, "image must be an observed regular file")
        try:
            meta, data = _read(repo, name, time.monotonic() + 10, collect=True, limit=8 * 1024 * 1024)
        except OSError as exc:
            raise Problem("cannot read image") from exc
        require(meta == expected, "image changed")
        suffix = Path(name).suffix.lower()
        require((suffix == ".png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
                or (suffix in (".jpg", ".jpeg") and data.startswith(b"\xff\xd8\xff"))
                or (suffix == ".webp" and data.startswith(b"RIFF") and data[8:12] == b"WEBP"),
                "image signature mismatch")
        image_path(folder, i, name).write_bytes(data)
        hashes[name] = meta[1]
    return hashes


def artifact(repo, path, expected):
    _public_path(path)
    try:
        current, data = _read(repo, path, time.monotonic() + 5, collect=True)
        require(current == expected, "artifact has changed")
        return {"path": path, "sha256": current[1], "text": text(data.decode(), 262144) if data else ""}
    except (OSError, UnicodeError) as exc:
        raise Problem("artifact unavailable or not UTF-8 text") from exc
