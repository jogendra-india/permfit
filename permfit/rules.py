"""Claude Code permission rules: what one matches, and whether one covers another.

The behaviour follows https://code.claude.com/docs/en/permissions and is compared
with the real program by scripts/check_against_claude_code.py. Where the two could
differ, PermFit prefers to say "this would ask".
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from .shell import Segment, split

EDIT_TOOLS = {"Edit", "Write", "NotebookEdit", "MultiEdit"}
READ_TOOLS = {"Read", "Glob", "Grep"}
# Rules of the form Tool(path) for these tools are accepted but match nothing.
PATHLESS_TOOLS = {"Write", "NotebookEdit", "MultiEdit", "Glob", "Grep"}
# A wildcard rule never approves these; an exact rule does. So an exact rule can
# allow more than the wildcard rule it came from, and PermFit never suggests one.
EXEC_WRAPPERS = {"watch", "setsid", "ionice", "flock"}
FIND_ACTIONS = {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-rm", "-fprint", "-fprint0", "-fprintf", "-fls", "-files0-from"}
MAX_COMMAND = 10_000

_RULE = re.compile(r"^([^()\s]+)(?:\((.*)\))?$", re.S)
_ANY = "\ue000"  # stands for "any text at all" when one wildcard is tested against another


@dataclass(frozen=True)
class Rule:
    raw: str
    tool: str
    spec: str | None  # None for a bare rule such as "Bash"
    base: str = ""  # directory that "/path" patterns start from
    cwd: str = ""  # directory that relative patterns start from

    @property
    def is_bash(self) -> bool:
        return self.tool == "Bash"

    @property
    def pattern(self) -> str:
        """The Bash pattern with ``:*`` written as `` *``; ``*`` for a bare rule."""
        if self.spec is None or self.spec == "":
            return "*"
        return self.spec[:-2] + " *" if self.spec.endswith(":*") else self.spec


def parse(raw: str, base: str = "", cwd: str = "") -> Rule | None:
    m = _RULE.match(raw.strip())
    return Rule(raw, m.group(1), m.group(2), base, cwd) if m else None


@dataclass(frozen=True)
class Call:
    """One tool call from a session."""

    tool: str
    input: dict = field(hash=False)
    cwd: str = ""
    session: str = ""
    time: float = 0.0
    refused: bool = False

    @property
    def path(self) -> str:
        for key in ("file_path", "notebook_path", "path"):
            if isinstance(self.input.get(key), str):
                return self.input[key]
        return ""


# -- text wildcards ----------------------------------------------------------


@lru_cache(maxsize=4096)
def _glob(pattern: str) -> re.Pattern:
    return re.compile(".*".join(re.escape(p) for p in pattern.split("*")), re.S)


def text_matches(pattern: str, text: str) -> bool:
    """Match a Bash rule pattern against one simple command."""
    if "*" not in pattern:
        return pattern == text
    if pattern.endswith(" *") and pattern.count("*") == 1 and text == pattern[:-2]:
        return True
    return _glob(pattern).fullmatch(text) is not None


def text_covers(wide: str, narrow: str) -> bool:
    """True only if every command ``narrow`` matches is also matched by ``wide``.

    Each ``*`` in ``narrow`` is replaced by a character that no pattern contains.
    ``wide`` can then match it only by placing one of its own ``*`` over it, which
    is exactly the condition for covering every possible text there.
    """
    if not text_matches(wide, narrow.replace("*", _ANY)):
        return False
    if narrow.endswith(" *") and narrow.count("*") == 1:
        return text_matches(wide, narrow[:-2])
    return True


# -- file patterns -----------------------------------------------------------


def _absolute(rule: Rule) -> str | None:
    """Turn the path pattern into an absolute glob, or None if it is unusable."""
    spec = rule.spec or ""
    home = os.path.expanduser("~")
    if spec.startswith("//"):
        return spec[1:]
    if spec.startswith("~/"):
        return home + spec[1:]
    if spec.startswith("/"):
        return rule.base.rstrip("/") + spec
    if spec.startswith("!") or not spec:
        return None
    spec = spec.removeprefix("./")
    cwd = rule.cwd.rstrip("/")
    return f"{cwd}/{spec}" if "/" in spec.rstrip("/") else f"{cwd}/**/{spec}"


@lru_cache(maxsize=4096)
def _path_regex(glob: str) -> re.Pattern:
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("/**/", i):
            out += "/(?:.*/)?"
            i += 4
        elif glob.startswith("**", i):
            out += ".*"
            i += 2
        elif glob[i] == "*":
            out += "[^/]*"
            i += 1
        elif glob[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(glob[i])
            i += 1
    return re.compile(out + "(?:/.*)?", re.S)


def _inside(path: str, folder: str) -> bool:
    return bool(folder) and (path == folder or path.startswith(folder.rstrip("/") + "/"))


def full_path(call: Call) -> str:
    path = os.path.expanduser(call.path) if call.path else call.cwd
    return os.path.normpath(os.path.join(call.cwd or "/", path))


def _protected(path: str) -> bool:
    return bool({".git", ".claude", ".vscode", ".idea", ".husky"} & set(PurePosixPath(path).parts))


# -- matching ----------------------------------------------------------------


def is_dead(rule: Rule) -> str | None:
    """Why an allow rule can never match, or None."""
    if "*" in rule.tool and not re.match(r"^mcp__[^*]+?__", rule.tool):
        return "a wildcard in the tool name is ignored in allow rules"
    if rule.tool in PATHLESS_TOOLS and rule.spec not in (None, "", "*"):
        better = "Read" if rule.tool in {"Glob", "Grep"} else "Edit"
        return f"{rule.tool}(path) rules match nothing; paths are checked against {better}(path)"
    if rule.tool.startswith("mcp__") and rule.spec is not None:
        return "an MCP allow rule with parentheses matches nothing"
    return None


def segment_matches(rule: Rule, seg: Segment) -> bool:
    """Match the command text alone. Used to decide whether a rule was used."""
    return rule.is_bash and text_matches(rule.pattern, seg.text)


def _tool_matches(rule: Rule, tool: str) -> bool:
    if rule.tool == tool:
        return True
    if rule.tool.startswith("mcp__") and tool.startswith("mcp__"):
        if "*" in rule.tool:
            return _glob(rule.tool).fullmatch(tool) is not None
        return rule.tool.count("__") == 1 and tool.startswith(rule.tool + "__")
    return False


def _host_matches(pattern: str, host: str) -> bool:
    pattern, host = pattern.lower().rstrip("."), host.lower().rstrip(".")
    if pattern == "*":
        return bool(host)
    if pattern.startswith("*."):
        rest = _path_regex_host(pattern[2:])
        return re.fullmatch(r"(?:.+)\." + rest, host) is not None
    return re.fullmatch(_path_regex_host(pattern), host) is not None


def _path_regex_host(pattern: str) -> str:
    return "[^.]*".join(re.escape(p) for p in pattern.split("*"))


def rule_matches(rule: Rule, call: Call, lenient: bool = False) -> bool:
    """Match any call except Bash. ``lenient`` counts a near miss as use."""
    if is_dead(rule):
        return False
    tool, spec = call.tool, rule.spec
    if tool in EDIT_TOOLS and rule.tool in EDIT_TOOLS:
        if spec in (None, ""):
            return rule.tool == tool and (lenient or not _protected(full_path(call)))
        if spec == "*":
            return rule.tool == tool and _inside(full_path(call), call.cwd) and (lenient or not _protected(full_path(call)))
        return rule.tool == "Edit" and _file_matches(rule, call) and (lenient or not _protected(full_path(call)))
    if tool in READ_TOOLS and rule.tool in READ_TOOLS:
        if spec in (None, ""):
            return rule.tool == tool
        if spec == "*":
            return rule.tool == tool and _inside(full_path(call), call.cwd)
        return rule.tool == "Read" and _file_matches(rule, call)
    if not _tool_matches(rule, tool):
        return False
    if spec is None:
        return True
    if tool == "WebFetch":
        if spec.startswith("domain:"):
            return _host_matches(spec[7:], urlsplit(str(call.input.get("url", ""))).hostname or "")
        return False
    if tool == "Skill":
        name = str(call.input.get("skill", ""))
        return text_matches(rule.pattern, name) or name == spec
    return lenient  # a tool PermFit has no matcher for: assume the rule is in use


def _file_matches(rule: Rule, call: Call) -> bool:
    glob = _absolute(Rule(rule.raw, rule.tool, rule.spec, rule.base, call.cwd or rule.cwd))
    return glob is not None and _path_regex(glob).fullmatch(full_path(call)) is not None


# -- would a set of rules approve a call? ------------------------------------

# Observed with scripts/check_against_claude_code.py. The real list is longer.
_READ_ONLY = set(
    ["ls", "cat", "echo", "pwd", "head", "tail", "grep", "wc", "which", "diff", "stat", "du", "cd", "true", "false", "jq", "tr", "cut", "date", "whoami", "hostname", "uname", "test", "[", "[[", "printf", "sleep", "tree", "file", "basename", "dirname", "realpath", "readlink", "df", "id", "rg", "nl", "tac", "rev", "seq", "type", "base64", "md5sum", "sha256sum", "column", "comm", "paste"]
)
_READ_ONLY_GIT = {"status", "log", "diff", "show", "blame", "rev-parse", "ls-files", "describe", "shortlog", "reflog"}
_READ_ONLY_FORMS = {("git", "branch"), ("git", "branch", "-a"), ("git", "tag"), ("git", "remote", "-v"), ("git", "stash", "list"), ("git", "worktree", "list"), ("node", "--version"), ("node", "-v"), ("python3", "--version"), ("docker", "ps"), ("docker", "images")}


def is_read_only(seg: Segment) -> bool:
    """Commands Claude Code runs without a rule. Deliberately a short list."""
    if not seg.argv or seg.dynamic:
        return False
    if any(a.startswith(("/", "~", "..")) for a in seg.argv[1:]):
        return False
    head, rest = seg.argv[0], seg.argv[1:]
    if tuple(seg.argv) in _READ_ONLY_FORMS:
        return True
    if head == "find":
        return not FIND_ACTIONS & set(rest)
    if head == "sort":
        return not any(a.startswith(("-", "*")) for a in rest)
    if head == "sed":
        return len(rest) > 1 and rest[0] == "-n" and re.fullmatch(r"\d+(,\d+)?p", rest[1]) is not None
    if head == "git":
        return bool(rest) and rest[0] in _READ_ONLY_GIT and not any(a.startswith(("--output", "--ext-diff")) for a in rest)
    return head in _READ_ONLY


def _gated(seg: Segment) -> bool:
    return seg.argv[0] in EXEC_WRAPPERS or (seg.argv[0] == "find" and bool(FIND_ACTIONS & set(seg.argv)))


def _segment_approved(rules: list[Rule], seg: Segment, call: Call) -> bool:
    for target in seg.writes:
        # Only an Edit rule with a path covers a redirect; Edit and Edit(*) do not.
        named = (r for r in rules if r.tool == "Edit" and r.spec not in (None, "", "*"))
        if target != "/dev/null" and not any(rule_matches(r, Call("Edit", {"file_path": target}, call.cwd)) for r in named):
            return False
    if is_read_only(seg):
        return True
    for rule in rules:
        if not rule.is_bash:
            continue
        if rule.pattern == "*":
            return True
        if "*" in rule.pattern:
            if not seg.dynamic and not _gated(seg) and text_matches(rule.pattern, seg.text):
                return True
        elif not seg.dynamic and seg.exact and rule.pattern == seg.text:
            return True
    return False


@dataclass
class Policy:
    """The rules in force: allow, ask and deny from every settings file."""

    allow: list[Rule]
    ask: list[Rule] = field(default_factory=list)
    deny: list[Rule] = field(default_factory=list)

    def approves(self, call: Call) -> bool:
        """True if the call runs without a prompt because of these rules."""
        blocked = self.ask + self.deny
        if call.tool != "Bash":
            return not any(rule_matches(r, call, lenient=True) for r in blocked) and any(rule_matches(r, call) for r in self.allow)
        command = str(call.input.get("command", ""))
        if any(r.is_bash and r.pattern == "*" for r in blocked):
            return False
        whole = any(r.is_bash and r.pattern == "*" for r in self.allow)
        segments = split(command)
        if not segments or len(command) > MAX_COMMAND:
            return False
        if any(segment_matches(r, s) for r in blocked for s in segments):
            return False
        return whole or all(_segment_approved(self.allow, s, call) for s in segments)


# -- does one rule cover another? --------------------------------------------


def covers(wide: Rule, narrow: Rule) -> bool:
    """True only if ``wide`` provably approves everything ``narrow`` approves.

    A False answer may only mean "not proven". This is the check behind PermFit's
    one promise, so it knows a few simple cases and refuses the rest.
    """
    if wide.raw == narrow.raw and wide.base == narrow.base:
        return True
    if is_dead(wide):
        return False
    if is_dead(narrow):
        return True
    if wide.tool.startswith("mcp__") and narrow.tool.startswith("mcp__"):
        return "*" not in narrow.tool and narrow.tool.count("__") >= 2 and _tool_matches(wide, narrow.tool)
    if wide.tool != narrow.tool:
        return False
    if wide.is_bash:
        if wide.pattern == "*":
            return True
        if "*" in wide.pattern and "*" not in narrow.pattern and _exact_is_stronger(narrow.pattern):
            return False
        return text_covers(wide.pattern, narrow.pattern)
    if wide.tool == "WebFetch":
        # A domain rule also opens the sandbox to that host; a bare rule does not.
        if wide.spec is None or narrow.spec is None:
            return wide.spec is None and narrow.spec is None
        w, n = wide.spec.removeprefix("domain:"), narrow.spec.removeprefix("domain:")
        return "*" not in n and _host_matches(w, n)
    if wide.spec in (None, ""):
        # Edit -> Edit(*) keeps the tool and drops paths outside the project.
        return narrow.spec in (None, "", "*")
    return wide.spec == narrow.spec and wide.base == narrow.base


def _exact_is_stronger(command: str) -> bool:
    segments = split(command)
    if len(segments) != 1:
        return True
    seg = segments[0]
    return seg.dynamic or bool(seg.writes) or _gated(seg) or seg.text != command
