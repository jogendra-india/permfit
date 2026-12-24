"""Show a report as terminal text, JSON or one HTML page. Secrets are always masked."""

from __future__ import annotations

import html
import json
import os

from . import __version__
from .analyze import KEEP, NARROW, REMOVE, REVIEW, FilePlan, Finding, Report
from .doors import DOORS
from .redact import redact

SCOPES = {"user": "all projects", "project": "shared with your team", "local": "only you, this project"}
_WIDTH = 88


def _short(text: str, limit: int = 74) -> str:
    text = redact(text).replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _tilde(path: object) -> str:
    home = os.path.expanduser("~")
    text = str(path)
    return "~" + text[len(home) :] if text.startswith(home + os.sep) else text


def _display(plan: FilePlan, report: Report) -> str:
    text = str(plan.file.path)
    return text[len(report.root) + 1 :] if text.startswith(report.root + os.sep) else _tilde(text)


def _totals(report: Report) -> tuple[int, int]:
    return sum(len(p.old) for p in report.plans), sum(len(p.new) for p in report.plans)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _left_out(n: int) -> str:
    return "1 past use left out on purpose: it will ask" if n == 1 else f"{n} past uses left out on purpose: they will ask"


def _summary(report: Report) -> list[tuple[int, str]]:
    broad = sum(f.reason == "broad" for p in report.plans for f in p.findings)
    parts = [
        (broad, "too broad"),
        (report.count("unused"), "never used"),
        (report.count("secret"), "with a secret"),
        (report.count("dead"), "never matching"),
        (report.count("duplicate"), "duplicate"),
    ]
    return [p for p in parts if p[0]]


def holdout_text(report: Report) -> str:
    h = report.holdout
    if not h:
        return ""
    if not h.extra_prompts:
        return f"Tested on your newest {_plural(h.tested, 'session')} with rules built only from the {h.learned} before: no extra prompts in {_plural(h.calls, 'call')}."
    return (
        f"Tested on your newest {_plural(h.tested, 'session')} with rules built only from the {h.learned} before: "
        f"{_plural(h.extra_prompts, 'extra prompt')} in {_plural(h.calls, 'call')}."
    )


def headline(report: Report) -> str:
    before, after = len(report.doors_before), len(report.doors_after)
    if not before:
        return "No wide-open permissions found"
    if before == after:
        return f"{_plural(before, 'thing')} your agent can do without asking"
    return f"{before - after} of {before} wide-open permissions can be closed"


