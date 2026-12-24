"""Read what the agent did from Claude Code's session files.

The files are JSON lines under ``~/.claude/projects``. Their format is internal to
Claude Code and can change, so every field is treated as optional and lines that
do not look like a tool call are skipped.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .rules import Call


@dataclass
class History:
    calls: list[Call] = field(default_factory=list)
    files: int = 0
    skipped_lines: int = 0

    @property
    def sessions(self) -> list[str]:
        """Session ids, oldest first."""
        first: dict[str, float] = {}
        for c in self.calls:
            first[c.session] = min(first.get(c.session, c.time), c.time)
        return sorted(first, key=lambda s: (first[s], s))

    @property
    def days(self) -> float:
        times = [c.time for c in self.calls if c.time]
        return (max(times) - min(times)) / 86400 if times else 0.0

    def within(self, folder: str) -> History:
        folder = folder.rstrip("/")
        calls = [c for c in self.calls if c.cwd == folder or c.cwd.startswith(folder + "/")]
        return History(calls, self.files, self.skipped_lines)


def _time(value: object) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _refused(entry: dict, block: dict) -> bool:
    """True if the person (or a rule) stopped the call, so it never ran."""
    decision = entry.get("permissionDecision")
    if entry.get("toolDenialKind") or (isinstance(decision, dict) and decision.get("decision") == "reject"):
        return True
    text = block.get("content")
    if isinstance(text, list):
        text = " ".join(str(p.get("text", "")) for p in text if isinstance(p, dict))
    return bool(block.get("is_error")) and str(text).startswith(
        ("The user doesn't want to", "Permission to use", "This command requires approval", "Claude requested permissions")
    )


def _blocks(entry: object) -> Iterator[tuple[dict, dict]]:
    if not isinstance(entry, dict) or not isinstance(entry.get("message"), dict):
        return
    content = entry["message"].get("content")
    for block in content if isinstance(content, list) else ():
        if isinstance(block, dict):
            yield entry, block


def read(claude_dir: Path) -> History:
    """Load every tool call found under ``claude_dir/projects``."""
    history = History()
    calls: dict[str, Call] = {}
    refused: set[str] = set()
    root = claude_dir / "projects"
    files = sorted(Path(d) / f for d, _, names in os.walk(root) for f in names if f.endswith(".jsonl"))
    for path in files:
        history.files += 1
        with open(path, encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if '"tool_use"' not in line and '"tool_result"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    history.skipped_lines += 1
                    continue
                for record, block in _blocks(entry):
                    if block.get("type") == "tool_result":
                        if _refused(record, block):
                            refused.add(str(block.get("tool_use_id")))
                    elif block.get("type") == "tool_use" and isinstance(block.get("input"), dict):
                        # Resumed sessions repeat old lines, so the id decides.
                        key = str(block.get("id") or f"{path}:{len(calls)}")
                        calls.setdefault(
                            key,
                            Call(
                                tool=str(block.get("name", "")),
                                input=block["input"],
                                cwd=str(record.get("cwd") or ""),
                                session=str(record.get("sessionId") or path.stem),
                                time=_time(record.get("timestamp")),
                            ),
                        )
    for key, call in calls.items():
        if key in refused:
            call = Call(call.tool, call.input, call.cwd, call.session, call.time, refused=True)
        history.calls.append(call)
    history.calls.sort(key=lambda c: c.time)
    return history
