"""Find, read and safely rewrite Claude Code settings files."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .rules import Policy, Rule, parse


class SettingsError(Exception):
    """A settings file that PermFit will not touch."""


@dataclass
class SettingsFile:
    path: Path
    scope: str  # "user", "project" (shared) or "local"
    base: str
    cwd: str
    data: dict = field(default_factory=dict)
    digest: str = ""

    def rules(self, kind: str = "allow") -> list[Rule]:
        listed = self.data.get("permissions", {}).get(kind, [])
        parsed = (parse(r, self.base, self.cwd) for r in listed if isinstance(r, str))
        return [r for r in parsed if r]

    @property
    def mode(self) -> str:
        return str(self.data.get("permissions", {}).get("defaultMode", ""))


def claude_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def project_root(start: Path) -> Path:
    """The git root above ``start``, or ``start`` itself."""
    start = start.resolve()
    for folder in (start, *start.parents):
        if (folder / ".git").exists():
            return folder
    return start


def _load(path: Path) -> tuple[dict, str]:
    raw = path.read_bytes()
    try:
        data = json.loads(raw)
    except ValueError as error:
        raise SettingsError(f"{path} is not valid JSON: {error}") from None
    permissions = data.get("permissions", {}) if isinstance(data, dict) else None
    if not isinstance(permissions, dict) or not all(isinstance(permissions.get(k, []), list) for k in ("allow", "ask", "deny")):
        raise SettingsError(f"{path} does not have the expected shape")
    return data, hashlib.sha256(raw).hexdigest()


def discover(root: Path, config: Path) -> list[SettingsFile]:
    wanted = [
        ("user", config / "settings.json", str(config)),
        ("project", root / ".claude" / "settings.json", str(root)),
        ("local", root / ".claude" / "settings.local.json", str(root)),
    ]
    found, seen = [], set()
    for scope, path, base in wanted:
        if path.is_file() and path.resolve() not in seen:
            seen.add(path.resolve())
            data, digest = _load(path)
            found.append(SettingsFile(path, scope, base, str(root), data, digest))
    return found


def policy(files: list[SettingsFile], allow: dict[Path, list[Rule]] | None = None) -> Policy:
    """Merge every file into one policy, optionally with replaced allow lists."""
    allow = allow or {}
    return Policy(
        allow=[r for f in files for r in allow.get(f.path, f.rules())],
        ask=[r for f in files for r in f.rules("ask")],
        deny=[r for f in files for r in f.rules("deny")],
    )


# -- writing -----------------------------------------------------------------


def backup_dir() -> Path:
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(state) / "permfit" / "backups"


def _write(path: Path, content: bytes) -> None:
    """Replace ``path`` in one step and keep its file mode. Follows symlinks."""
    path = path.resolve()
    mode = path.stat().st_mode & 0o777
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".permfit-")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def write_allow(file: SettingsFile, allow: list[str]) -> Path:
    """Back up ``file``, then replace only its allow list. Returns the backup."""
    old = file.path.read_bytes()
    if hashlib.sha256(old).hexdigest() != file.digest:
        raise SettingsError(f"{file.path} changed while PermFit was running; nothing was written")
    data = json.loads(old)
    data["permissions"]["allow"] = allow
    new = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()

    # Backups may hold the secrets PermFit just removed: keep them out of the
    # repository and readable only by their owner.
    folder = backup_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    backup = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{hashlib.sha256(str(file.path.resolve()).encode()).hexdigest()[:8]}-{time.time_ns() % 10**6}.json"
    record = {"path": str(file.path.resolve()), "written": hashlib.sha256(new).hexdigest(), "content": old.decode()}
    with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        json.dump(record, out)
    _write(file.path, new)
    return backup


def undo(paths: list[Path]) -> list[tuple[Path, str]]:
    """Restore the newest backup of each path. Returns (path, what happened)."""
    results = []
    records = [(p, json.loads(p.read_text(encoding="utf-8"))) for p in sorted(backup_dir().glob("*.json"), reverse=True)]
    for path in paths:
        target = str(path.resolve())
        match = next(((p, r) for p, r in records if r.get("path") == target), None)
        if not match:
            continue
        backup, record = match
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != record["written"]:
            results.append((path, f"changed since PermFit wrote it, so it was left alone (backup: {backup})"))
            continue
        _write(path, record["content"].encode())
        backup.unlink()
        results.append((path, "restored"))
    return results