class _Paint:
    def __init__(self, on: bool):
        self.on = on

    def __call__(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.on else text


def _finding_lines(f: Finding, paint: _Paint) -> list[str]:
    rule = _short(f.rule.raw)
    if f.action == REMOVE:
        return [f"  {paint('31', '- ' + rule)}", f"      {paint('2', _short(f.note, 110))}"]
    if f.action == REVIEW:
        return [f"  {paint('33', '? ' + rule)}", f"      {paint('2', _short(f.note, 140))}"]
    lines = [f"  {paint('33', '~ ' + rule)}", f"      {paint('2', _short(f.note, 110))}"]
    lines += [f"    {paint('32', '+ ' + _short(r.raw))}" for r in f.replace]
    if f.uncovered:
        lines.append(f"      {paint('2', _left_out(f.uncovered))}")
    return lines


def text(report: Report, color: bool = False, title: str = "") -> str:
    paint = _Paint(color)
    old, new = _totals(report)
    out = [paint("1", f"PermFit {__version__}") + f"  {title or _tilde(report.root)}"]
    h = report.history
    out.append(paint("2", f"Read {_plural(len(h.sessions), 'session')} over {_plural(round(h.days), 'day')}, {_plural(len(h.calls), 'tool call')}. Everything stays on this machine."))
    out.append("")
    if report.doors_before:
        out.append(paint("1", f"{'Your agent can do this without asking':<44}{'now':<10}after"))
        for d in DOORS:
            if d.key in report.doors_before:
                after = paint("31", "yes") if d.key in report.doors_after else paint("32", "asks first")
                out.append(f"  {d.label:<42}{paint('31', 'yes')}{'':<7}{after}")
        out.append("")
    bits = ", ".join(f"{n} {what}" for n, what in _summary(report))
    out.append(paint("1", f"Rules: {old} now, {new} after") + (f"  ({bits})" if bits else ""))
    if holdout_text(report):
        out.append(holdout_text(report))
    for plan in report.plans:
        shown = [f for f in plan.findings if f.action != KEEP]
        out += ["", paint("1", _display(plan, report)) + paint("2", f"  {SCOPES[plan.file.scope]}")]
        for f in shown:
            out += _finding_lines(f, paint)
        kept = sum(f.action == KEEP for f in plan.findings)
        if kept:
            out.append(paint("2", f"  {_plural(kept, 'rule')} fine as they are" if kept > 1 else "  1 rule fine as it is"))
        if not plan.findings:
            out.append(paint("2", "  no allow rules"))
    if report.notes:
        out += [""] + [f"Note: {n}" for n in report.notes]
    return "\n".join(out) + "\n"


def as_json(report: Report) -> str:
    h = report.holdout
    data = {
        "permfit": __version__,
        "root": report.root,
        "history": {"sessions": len(report.history.sessions), "days": round(report.history.days, 1), "calls": len(report.history.calls)},
        "doors": {d.key: {"label": d.label, "before": d.key in report.doors_before, "after": d.key in report.doors_after} for d in DOORS},
        "holdout": vars(h) | {"extra_prompts": h.extra_prompts} if h else None,
        "files": [
            {
                "path": str(p.file.path),
                "scope": p.file.scope,
                "enough_history": not p.thin,
                "findings": [
                    {
                        "rule": redact(f.rule.raw),
                        "action": f.action,
                        "reason": f.reason,
                        "note": redact(f.note),
                        "uses": f.uses,
                        "replace": [redact(r.raw) for r in f.replace],
                        "uses_that_will_ask": f.uncovered,
                    }
                    for f in p.findings
                ],
                "suggested_allow": [redact(r.raw) for r in p.new],
            }
            for p in report.plans
        ],
        "notes": report.notes,
    }
    return json.dumps(data, indent=2, ensure_ascii=False)


_CSS = """
:root{color-scheme:light dark;--bg:#fbfbfa;--card:#fff;--ink:#1c1d1f;--mute:#62666d;--line:#e4e4e1;--bad:#b3261e;--badbg:#fbeae8;--ok:#1a6b3c;--okbg:#e6f3ea;--warn:#8a5a00}
@media(prefers-color-scheme:dark){:root{--bg:#151617;--card:#1d1e20;--ink:#ececea;--mute:#a0a4aa;--line:#313336;--bad:#f2a29b;--badbg:#3b2220;--ok:#8fd3a8;--okbg:#1d3325;--warn:#e5b963}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:940px;margin:0 auto;padding:40px 24px}h1{font-size:26px;line-height:1.25;margin:0 0 6px}h2{font-size:17px;margin:34px 0 10px}
p{margin:0 0 8px}.mute{color:var(--mute)}.card{background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
table{width:100%;border-collapse:collapse}th{font-size:13px;text-align:left;color:var(--mute);font-weight:600}th,td{padding:9px 16px;border-top:1px solid var(--line);vertical-align:top}
tr:first-child>*{border-top:0}td.c,th.c{width:130px}.tag{display:inline-block;border-radius:5px;padding:1px 9px;font-size:14px;white-space:nowrap}
.bad{background:var(--badbg);color:var(--bad)}.ok{background:var(--okbg);color:var(--ok)}code{font:13.5px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;overflow-wrap:anywhere}
.del{color:var(--bad)}.add{color:var(--ok);display:block}.rev{color:var(--warn)}td.r{width:47%}footer{margin-top:28px;font-size:14px}
@media(max-width:560px){main{padding:24px 14px}th,td{padding:8px 10px}td.c,th.c{width:88px}}
"""


def as_html(report: Report, title: str = "") -> str:
    e = html.escape
    h = report.history
    name = title or os.path.basename(report.root)
    rows = "".join(
        f"<tr><td>{e(d.label)}</td><td class=c><span class='tag bad'>yes</span></td><td class=c>"
        + ("<span class='tag bad'>yes</span>" if d.key in report.doors_after else "<span class='tag ok'>asks first</span>")
        + "</td></tr>"
        for d in DOORS
        if d.key in report.doors_before
    )
    body = [
        f"<h1>{headline(report)}</h1>",
        f"<p class=mute>{e(name)} · {_plural(len(h.sessions), 'session')} over {_plural(round(h.days), 'day')} · {_plural(len(h.calls), 'tool call')}</p>",
    ]
    if rows:
        body.append(
            f"<h2>What the agent can do without asking you</h2><div class=card><table>"
            f"<tr><th></th><th class=c>Now</th><th class=c>After</th></tr>{rows}</table></div>"
        )
    if holdout_text(report):
        body.append(f"<h2>What it costs you</h2><p>{e(holdout_text(report))}</p>")
    for p in report.plans:
        lines = ""
        for f in p.findings:
            if f.action == KEEP:
                continue
            style = "rev" if f.action == REVIEW else "del"
            if f.action == NARROW:
                right = "".join(f"<code class=add>{e(_short(r.raw, 160))}</code>" for r in f.replace)
                if f.uncovered:
                    right += f"<span class=mute>{_left_out(f.uncovered)}</span>"
            else:
                right = f"<span class=mute>{'decide by hand' if f.action == REVIEW else 'removed'}</span>"
            lines += f"<tr><td class=r><code class={style}>{e(_short(f.rule.raw, 160))}</code><br><span class=mute>{e(redact(f.note))}</span></td><td>{right}</td></tr>"
        kept = sum(f.action == KEEP for f in p.findings)
        lines += f"<tr><td colspan=2 class=mute>{_plural(kept, 'rule')} kept as is</td></tr>" if kept else ""
        body.append(f"<h2>{e(_display(p, report))} <span class=mute>· {SCOPES[p.file.scope]}</span></h2><div class=card><table>{lines}</table></div>")
    body += [f"<p class=mute>{e(n)}</p>" for n in report.notes]
    return (
        f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>PermFit: {e(name)}</title><style>{_CSS}</style><main>{''.join(body)}"
        f"<footer class=mute>Made by PermFit {__version__} on this machine. Secrets are masked.</footer></main></html>\n"
    )
