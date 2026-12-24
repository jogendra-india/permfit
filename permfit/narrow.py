"""Turn a command that really ran into the smallest rule that still fits the work."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from .redact import has_secret
from .rules import FIND_ACTIONS
from .shell import Segment

# Words that are safe to copy into a rule: no quotes, globs, variables or spaces.
_SIMPLE = re.compile(r"[A-Za-z0-9_./:=@,+%-]+")

INTERPRETERS = {"python", "python2", "python3", "node", "deno", "ruby", "perl", "php", "bash", "sh", "zsh", "fish", "Rscript", "lua", "tsx", "ts-node", "pwsh", "powershell", "cmd", "busybox"}
# These only start another program, so the rule has to name that program too.
RUNNERS = {("npx",), ("bunx",), ("uvx",), ("uv", "run"), ("poetry", "run"), ("pipenv", "run"), ("pnpm", "exec"), ("yarn", "exec"), ("bundle", "exec")}
NEVER = {"sudo", "doas", "su", "eval", "exec", "source", ".", "env", "xargs", "parallel", "watch", "setsid", "ionice", "flock", "script", "strace", "osascript", "nohup"}

# For these, "program subcommand *" would still be too much. Only the exact
# command is suggested, and only if it ran at least twice.
EXACT_ONLY = {
    "rm", "rmdir", "curl", "wget", "ssh", "scp", "sftp", "rsync", "nc", "ncat", "telnet", "chmod", "chown", "mv", "cp", "ln", "tee", "dd", "sed", "awk", "gawk",
    "kill", "pkill", "killall", "systemctl", "launchctl", "crontab", "psql", "mysql", "sqlite3", "redis-cli", "mongosh", "brew", "apt", "apt-get", "dnf", "yum", "apk",
    "pip", "pip3", "pipx", "gem", "twine", "aws", "gcloud", "az", "heroku", "vercel", "netlify", "fly", "open", "xdg-open", "tar", "unzip",
    "shred", "truncate", "helm", "pulumi", "ansible", "ansible-playbook", "cdk", "serverless", "sls", "firebase", "flyctl", "doctl", "gsutil", "bq", "rclone", "s3cmd", "socat", "ftp",
}  # fmt: skip

# Programs whose first word (or two) decides what happens. The set lists the
# subcommands that may be followed by a wildcard; all others are exact only.
SUBCOMMANDS: dict[str, set[str]] = {
    # Not here on purpose: checkout, switch, branch, tag and reset can throw work
    # away, fetch and pull take options that run a program.
    "git": {"add", "commit", "merge", "cherry-pick", "checkout", "switch", "stash", "worktree"},
    "npm": {"test", "run", "ci", "start", "ls", "list", "view", "outdated", "audit"},
    "pnpm": {"test", "run", "start", "ls", "list", "outdated", "audit", "lint", "build", "typecheck", "format", "dev"},
    "yarn": {"test", "run", "start", "list", "outdated", "audit", "lint", "build", "typecheck", "format", "dev"},
    "bun": {"test", "run"},
    "cargo": {"build", "test", "check", "clippy", "fmt", "run", "bench", "doc", "tree", "metadata"},
    "go": {"build", "test", "vet", "fmt", "list", "mod", "doc"},
    "uv": {"sync", "lock", "tree"},
    "poetry": {"check", "show"},
    "docker": {"build", "ps", "logs", "images", "inspect", "compose"},
    "kubectl": {"get", "describe", "logs", "top", "explain", "version"},
    "gh": {"pr", "issue", "run", "repo", "workflow"},
    "terraform": {"plan", "validate", "fmt", "show", "output"},
    "make": set(),
}  # fmt: skip
# Two-word subcommands: "npm run test", "gh pr view", "docker compose up".
THIRD_WORD: dict[tuple[str, str], set[str] | None] = {
    ("git", "checkout"): {"-b"},
    ("git", "switch"): {"-c"},
    ("git", "stash"): {"push", "list", "show", "apply"},
    ("git", "worktree"): {"add", "list"},
    ("npm", "run"): None,
    ("pnpm", "run"): None,
    ("yarn", "run"): None,
    ("bun", "run"): None,
    ("go", "mod"): {"tidy", "verify", "graph", "why"},
    ("docker", "compose"): {"build", "up", "ps", "logs", "config", "images"},
    ("gh", "pr"): {"view", "list", "diff", "checks", "status"},
    ("gh", "issue"): {"view", "list", "status"},
    ("gh", "run"): {"view", "list", "watch"},
    ("gh", "repo"): {"view", "list"},
    ("gh", "workflow"): {"view", "list"},
}
# "podman" takes the same words as "docker".
SUBCOMMANDS["podman"] = SUBCOMMANDS["docker"]
THIRD_WORD[("podman", "compose")] = THIRD_WORD[("docker", "compose")]

# Programs that do one kind of job, so any arguments are fine.
ONE_JOB = {
    "pytest", "tox", "nox", "ruff", "black", "isort", "flake8", "pylint", "mypy", "pyright", "coverage", "pre-commit",
    "eslint", "prettier", "biome", "tsc", "jest", "vitest", "mocha", "stylelint", "vite", "rspec", "rubocop", "phpunit", "phpstan",
    "gofmt", "golangci-lint", "staticcheck", "rustfmt", "shellcheck", "shfmt", "hadolint", "actionlint", "yamllint", "markdownlint",
    "ls", "cat", "head", "tail", "wc", "grep", "rg", "fd", "tree", "stat", "file", "du", "df", "diff", "cmp", "sort", "uniq", "cut", "tr", "jq", "yq", "basename", "dirname",
    "realpath", "readlink", "which", "date", "echo", "printf", "pwd", "true", "false", "sleep", "mkdir", "touch", "md5sum", "sha256sum", "lsof", "ps",
}  # fmt: skip
# "tool run X" starts X, whatever the tool is.
STARTERS = {"run", "exec", "x", "dlx", "shell", "eval", "develop"}
MIN_EXACT_USES = 2


def _simple(words: list[str]) -> bool:
    return bool(words) and all(_SIMPLE.fullmatch(w) for w in words)


def _script(word: str) -> bool:
    """A file inside the project, named by a relative path."""
    return not word.startswith(("-", "/", "~")) and ".." not in PurePosixPath(word).parts and ("/" in word or "." in word)


def _family(words: list[str]) -> list[str] | None:
    """The leading words that name this kind of command, or None."""
    head = words[0]
    if head in NEVER or head in EXACT_ONLY or head.startswith("-"):
        return None
    for runner in RUNNERS:
        if tuple(words[: len(runner)]) == runner:
            rest = words[len(runner) :]
            inner = _family(rest) if rest else None
            return list(runner) + inner if inner else None
    if head in INTERPRETERS:
        if len(words) > 2 and head.startswith("python") and words[1] == "-m":
            return None if words[2] in {"pip", "ensurepip", "venv", "code", "pdb"} else words[:3]
        if len(words) > 1 and _script(words[1]):
            return words[:2]
        return words[:2] if head in {"node"} and words[1:2] == ["--test"] else None
    if head == "make":
        return words[:2] if len(words) > 1 and re.fullmatch(r"[A-Za-z0-9_-]+", words[1]) and not words[1].startswith("-") else None
    if head in SUBCOMMANDS:
        if len(words) < 2 or words[1] not in SUBCOMMANDS[head]:
            return None
        pair = (head, words[1])
        if pair in THIRD_WORD:
            allowed = THIRD_WORD[pair]
            if len(words) < 3 or (words[2].startswith("-") if allowed is None else words[2] not in allowed):
                return None
            return words[:3]
        return words[:2]
    if "/" in head:
        return words[:1] if _script(head) else None
    if head in ONE_JOB:
        return words[:1]
    # A program PermFit does not know: keep the word that says what to do.
    if len(words) > 1 and re.fullmatch(r"[a-z][a-z0-9:-]*", words[1]):
        if words[1] in STARTERS:
            return words[:3] if len(words) > 2 and re.fullmatch(r"[a-z][a-z0-9:-]*", words[2]) else None
        return words[:2]
    return None


def _outside_program(argv: list[str]) -> bool:
    """A program or script outside the project can be swapped for another one."""
    for i, word in enumerate(argv):
        if word in INTERPRETERS:
            following = argv[i + 1] if i + 1 < len(argv) else ""
            return bool(following) and not following.startswith("-") and not _script(following)
    return "/" in argv[0] and not _script(argv[0])


def pattern_for(seg: Segment, uses: int) -> str | None:
    """The Bash pattern to suggest for a command seen ``uses`` times."""
    if not seg.words or has_secret(seg.text):
        return None
    if seg.words[0] == "find" and FIND_ACTIONS & set(seg.argv):
        return None
    # The family needs only its own words to be plain; arguments may be anything.
    plain = []
    for word in seg.words:
        if not _SIMPLE.fullmatch(word):
            break
        plain.append(word)
    family = _family(plain) if plain else None
    if family:
        return " ".join(family) + " *"
    if seg.words[0] in NEVER or seg.dynamic or seg.writes or not _simple(seg.words) or len(seg.text) > 200:
        return None
    if _outside_program(seg.argv):
        return None
    return seg.text if uses >= MIN_EXACT_USES else None
