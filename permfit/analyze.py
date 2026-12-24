"""Compare the allow rules with what the agent did, and suggest a tighter set."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .doors import open_doors, too_broad
from .history import History
from .narrow import pattern_for
from .redact import has_secret
from .rules import (
    Call,
    Policy,
    Rule,
    covers,
    full_path,
    is_dead,
    is_read_only,
    parse,
    rule_matches,
    segment_matches,
)
from .settings import SettingsFile, policy
from .shell import Segment, split

MIN_SESSIONS = 5
MIN_DAYS = 7.0

KEEP, REMOVE, NARROW, REVIEW = "keep", "remove", "narrow", "review"


@dataclass
class Finding:
    rule: Rule
    action: str
    reason: str  # short code: used, unused, broad, secret, dead, duplicate, thin
    note: str = ""
    uses: int = 0
    replace: list[Rule] = field(default_factory=list)
    uncovered: int = 0  # past uses that would ask again


@dataclass
class FilePlan:
    file: SettingsFile
    findings: list[Finding]
    thin: bool

    @property
    def old(self) -> list[Rule]:
        return [f.rule for f in self.findings]

    @property
    def new(self) -> list[Rule]:
        out: list[Rule] = []
        for f in self.findings:
            out += f.replace if f.action == NARROW else [f.rule] if f.action in (KEEP, REVIEW) else []
        return out

    @property
    def changed(self) -> bool:
        return any(f.action in (REMOVE, NARROW) for f in self.findings)


@dataclass
class Holdout:
    """What the tighter rules cost on sessions they were not built from."""

    learned: int
    tested: int
    calls: int
    approved_before: int
    approved_after: int

    @property
    def extra_prompts(self) -> int:
        return self.approved_before - self.approved_after


@dataclass
class Report:
    root: str
    files: list[SettingsFile]
    plans: list[FilePlan]
    history: History
    doors_before: dict[str, str]
    doors_after: dict[str, str]
    holdout: Holdout | None
    notes: list[str]

    def count(self, reason: str) -> int:
        return sum(f.reason == reason for p in self.plans for f in p.findings)


class NotTighter(AssertionError):
    """The suggested rules could allow something the old ones did not."""


def check_not_looser(old: list[Rule], new: list[Rule]) -> None:
    """Raise unless every new rule is covered by one old rule. No exceptions."""
    for rule in new:
        if not any(covers(o, rule) for o in old):
            raise NotTighter(f"{rule.raw} is not covered by any existing rule")


@dataclass
class _Usage:
    """Everything one settings file is judged by."""

    segments: dict[str, tuple[Segment, int]]
    others: list[Call]


def _usage(history: History) -> _Usage:
    counts: Counter[str] = Counter()
    first: dict[str, Segment] = {}
    others = []
    for call in history.calls:
        if call.refused:  # a call you said no to is not a reason to keep a rule
            continue
        if call.tool != "Bash":
            others.append(call)
            continue
        for seg in split(str(call.input.get("command", ""))):
            counts[seg.text] += 1
            if seg.text not in first or (first[seg.text].dynamic and not seg.dynamic):
                first[seg.text] = seg
    return _Usage({t: (s, counts[t]) for t, s in first.items()}, others)


def _narrow_bash(rule: Rule, used: list[tuple[Segment, int]], kept: list[Rule]) -> tuple[list[Rule], int]:
    found: list[Rule] = []
    left = 0
    for seg, uses in sorted(used, key=lambda u: -u[1]):
        if is_read_only(seg) or any(segment_matches(r, seg) for r in kept + found):
            continue
        pattern = pattern_for(seg, uses)
        candidate = parse(f"Bash({pattern})", rule.base, rule.cwd) if pattern else None
        if candidate is None or candidate.raw == rule.raw or not covers(rule, candidate) or too_broad(candidate, rule.cwd):
            left += uses
            continue
        found.append(candidate)
    # "npm run test *" makes a later "npm run test" unnecessary, and so on.
    return [r for r in found if not any(o is not r and covers(o, r) for o in found)], left


def _narrow_other(rule: Rule, used: list[Call]) -> list[Rule] | None:
    def make(raw: str) -> Rule:
        made = parse(raw, rule.base, rule.cwd)
        assert made
        return made

    if rule.tool.startswith("mcp__"):
        return [make(t) for t in sorted({c.tool for c in used})]
    if rule.tool in ("Edit", "Write", "NotebookEdit") and rule.spec in (None, ""):
        if all(full_path(c).startswith(c.cwd.rstrip("/") + "/") for c in used):
            return [make(f"{rule.tool}(*)")]
        return None
    if rule.tool == "WebFetch" and rule.spec == "domain:*":
        hosts = {urlsplit(str(c.input.get("url", ""))).hostname for c in used}
        return [make(f"WebFetch(domain:{h})") for h in sorted(h for h in hosts if h)]
    return None


def _judge(rule: Rule, usage: _Usage, thin: bool, kept: list[Rule]) -> Finding:
    dead = is_dead(rule)
    if dead:
        return Finding(rule, REMOVE, "dead", dead)
    if rule.is_bash:
        used = [(s, n) for s, n in usage.segments.values() if segment_matches(rule, s)]
        uses = sum(n for _, n in used)
    else:
        calls = [c for c in usage.others if rule_matches(rule, c, lenient=True)]
        uses = len(calls)
    if has_secret(rule.raw):
        return Finding(rule, REMOVE, "secret", "holds a secret in plain text; replace that secret, since it has been on disk", uses)
    broad = too_broad(rule, rule.cwd)
    if thin:
        if broad:
            return Finding(rule, REVIEW, "thin", f"{broad}; not enough history yet to narrow it", uses)
        return Finding(rule, KEEP, "used" if uses else "thin", "" if uses else "no use seen, but there is too little history to say", uses)
    if not uses:
        return Finding(rule, REMOVE, "unused", "no session used it" + (f"; it {broad}" if broad else ""))
    if not broad:
        return Finding(rule, KEEP, "used", "", uses)
    if rule.is_bash:
        replace, left = _narrow_bash(rule, used, kept)
        return Finding(rule, NARROW, "broad", broad, uses, replace, left)
    if rule.tool == "Read" and rule.spec in (None, "") and all(full_path(c).startswith(c.cwd.rstrip("/") + "/") for c in calls):
        return Finding(rule, REMOVE, "broad", f"{broad}; every file read was inside the project, which needs no rule", uses)
    other = _narrow_other(rule, calls)
    if other is None:
        why = "; narrowing it would open the sandbox to those sites, so decide by hand" if rule.tool == "WebFetch" else "; it was used outside the project, so decide by hand"
        return Finding(rule, REVIEW, "broad", broad + why, uses)
    return Finding(rule, NARROW, "broad", broad, uses, other)


def _drop_duplicates(plans: list[FilePlan]) -> None:
    """Remove a rule when another rule that stays already covers it."""

    def cover(plan: FilePlan, finding: Finding, rule: Rule) -> Rule | None:
        for other_plan in plans:
            # Lean only on rules that apply wherever this one does. A shared rule
            # must not depend on a file teammates lack, nor a user rule on one project.
            if other_plan is not plan and plan.file.scope != "local":
                continue
            for other in other_plan.findings:
                if other is finding or other.action not in (KEEP, NARROW):
                    continue
                for candidate in other.replace if other.action == NARROW else [other.rule]:
                    if covers(candidate, rule):
                        return candidate
        return None

    # One at a time, last first, so that two equal rules never remove each other.
    for plan in reversed(plans):
        for finding in reversed(plan.findings):
            if finding.action == NARROW:
                finding.replace = [r for r in finding.replace if not cover(plan, finding, r)]
            elif finding.action == KEEP and (by := cover(plan, finding, finding.rule)):
                finding.action, finding.reason, finding.note = REMOVE, "duplicate", f"already covered by {by.raw}"


def make_plans(files: list[SettingsFile], history: History, root: str, min_sessions: int, min_days: float) -> list[FilePlan]:
    local = history.within(root)
    usage = {"user": _usage(history), "here": _usage(local)}
    plans = []
    for file in files:
        user = file.scope == "user"
        evidence = history if user else local
        thin = len(evidence.sessions) < min_sessions or evidence.days < min_days
        use = usage["user" if user else "here"]
        rules = file.rules()
        kept = [r for r in rules if not is_dead(r) and not has_secret(r.raw) and not too_broad(r, r.cwd)]
        findings = []
        for rule in rules:
            findings.append(_judge(rule, use, thin, kept))
            kept += findings[-1].replace
        plans.append(FilePlan(file, findings, thin))
    _drop_duplicates(plans)
    for plan in plans:
        check_not_looser(plan.old, plan.new)
    return plans


def _holdout(files: list[SettingsFile], history: History, root: str, min_sessions: int, min_days: float) -> Holdout | None:
    """Build rules from the older 70% of sessions, then count prompts on the rest."""
    here = history.within(root)
    sessions = here.sessions
    cut = int(len(sessions) * 0.7)
    if cut < min_sessions or len(sessions) - cut < 2:
        return None
    newest = set(sessions[cut:])
    start = min(c.time for c in here.calls if c.session in newest)
    past = History([c for c in history.calls if c.time < start and c.session not in newest])
    plans = make_plans(files, past, root, min_sessions, min_days)
    if any(p.thin for p in plans):
        return None
    before, after = policy(files), policy(files, {p.file.path: p.new for p in plans})
    tests = [c for c in here.calls if c.session in newest and not c.refused]
    return Holdout(cut, len(newest), len(tests), sum(before.approves(c) for c in tests), sum(after.approves(c) for c in tests))


def _notes(files: list[SettingsFile], history: History, plans: list[FilePlan]) -> list[str]:
    notes = []
    for f in files:
        if f.mode == "bypassPermissions":
            notes.append(f"{f.path.name} sets defaultMode to bypassPermissions: Claude Code then skips prompts, so no allow list protects you.")
    if not history.calls:
        notes.append("No session history was found, so only secrets, rules that never match and duplicates were checked.")
    elif any(p.thin for p in plans):
        notes.append("There is too little history to call a rule unused. Run PermFit again after more sessions.")
    if history.skipped_lines:
        notes.append(f"{history.skipped_lines} history lines could not be read and were skipped.")
    return notes


def analyze(files: list[SettingsFile], history: History, root: Path | str, min_sessions: int = MIN_SESSIONS, min_days: float = MIN_DAYS) -> Report:
    root = str(root)
    plans = make_plans(files, history, root, min_sessions, min_days)
    before: Policy = policy(files)
    after: Policy = policy(files, {p.file.path: p.new for p in plans})
    return Report(
        root,
        files,
        plans,
        history,
        open_doors(before, root),
        open_doors(after, root),
        _holdout(files, history, root, min_sessions, min_days),
        _notes(files, history, plans),
    )
