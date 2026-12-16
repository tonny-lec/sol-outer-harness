"""Pin a small explicit source set. Never copy the checkout or arbitrary dotfiles."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat

from solharness.common import require

INDEX = "distribution/files.txt"
SKILL = "parent/.agents/skills/sol-parent"
REQUIRED = {INDEX, "sol", "install.py", "solharness/cli.py", "parent/examples/review.json",
            "tests/verify_sources.py",
            SKILL + "/SKILL.md", SKILL + "/agents/openai.yaml",
            *(SKILL + "/references/" + name + ".md" for name in ("jobs", "decisions", "finish"))}


def is_id(name):
    return bool(re.fullmatch("[a-f0-9]{64}", name))


def read_file(path, limit):
    require(path.resolve() == path, "配布物にシンボリックリンクがあります")
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= limit,
            "配布ファイルの種類またはサイズが不正です")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as f:
        require(os.path.samestat(info, os.fstat(f.fileno())), "読取中にファイルが変わりました")
        body = f.read(limit + 1)
        require(len(body) == info.st_size and os.fstat(f.fileno()).st_ctime_ns == info.st_ctime_ns,
                "読取中にファイルが変わりました")
    return (bool(info.st_mode & stat.S_IXUSR), body)


def fingerprint(files):
    """Git tracks the executable bit, not the checkout's user/group umask."""
    sha = hashlib.sha256()
    for name in sorted(files, key=Path):
        executable, body = files[name]
        for part in (name.encode(), str(0o111 if executable else 0).encode(), body):
            sha.update(len(part).to_bytes(8, "big"))
            sha.update(part)
    return sha.hexdigest()


def _paths(data):
    names = data.decode("ascii").splitlines()
    require(0 < len(names) <= 2048 and sorted(set(names)) == names and REQUIRED.issubset(names),
            "distribution/files.txt の欠落、重複または順序を確認してください")
    for name in names:
        path = Path(name)
        require(path.parts and len(name) < 512 and path.as_posix() == name and
                all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*|\.agents", p) for p in path.parts)
                and (name in ("sol", "install.py", "AGENTS.md", INDEX)
                     or (path.parts[0] in ("docs", "examples", "parent", "solharness", "tests", "distribution")
                         and path.suffix in (".md", ".json", ".py", ".yaml"))), "配布対象外のパスです")
    return names


@dataclass(frozen=True)
class Payload:
    files: dict
    version: str

    @classmethod
    def read(cls, root, *, installed=False):
        index = read_file(root / INDEX, 131072)
        files = {}
        size = 0
        for name in _paths(index[1]):
            entry = index if name == INDEX else read_file(root / name, 4 * 1024 * 1024)
            size += len(entry[1])
            require(size <= 32 * 1024 * 1024, "配布物のサイズが上限を超えました")
            files[name] = entry
        require(files["sol"][0], "sol に実行権限がありません。Git の実行ビットを確認してください")
        version = fingerprint(files)
        if installed:
            require(version == root.name, "導入済みの版に変更があります。内容を退避して確認してください")
            _exact_tree(root, files)
        return cls(files, version)

    def write(self, root):
        root.mkdir(mode=0o700)
        for name, (executable, body) in self.files.items():
            path = root / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(body)
            path.chmod(0o700 if executable else 0o600)


def _exact_tree(root, files):
    """Protect edits, additions (including empty directories) and replacements on uninstall."""
    expected = {root / name for name in files}
    dirs = {parent for item in expected for parent in item.parents if parent.is_relative_to(root)}
    for directory in dirs:
        info = directory.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                and not info.st_mode & 0o077, "導入済みディレクトリの状態が変わりました")
        for item in directory.iterdir():
            require(item in expected or item in dirs, "配布外のファイルがあります。内容を退避してください")
            if item in expected:
                meta = item.lstat()
                require(meta.st_uid == os.getuid() and not meta.st_mode & 0o077,
                        "導入済みファイルの所有者または権限が変わりました")
