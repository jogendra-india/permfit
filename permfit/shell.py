"""Split a shell command line into the simple commands it runs.

This is not a shell. It knows just enough syntax to answer two questions about
a command an agent ran: which programs did it start, and could a permission
rule have approved it without a prompt? Anything it is unsure about is marked
``dynamic``, which means "never treat this as approved by a wildcard rule".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

# Assignments Claude Code looks past when it matches an allow rule. The real list
# is internal; these were observed with scripts/check_against_claude_code.py.
SAFE_ENV = {"NODE_ENV", "CI", "RUST_LOG", "PYTHONUNBUFFERED", "NO_COLOR", "FORCE_COLOR", "TZ", "LANG", "LC_ALL"}
# `if cmd`, `while cmd`, ...: the keyword is dropped and the command is kept.
LEADING_KEYWORDS = {"if", "then", "elif", "else", "while", "until", "do", "!"}
CLOSING_KEYWORDS = {"fi", "done", "esac"}
LOOPS = {"for", "case", "select"}
WRAPPERS = {"timeout", "time", "nice", "nohup", "stdbuf", "command", "builtin", "noglob"}
MAX_DEPTH = 8


@dataclass
class Segment:
    """One simple command, for example ``npm test --watch``."""

    words: list[str] = field(default_factory=list)  # as written, quotes included
    argv: list[str] = field(default_factory=list)  # quotes removed
    dynamic: bool = False  # expansion, subshell or unsafe variable: always asks
    writes: list[str] = field(default_factory=list)  # output redirect targets
    exact: bool = True  # False if the text was tidied, so only wildcard rules fit

    @property
    def text(self) -> str:
        return " ".join(self.words)


class _Unparsable(Exception):
    pass


_ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=")


class _Splitter:
    def __init__(self, source: str, depth: int):
        self.s = source
        self.i = 0
        self.depth = depth
        self.out: list[Segment] = []
        self.seg = Segment()
        self.word = ""
        self.plain = ""
        self.in_word = False
        self.group = 0
        self.loops = 0
        self.redirect: str | None = None
        self.heredocs: list[tuple[str, bool, bool]] = []

    # -- words and segments -------------------------------------------------

    def end_word(self) -> None:
        if not self.in_word:
            return
        word, plain = self.word, self.plain
        self.word = self.plain = ""
        self.in_word = False
        if self.redirect is not None:
            op, self.redirect = self.redirect, None
            if op.startswith("<<") and op != "<<<":
                quoted = word != plain
                self.heredocs.append((plain, quoted, op == "<<-"))
            elif ">" in op and not (op.endswith("&") and re.fullmatch(r"\d+|-", plain)):
                self.seg.writes.append(plain)
            return
        self.seg.words.append(word)
        self.seg.argv.append(plain)

    def end_segment(self, background: bool = False) -> None:
        self.end_word()
        if self.redirect is not None:
            raise _Unparsable
        seg, self.seg = self.seg, Segment()
        if seg.argv and seg.words[0] in LOOPS:
            self.loops += 1
            return  # the loop header runs nothing itself
        if self.group or self.loops or background:
            seg.dynamic = True
        if seg.words and seg.words[0] in ("done", "esac") and self.loops:
            self.loops -= 1
        _strip_prefixes(seg)
        if seg.words:
            self.out.append(seg)

    def nested(self, source: str) -> None:
        if self.depth >= MAX_DEPTH:
            raise _Unparsable
        for seg in _Splitter(source, self.depth + 1).run():
            seg.dynamic = True
            self.out.append(seg)

    # -- scanning -----------------------------------------------------------

    def add(self, raw: str, plain: str | None = None) -> None:
        self.in_word = True
        self.word += raw
        self.plain += raw if plain is None else plain

    def closing_paren(self, start: int) -> int:
        """Index of the ``)`` that closes the ``(`` just before ``start``."""
        depth, i, s = 1, start, self.s
        while i < len(s):
            c = s[i]
            if c == "\\":
                i += 1
            elif c == "'":
                i = s.find("'", i + 1)
                if i < 0:
                    raise _Unparsable
            elif c == '"':
                i += 1
                while i < len(s) and s[i] != '"':
                    if s[i] == "\\":
                        i += 1
                    elif s.startswith("$(", i):
                        i = self.closing_paren(i + 2)
                    i += 1
                if i >= len(s):
                    raise _Unparsable
            elif s.startswith("<<", i) and not s.startswith("<<<", i):
                m = re.compile(r"<<-?\s*(['\"]?)([\w.-]+)\1").match(s, i)
                if m:
                    end = re.compile(r"\n[ \t]*" + re.escape(m.group(2)) + r"(?=\n|\)|\s*$)").search(s, m.end())
                    if not end:
                        raise _Unparsable
                    i = end.end() - 1
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if not depth:
                    return i
            i += 1
        raise _Unparsable

    def expansion(self) -> str:
        """Consume a ``$...`` or backtick expansion and return its raw text."""
        s, i = self.s, self.i
        if s.startswith("$((", i):
            end = self.closing_paren(i + 2)
            self.seg.dynamic = True
        elif s.startswith("$(", i):
            end = self.closing_paren(i + 2)
            inner = s[i + 2 : end]
            if not _is_literal_heredoc(inner) or self.seg.argv[:2] != ["git", "commit"]:
                self.seg.dynamic = True
                self.nested(inner)
        elif s[i] == "`":
            end = s.find("`", i + 1)
            if end < 0:
                raise _Unparsable
            self.seg.dynamic = True
            self.nested(s[i + 1 : end])
        elif s.startswith("${", i):
            end = s.find("}", i)
            if end < 0:
                raise _Unparsable
            self.seg.dynamic = True
        else:
            m = re.compile(r"\$(\w+|[?@*#$!-])").match(s, i)
            if not m:
                self.i += 1
                return "$"
            self.seg.dynamic = True
            end = m.end() - 1
        self.i = end + 1
        return s[i : end + 1]

    def double_quoted(self) -> None:
        s = self.s
        raw, plain = '"', ""
        self.i += 1
        while self.i < len(s) and s[self.i] != '"':
            c = s[self.i]
            if c == "\\" and self.i + 1 < len(s):
                raw += s[self.i : self.i + 2]
                plain += s[self.i + 1]
                self.i += 2
            elif c in "$`":
                part = self.expansion()
                raw += part
                plain += part
            else:
                raw += c
                plain += c
                self.i += 1
        if self.i >= len(s):
            raise _Unparsable
        self.i += 1
        self.add(raw + '"', plain)

    def skip_heredocs(self) -> None:
        """At a newline: jump over the bodies of any here-documents."""
        for delimiter, quoted, tabs in self.heredocs:
            body = ""
            while True:
                if self.i >= len(self.s):
                    raise _Unparsable
                end = self.s.find("\n", self.i)
                end = len(self.s) if end < 0 else end
                line = self.s[self.i : end]
                self.i = end + 1
                if (line.lstrip("\t") if tabs else line) == delimiter:
                    break
                body += line + "\n"
            if not quoted:
                self.pending_dynamic = True
                for m in re.finditer(r"\$\((?!\()", body):
                    inner = _Splitter(body, self.depth)
                    self.nested(body[m.end() : inner.closing_paren(m.end())])
        self.heredocs = []

    def run(self) -> list[Segment]:
        s = self.s
        while self.i < len(s):
            c = s[self.i]
            if c == "\\":
                if s.startswith("\\\n", self.i):
                    self.end_word()
                    self.seg.exact = False
                elif self.i + 1 < len(s):
                    self.seg.dynamic |= s[self.i + 1] in " \t"
                    self.add(s[self.i : self.i + 2], s[self.i + 1])
                self.i += 2
            elif c == "'":
                end = s.find("'", self.i + 1)
                if end < 0:
                    raise _Unparsable
                self.add(s[self.i : end + 1], s[self.i + 1 : end])
                self.i = end + 1
            elif c == '"':
                self.double_quoted()
            elif c in "$`":
                part = self.expansion()
                self.add(part)
            elif c == "#" and not self.in_word:
                end = s.find("\n", self.i)
                self.i = len(s) if end < 0 else end
            elif c == "\n":
                had = bool(self.heredocs)
                self.end_word()
                had = had or bool(self.heredocs)
                self.i += 1
                if had:
                    mark = len(self.out)
                    self.pending_dynamic = False
                    self.skip_heredocs()
                    if self.pending_dynamic:
                        self.seg.dynamic = True
                    inner, self.out = self.out[mark:], self.out[:mark]
                    self.end_segment()
                    self.out += inner
                else:
                    self.end_segment()
            elif c in " \t\r":
                if not self.in_word and self.seg.words:
                    self.seg.exact = self.seg.exact and s[self.i :].lstrip(" \t\r")[:1] in ("", "\n", ";", "&", "|", "#", ")")
                self.end_word()
                self.i += 1
            elif s.startswith(("<(", ">("), self.i):
                end = self.closing_paren(self.i + 2)
                self.nested(s[self.i + 2 : end])
                self.seg.dynamic = True
                self.add(s[self.i : end + 1])
                self.i = end + 1
            elif c in "<>" or s.startswith("&>", self.i):
                if self.in_word and self.word.isdigit():
                    self.word = self.plain = ""
                    self.in_word = False
                self.end_word()
                if self.redirect is not None:
                    raise _Unparsable
                op = next(o for o in ("<<<", "<<-", "&>>", "<<", ">>", "&>", ">&", "<&", ">|", "<>", ">", "<") if s.startswith(o, self.i))
                self.redirect = op
                self.i += len(op)
            elif c in ";&|":
                self.end_segment(background=c == "&" and s[self.i : self.i + 2] != "&&")
                self.i += 2 if s[self.i : self.i + 2] in ("&&", "||", "|&", ";;") else 1
            elif c == "(":
                if self.in_word and s.startswith("()", self.i):  # name() { ...; }
                    raise _Unparsable
                self.end_segment()
                self.group += 1
                self.i += 1
            elif c == ")":
                self.end_segment()
                if self.group:
                    self.group -= 1
                self.i += 1
            else:
                if c == "{" and re.compile(r"\{[^\s{}]*(?:,|\.\.)[^\s{}]*\}").match(s, self.i):
                    self.seg.dynamic = True  # {a,b} becomes several words
                self.add(c)
                self.i += 1
        if self.heredocs or (self.redirect and self.redirect.startswith("<<") and self.redirect != "<<<"):
            raise _Unparsable
        self.end_segment()
        return self.out


def _is_literal_heredoc(inner: str) -> bool:
    """True for ``cat <<'EOF' ... EOF``, the usual way to pass a commit message."""
    return re.fullmatch(r"\s*cat\s+<<-?\s*'(\w+)'\n.*\n[ \t]*\1\s*", inner, re.S) is not None


def _drop(seg: Segment, n: int) -> None:
    del seg.words[:n], seg.argv[:n]


def _strip_prefixes(seg: Segment) -> None:
    """Remove keywords, safe assignments and wrappers in front of the command."""
    while seg.argv:
        head = seg.argv[0]
        assign = _ASSIGN.match(seg.words[0])
        if head in LEADING_KEYWORDS:
            _drop(seg, 1)
        elif head in CLOSING_KEYWORDS:
            seg.words, seg.argv = [], []
        elif head in {"{", "}", "function"}:
            seg.dynamic = True
            _drop(seg, 1)
        elif assign and len(seg.argv) == 1:
            seg.dynamic = True  # setting a variable on its own asks
            return
        elif assign:
            if assign.group(1) not in SAFE_ENV:
                seg.dynamic = True
            _drop(seg, 1)
        elif head in WRAPPERS and len(seg.argv) > 1:
            if head == "command" and seg.argv[1].startswith("-"):
                return
            _drop(seg, _wrapper_length(seg.argv))
        elif head == "xargs" and len(seg.argv) > 1 and not seg.argv[1].startswith("-"):
            _drop(seg, 1)
            seg.exact = False
        else:
            return


def _wrapper_length(argv: list[str]) -> int:
    head, i = argv[0], 1
    takes_value = {"timeout": {"-k", "-s"}, "nice": {"-n"}, "stdbuf": {"-i", "-o", "-e"}}.get(head, set())
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in takes_value else 1
    return i + 1 if head == "timeout" else i


@lru_cache(maxsize=200_000)
def split(command: str) -> tuple[Segment, ...]:
    """Return every simple command in ``command``, nested ones included."""
    try:
        return tuple(_Splitter(command, 0).run())
    except (_Unparsable, RecursionError):
        words = command.split()
        return (Segment(words, list(words), dynamic=True),) if words else ()
