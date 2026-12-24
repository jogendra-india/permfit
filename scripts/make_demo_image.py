#!/usr/bin/env python3
"""Draw docs/demo-light.svg and docs/demo-dark.svg from a real run on the demo project.

    python scripts/make_demo_image.py
"""

from __future__ import annotations

import sys
import tempfile
from html import escape
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from permfit import demo  # noqa: E402
from permfit.analyze import Report, analyze  # noqa: E402
from permfit.doors import DOORS  # noqa: E402
from permfit.history import read  # noqa: E402
from permfit.report import headline, holdout_text  # noqa: E402
from permfit.settings import discover  # noqa: E402

THEMES = {
    "light": {"bg": "#ffffff", "ink": "#1c1d1f", "mute": "#62666d", "line": "#e4e4e1", "bad": "#b3261e", "badbg": "#fbeae8", "ok": "#1a6b3c", "okbg": "#e6f3ea"},
    "dark": {"bg": "#1d1e20", "ink": "#ececea", "mute": "#a0a4aa", "line": "#313336", "bad": "#f2a29b", "badbg": "#3b2220", "ok": "#8fd3a8", "okbg": "#1d3325"},
}
SHOWN = ("Bash(python3 *)", "Bash(npm *)", "Bash(rm *)", "Bash(ssh *)")
WIDTH, LEFT, NOW, AFTER, RIGHT = 860, 28, 560, 690, 400


def draw(report: Report, c: dict[str, str]) -> str:
    out: list[str] = []

    def text(x: int, y: int, words: str, color: str = "ink", size: float = 15, weight: int = 400, mono: bool = False) -> None:
        family = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace" if mono else "system-ui,-apple-system,Segoe UI,Helvetica,Arial,sans-serif"
        out.append(f'<text x="{x}" y="{y}" fill="{c[color]}" font-size="{size}" font-weight="{weight}" font-family="{family}">{escape(words)}</text>')

    def tag(x: int, y: int, words: str, kind: str, width: int) -> None:
        out.append(f'<rect x="{x}" y="{y - 16}" width="{width}" height="22" rx="5" fill="{c[kind + "bg"]}"/>')
        text(x + 9, y, words, kind, 14)

    def line(y: int) -> None:
        out.append(f'<line x1="{LEFT}" x2="{WIDTH - LEFT}" y1="{y}" y2="{y}" stroke="{c["line"]}"/>')

    text(LEFT, 44, headline(report), size=22, weight=700)
    text(LEFT, 68, f"permfit demo: a made-up project, {len(report.history.sessions)} made-up sessions", "mute", 14)
    y = 104
    text(LEFT, y, "What the agent can do without asking you", "mute", 14, 600)
    text(NOW, y, "Now", "mute", 14, 600)
    text(AFTER, y, "After", "mute", 14, 600)
    for door in DOORS:
        if door.key not in report.doors_before:
            continue
        line(y + 13)
        y += 36
        text(LEFT, y, door.label)
        tag(NOW, y, "yes", "bad", 40)
        if door.key in report.doors_after:
            tag(AFTER, y, "yes", "bad", 40)
        else:
            tag(AFTER, y, "asks first", "ok", 84)
    y += 52
    text(LEFT, y, "Some of the rules", "mute", 14, 600)
    text(RIGHT, y, "Become", "mute", 14, 600)
    found = {f.rule.raw: f for p in report.plans for f in p.findings}
    for raw in SHOWN:
        line(y + 13)
        y += 36
        text(LEFT, y, raw, "bad", 14, mono=True)
        new = [r.raw for r in found[raw].replace]
        if not new:
            text(RIGHT, y, "removed, no session used it", "mute", 14)
        for i, rule in enumerate(new):
            y += 22 if i else 0
            text(RIGHT, y, rule, "ok", 14, mono=True)
    line(y + 13)
    y += 42
    text(LEFT, y, holdout_text(report).removesuffix("."), "mute", 14)
    height = y + 26
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" viewBox="0 0 {WIDTH} {height}" role="img" aria-label="{escape(headline(report))}">'
        f'<rect x=".5" y=".5" width="{WIDTH - 1}" height="{height - 1}" rx="10" fill="{c["bg"]}" stroke="{c["line"]}"/>' + "".join(out) + "</svg>\n"
    )


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="permfit-image-") as name:
        root, config = demo.build(Path(name).resolve())
        report = analyze(discover(root, config), read(config), root)
    for theme, colors in THEMES.items():
        path = REPO / "docs" / f"demo-{theme}.svg"
        path.write_text(draw(report, colors), encoding="utf-8")
        print(f"Wrote {path.relative_to(REPO)}")


if __name__ == "__main__":
    main()
