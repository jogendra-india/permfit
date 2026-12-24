"""A made-up project with made-up sessions, for `permfit demo` and the tests.

Nothing here was recorded from a real person or project. The files are written in
the same shape Claude Code uses, so the demo runs the normal code path.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT = "acme-notes"
FAKE_TOKEN = "ghp_" + "MadeUpForTheDemo0NotARealToken00000"[:36]

USER_RULES = ["Bash(git status)", "Bash(jq *)", "WebFetch(domain:docs.python.org)", "Bash(brew install *)"]
SHARED_RULES = ["Bash(npm run test *)", "Bash(npm run lint *)", "Bash(npm run test --watch)"]
LOCAL_RULES = [
    "Bash(python3 *)",
    "Bash(git *)",
    "Bash(npm *)",
    "Bash(curl *)",
    "Bash(docker *)",
    "Bash(rm *)",
    "Bash(ssh *)",
    "Bash(gh pr view *)",
    "Bash(npx playwright test *)",
    "Bash(make deploy *)",
    f'Bash(curl -H "Authorization: Bearer {FAKE_TOKEN}" https://api.example.com/notes)',
    "Bash(sqlite3 dev.db .tables)",
    "Bash(chmod +x scripts/old-release.sh)",
    "Bash(npm run build:legacy *)",
    "Write(docs/**)",
    "Edit",
    "WebFetch(domain:*)",
    "mcp__tracker",
    "mcp__browser__*",
]

# One made-up working day per line; each item is a call.
_COMMON = ["npm run test -- --silent", "git status", "git diff --stat", "Edit src/notes.ts", "git add -A", 'git commit -m "Update notes"']
_DAYS: list[list[str]] = [
    ["npm install", "npm run build", "python3 scripts/seed.py --small", "Edit README.md"],
    ["docker compose up -d", "docker compose logs web", "git push origin main", "Web https://nodejs.org/api/fs.html"],
    ["python3 scripts/seed.py", "npm run lint", "mcp__tracker__get_issue", "gh pr view 12"],
    ["git log --oneline -5", "jq .version package.json", "npm run build", "curl http://localhost:3000/health"],
    ["python3 -m pytest tests/api -q", "git checkout -b fix-tags", "git push origin main", "Web https://docs.python.org/3/"],
    ["docker compose ps", "npm run test -- tags", "mcp__tracker__add_comment", "Edit docs/usage.md"],
    ["curl http://localhost:3000/health", "npm install", "npx playwright test", "git stash"],
    ["python3 -m pytest tests -q", "gh pr view 14", "rm -r dist", "npm run build", "REFUSED ssh staging.example.com"],
    ["python3 scripts/seed.py --large", "git pull --rebase", "rm -r dist", "Web https://nodejs.org/api/path.html"],
    ["npm run lint", "docker compose up -d", "git switch main", "mcp__tracker__get_issue"],
    ["npm run test -- search", "python3 -m pytest tests -q", "jq .scripts package.json", "git merge fix-tags"],
    ["npm run build", "git push origin main", "curl http://localhost:3000/health", "gh pr view 15"],
    ["python3 scripts/export.py", "npm run lint", "Edit src/search.ts", "docker compose logs web"],
    ["npm install zod", "npm run test -- export", "git push origin main", "git show HEAD"],
]
_START = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)


def _call(text: str, root: Path) -> tuple[str, dict]:
    kind, _, rest = text.partition(" ")
    if kind == "Edit":
        return "Edit", {"file_path": str(root / rest), "old_string": "a", "new_string": "b"}
    if kind == "Web":
        return "WebFetch", {"url": rest, "prompt": "Summarise"}
    if kind.startswith("mcp__"):
        return kind, {"id": 7}
    return "Bash", {"command": text, "description": "made-up demo call"}


def write_sessions(config: Path, root: Path, days: list[list[str]], start: datetime = _START) -> None:
    """Write one session file per entry in ``days``."""
    folder = config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(root))
    folder.mkdir(parents=True, exist_ok=True)
    for number, day in enumerate(days):
        session = f"00000000-0000-4000-8000-{number:012d}"
        lines = []
        for step, text in enumerate(day):
            refused = text.startswith("REFUSED ")
            name, data = _call(text.removeprefix("REFUSED "), root)
            stamp = (start + timedelta(days=number * 2, minutes=step * 4)).isoformat().replace("+00:00", "Z")
            use = f"toolu_demo_{number:04d}_{step:04d}"
            shared = {"cwd": str(root), "sessionId": session, "timestamp": stamp, "version": "demo", "isSidechain": False}
            lines.append({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": use, "name": name, "input": data}]}, **shared})
            result = {"type": "tool_result", "tool_use_id": use, "content": "ok", "is_error": refused}
            entry = {"type": "user", "message": {"role": "user", "content": [result]}, **shared}
            if refused:
                entry["toolDenialKind"] = "user-rejected"
            lines.append(entry)
        (folder / f"{session}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in lines), encoding="utf-8")


def _settings(path: Path, allow: list[str], **more: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"permissions": {"allow": allow, **more}}, indent=2) + "\n", encoding="utf-8")


def build(folder: Path) -> tuple[Path, Path]:
    """Create the sample under ``folder``. Returns (project root, config dir)."""
    root, config = folder / PROJECT, folder / "home" / ".claude"
    (root / ".git").mkdir(parents=True, exist_ok=True)
    _settings(config / "settings.json", USER_RULES)
    _settings(root / ".claude" / "settings.json", SHARED_RULES, deny=["Read(.env)"])
    _settings(root / ".claude" / "settings.local.json", LOCAL_RULES)
    write_sessions(config, root, [_COMMON + day for day in _DAYS])
    return root, config
