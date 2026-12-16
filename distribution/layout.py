"""User registration and release lifecycle. No shell startup file or Codex config edits."""
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import stat
import tempfile

from solharness.common import Problem, require, text
from solharness.workspace import check_home, default_home
from .checks import idle
from .payload import Payload, SKILL, is_id, read_file

MARK = b"sol-outer-harness user installation v1\n"


def _directory(path, *, private):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & (0o077 if private else 0o022),
            "登録先は本人所有の安全な実ディレクトリにしてください。リンクや他ユーザーの書込みを検出しました")


def _guard(home, path):
    for parent in (path, *path.parents):
        require(parent.name.casefold() != ".git" and not os.path.lexists(parent / ".git"),
                "Git リポジトリ内には導入できません")
        if parent.is_relative_to(home) and os.path.lexists(parent):
            _directory(parent, private=False)


def _inventory(root):
    _directory(root, private=True)
    require({p.name for p in root.iterdir()} == {"installation", "current", "releases"}
            and read_file(root / "installation", 256) == (False, MARK),
            "本ツールが管理していないファイルまたはディレクトリがあります")
    versions = root / "releases"
    _directory(versions, private=True)
    ids = sorted(p.name for p in versions.iterdir())
    require(ids and all(is_id(x) for x in ids), "管理外の版があります")
    current = root / "current"
    require(current.is_symlink(), "現在の版を確認できません")
    pointer = os.readlink(current)
    active = Path(pointer).name
    require(active in ids and pointer == "releases/" + active, "不正な版への参照を検出しました")
    for version in ids:
        Payload.read(versions / version, installed=True)
    return active, tuple(ids)


@dataclass(frozen=True)
class Snapshot:
    current: str | None
    releases: tuple
    missing: tuple


class Layout:
    def __init__(self):
        require("HOME" in os.environ and Path(os.environ["HOME"]).is_absolute(),
                "絶対パスの HOME が必要です")
        self.home = Path.home().resolve(strict=True)
        require(self.home != self.home.parent, "HOME を確認してください")
        self.app = self.home / ".local/share/sol-outer-harness"
        self.cli = self.home / ".local/bin/sol"
        self.skill = self.home / ".agents/skills/sol-parent"
        self.current = self.app / "current"
        self.links = {self.cli: self.current / "sol", self.skill: self.current / SKILL}
        codex = Path(os.environ.get("CODEX_HOME", self.home / ".codex"))
        location = Path(default_home()).expanduser()
        require(location.is_absolute() and codex.is_absolute(),
                "SOL_HOME、XDG_STATE_HOME、CODEX_HOME は絶対パスを指定してください")
        self.codex = codex.resolve()
        self.state = check_home(location)
        for path in (self.home, self.state, self.codex):
            require(text(str(path)).isprintable(), "パスに制御文字があります")
        for item in (self.app, self.skill, self.cli):
            require(not self.codex.is_relative_to(item), "CODEX_HOME は導入先から分離してください")
            require(not self.state.is_relative_to(item) and not item.is_relative_to(self.state),
                    "作業記録と導入先を別のディレクトリにしてください")

    def inspect(self, *, removing=False):
        for path in (self.app, *self.links):
            _guard(self.home, path.parent)
        if os.path.lexists(self.app):
            current, releases = _inventory(self.app)
        else:
            current, releases = None, ()
        missing = []
        for link, target in self.links.items():
            if not os.path.lexists(link):
                missing.append(link)
            else:
                require(current and link.is_symlink() and os.readlink(link) == str(target),
                        f"既存の {link.name} と登録先が衝突します。上書きしません")
        if not removing:
            for legacy in {self.codex, self.home / ".codex"}:
                other = legacy / "skills/sol-parent"
                require(not os.path.lexists(other) or other.parent.resolve() == self.skill.parent,
                        "Codex の別のユーザー用ディレクトリに sol-parent が存在します")
        return Snapshot(current, releases, tuple(missing))

    def path_status(self):
        found = shutil.which("sol")
        if found:
            return "ready" if Path(found).absolute() == self.cli else "shadowed"
        paths = os.get_exec_path()
        return "pending" if str(self.cli.parent) in paths else "missing"

    def _register(self, missing):
        created = []
        try:
            for link in missing:
                link.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                _guard(self.home, link.parent)
                link.symlink_to(self.links[link])
                created.append(link)
        except (OSError, ValueError, Problem, KeyboardInterrupt):
            for link in created:
                self._unlink(link)
            raise

    def _unlink(self, link):
        require(link.is_symlink() and os.readlink(link) == str(self.links[link]),
                "登録先が変更されました。停止します")
        link.unlink()

    def unchanged(self, before, *, removing=False):
        require(before == self.inspect(removing=removing), "検査中に登録が変わりました。状態を再確認してください")
        idle(self.state)

    def activate(self, before, version, staged, work):
        """Publish only checked bytes. Both entry points always follow the same 'current'."""
        self.unchanged(before)
        pointer = work / "current"
        pointer.symlink_to("releases/" + version)
        if before.current is None:
            (work / "installation").write_bytes(MARK)
            work.rename(self.app)
            try:
                self._register(before.missing)
            except (OSError, ValueError, Problem, KeyboardInterrupt):
                # Never move a modified tree into the temporary directory's cleanup.
                if _inventory(self.app) == (version, (version,)):
                    self.app.rename(work)
                raise
        else:
            self._register(before.missing)
            destination = self.app / "releases" / version
            previous = "releases/" + before.current
            added = False
            try:
                if version not in before.releases:
                    staged.rename(destination)
                    added = True
                if version != before.current:
                    require(os.readlink(self.current) == previous, "有効な版が検査中に変わりました")
                    pointer.replace(self.current)
            except (OSError, ValueError, Problem, KeyboardInterrupt):
                if os.readlink(self.current) == previous:
                    for link in before.missing:
                        self._unlink(link)
                    if added:
                        Payload.read(destination, installed=True)
                        destination.rename(staged)
                raise
        result = self.inspect()
        require(result.current == version and not result.missing, "登録の完了を確認できません")
        return result

    def remove(self, before):
        # Validate before touching either public link. Retain an interrupted removal
        # outside the live namespace until the moved contents have been rechecked.
        self.unchanged(before, removing=True)
        if not before.current:
            return
        parking = Path(tempfile.mkdtemp(prefix="sol-uninstall-", dir=self.app.parent))
        retired = parking / "retired"
        removed = []
        try:
            for link in self.links:
                if link not in before.missing:
                    self._unlink(link)
                    removed.append(link)
            self.app.rename(retired)
            require(_inventory(retired) == (before.current, before.releases),
                    "削除中に内容が変化しました。退避された版を確認してください")
        except (OSError, ValueError, Problem, KeyboardInterrupt):
            if retired.exists() and not os.path.lexists(self.app):
                retired.rename(self.app)
            if self.app.exists():
                self._register(removed)
            raise
        shutil.rmtree(retired)
        parking.rmdir()
