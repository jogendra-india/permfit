"""Find secrets in rules and commands, and hide them in everything PermFit prints."""

from __future__ import annotations

import re

MASK = "[secret]"

_VALUE = r"""(?!\$|\{|<|\[secret\])[^\s"'&;|)]{6,}"""
_PATTERNS = [
    # Tokens with a recognisable shape.
    re.compile(
        r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}"
        r"|xox[abeprs]-[A-Za-z0-9-]{10,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{30,}|npm_[A-Za-z0-9]{30,}"
        r"|hf_[A-Za-z0-9]{20,}|pypi-[A-Za-z0-9_-]{20,}|(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}"
        r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*)"
    ),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*", re.S),
    # Places where a secret is written: headers, URLs, variables and flags.
    re.compile(r"(?i)(?<=bearer )" + _VALUE),
    re.compile(r"(?i)(?<=basic )(?=[^\s\"']*[A-Z0-9+/=])[A-Za-z0-9+/=]{12,}"),
    re.compile(r"(?i)(?:x-api-key|api-key|x-auth-token|private-token)\s*:\s*(?P<v>" + _VALUE + ")"),
    re.compile(r"://[^\s/:@]*:(?P<v>(?!\$|\{|<|\[secret\])[^\s/@]+)@"),
    re.compile(
        r"(?i)\b[A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY)[A-Z0-9_]*\s*=\s*[\"']?(?P<v>" + _VALUE + ")"
    ),
    re.compile(r"(?i)\bPGPASSWORD=[\"']?(?P<v>(?!\$|\[secret\])[^\s\"']+)"),
    re.compile(r"(?i)--(?:password|passwd|token|secret|api-?key|access-?key|auth-token)[= ][\"']?(?P<v>" + _VALUE + ")"),
]


def _hide(m: re.Match) -> str:
    if "v" not in m.re.groupindex:
        return MASK
    start, end = m.start("v") - m.start(), m.end("v") - m.start()
    return m.group(0)[:start] + MASK + m.group(0)[end:]


def redact(text: str) -> str:
    """Replace every secret found in ``text`` with a fixed mask."""
    for pattern in _PATTERNS:
        text = pattern.sub(_hide, text)
    return text


def has_secret(text: str) -> bool:
    return redact(text) != text
