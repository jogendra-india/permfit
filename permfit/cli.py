"""Command line interface."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

from . import __version__, demo, report
from .analyze import (
    MIN_DAYS,
    MIN_SESSIONS,
    NotTighter,
    Report,
    analyze,
    check_not_looser,
)
from .history import read
from .settings import (
    SettingsError,
    claude_dir,
    discover,
    project_root,
    undo,
    write_allow,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="permfit", description="Give your coding agent only the permissions it really uses.")
    parser.add_argument("--version", action="version", version=f"permfit {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="command")

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("project", nargs="?", default=".", help="project folder (default: here)")
        p.add_argument("--claude-dir", type=Path, help="Claude Code's folder (default: $CLAUDE_CONFIG_DIR or ~/.claude)")
        p.add_argument("--min-sessions", type=int, default=MIN_SESSIONS, help="sessions needed before a rule may be called unused (default: %(default)s)")
        p.add_argument("--min-days", type=float, default=MIN_DAYS, help="days the sessions must span (default: %(default)g)")

    scan = sub.add_parser("scan", help="show what could be tighter (changes nothing)")
    common(scan)
    show = sub.add_parser("demo", help="run on a made-up project (changes nothing)")
    for p in (scan, show):
        p.add_argument("--html", type=Path, metavar="FILE", help="also write the report as one HTML page")
        p.add_argument("--json", action="store_true", help="print JSON instead of text")
    write = sub.add_parser("apply", help="write the tighter rules, with a backup")
    common(write)
    write.add_argument("--include-shared", action="store_true", help="also change .claude/settings.json, which your team shares")
    write.add_argument("--include-user", action="store_true", help="also change your settings for all projects")
    write.add_argument("--yes", action="store_true", help="do not ask before writing")
    back = sub.add_parser("undo", help="put back the settings from before the last apply")
    common(back)
    return parser


def _load(args: argparse.Namespace) -> Report:
    root, config = project_root(Path(args.project)), args.claude_dir or claude_dir()
    files = discover(root, config)
    if not files:
        raise SettingsError(f"no Claude Code settings found for {root}\nTry `permfit demo` to see what a report looks like.")
    return analyze(files, read(config), root, args.min_sessions, args.min_days)


def _show(result: Report, args: argparse.Namespace, title: str = "") -> None:
    if args.json:
        print(report.as_json(result))
    else:
        color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
        print(report.text(result, color or "FORCE_COLOR" in os.environ, title), end="")
    if args.html:
        args.html.write_text(report.as_html(result, title), encoding="utf-8")
        print(f"\nWrote {args.html}", file=sys.stderr)


def _demo(args: argparse.Namespace) -> None:
    home = os.environ.get("HOME")
    with tempfile.TemporaryDirectory(prefix="permfit-demo-") as folder:
        root, config = demo.build(Path(folder).resolve())
        try:
            os.environ["HOME"] = str(config.parent)  # so paths print as ~/.claude
            _show(analyze(discover(root, config), read(config), root), args, f"{demo.PROJECT} (a made-up project)")
        finally:
            if home is not None:
                os.environ["HOME"] = home


def _apply(args: argparse.Namespace) -> int:
    result = _load(args)
    skip = {"project": not args.include_shared, "user": not args.include_user}
    chosen = [p for p in result.plans if p.changed and not skip.get(p.file.scope, False)]
    held = [p for p in result.plans if p.changed and p not in chosen]
    result.plans = chosen
    if chosen:
        print(report.text(result), end="\n")
    for p in held:
        flag = "--include-shared" if p.file.scope == "project" else "--include-user"
        print(f"Not touching {p.file.path} (add {flag} to change it too).")
    if not chosen:
        print("Nothing to change.")
        return 0
    if not args.yes:
        if not sys.stdin.isatty():
            print("Not writing without an answer. Run again with --yes.", file=sys.stderr)
            return 2
        if input(f"Write {len(chosen)} file(s)? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Nothing was changed.")
            return 1
    for p in chosen:
        check_not_looser(p.old, p.new)
        write_allow(p.file, [r.raw for r in p.new])
        print(f"Wrote {p.file.path}")
    print("Changed your mind? Run `permfit undo`.")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in {"scan", "demo", "apply", "undo", "-h", "--help", "--version"}):
        argv.insert(0, "scan")
    args = _parser().parse_args(argv)
    try:
        if args.command == "demo":
            _demo(args)
            return 0
        if args.command == "apply":
            return _apply(args)
        if args.command == "undo":
            root, config = project_root(Path(args.project)), args.claude_dir or claude_dir()
            done = undo([root / ".claude" / "settings.local.json", root / ".claude" / "settings.json", config / "settings.json"])
            print("\n".join(f"{p}: {what}" for p, what in done) or "No backup found for this project.")
            return 0 if done and all(what == "restored" for _, what in done) else 1
        _show(_load(args), args)
        return 0
    except NotTighter as error:
        print(f"permfit: stopped, this is a bug: {error}", file=sys.stderr)
        return 3
    except (SettingsError, OSError) as error:
        print(f"permfit: {error}", file=sys.stderr)
        return 2
