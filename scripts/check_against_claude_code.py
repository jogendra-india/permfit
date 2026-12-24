#!/usr/bin/env python3
"""Compare PermFit's rule matching with the Claude Code program on this machine.

    python scripts/check_against_claude_code.py [--json FILE] [--seeds N]

No account, tokens or network are needed. A tiny server on localhost plays the
model: it asks Claude Code to run a fixed list of commands, and Claude Code's own
answer (approved, or "this needs approval") is read back for each one. Programs
such as rm, curl and ssh are replaced by stubs that print one word, and all of it
happens in a temporary folder with a temporary home.

Two questions are answered:
  1. Does PermFit predict the same answer as Claude Code?
  2. After tightening, does Claude Code approve anything it did not approve before?
"""

from __future__ import annotations

import argparse
import concurrent.futures
import http.server
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from permfit import demo
from permfit.analyze import make_plans
from permfit.doors import DOORS
from permfit.history import History
from permfit.rules import Call, Policy, parse
from permfit.settings import SettingsFile

STUBS = ["npm", "npx", "yarn", "pnpm", "bun", "bunx", "uvx", "uv", "pip", "pip3", "poetry", "docker", "python", "python2", "python3", "pytest", "ruff", "cargo", "go", "make", "curl", "wget", "ssh", "scp", "rsync", "nc", "rm", "mv", "chmod", "dd", "kubectl", "gh", "aws", "az", "gcloud", "terraform", "tsc", "eslint", "watch", "setsid", "flock", "ionice", "env", "xargs", "sudo", "doas", "su", "deno", "ruby", "perl", "php", "zsh", "jq", "brew", "apt", "apt-get", "gem", "twine", "sqlite3", "permfit-canary"]


# -- the stand-in model --------------------------------------------------------


def _handler(calls: list[dict]) -> type:
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_: object) -> None:
            pass

        def _send(self, body: bytes, kind: str = "application/json") -> None:
            self.send_response(200)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            self._send(b"{}")

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            if "count_tokens" in self.path:
                return self._send(b'{"input_tokens": 10}')
            answered = any(isinstance(m.get("content"), list) and any(b.get("type") == "tool_result" for b in m["content"]) for m in body.get("messages", []))
            run = bool(body.get("tools")) and not answered
            blocks = [{"type": "tool_use", "id": f"toolu_{i:05d}", **c} for i, c in enumerate(calls)] if run else [{"type": "text", "text": "ok"}]
            stop = "tool_use" if run else "end_turn"
            message = {"id": "msg_1", "type": "message", "role": "assistant", "model": body.get("model", "m"), "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}
            if not body.get("stream"):
                return self._send(json.dumps(message | {"content": blocks, "stop_reason": stop}).encode())
            events: list[tuple[str, dict]] = [("message_start", {"message": message})]
            for i, block in enumerate(blocks):
                if run:
                    start, delta = block | {"input": {}}, {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
                else:
                    start, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": "ok"}
                events += [("content_block_start", {"index": i, "content_block": start}), ("content_block_delta", {"index": i, "delta": delta}), ("content_block_stop", {"index": i})]
            events += [("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 1}}), ("message_stop", {})]
            self._send("".join(f"event: {k}\ndata: {json.dumps({'type': k, **v})}\n\n" for k, v in events).encode(), "text/event-stream")

    return Handler


def ask_claude_code(allow: list[str], calls: list[dict]) -> list[bool | None]:
    """True = ran without a prompt, False = needed approval, None = no answer."""
    program = shutil.which("claude")
    assert program, "Claude Code is not installed"
    folder = Path(tempfile.mkdtemp(prefix="permfit-check-"))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _handler(calls))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project, stubs = folder / "outer" / "project", folder / "bin"
        for path in (project / ".claude", project / "src", project / "scripts", stubs, folder / "home"):
            path.mkdir(parents=True)
        (project / ".claude" / "settings.local.json").write_text(json.dumps({"permissions": {"allow": allow}}))
        for name in STUBS:
            (stubs / name).write_text("#!/bin/sh\necho stub\n")
            (stubs / name).chmod(0o755)
        env = {
            "PATH": f"{stubs}:{os.environ['PATH']}",
            "HOME": str(folder / "home"),
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
            "ANTHROPIC_API_KEY": "not-a-key",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "IS_SANDBOX": "1",
        }
        command = [program, "-p", "go", "--permission-mode", "default", "--output-format", "stream-json", "--verbose"]
        done = subprocess.run(command, cwd=project, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        answers: dict[int, bool] = {}
        for line in done.stdout.splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            for meta in entry.get("tool_result_meta") or [] if isinstance(entry, dict) else []:
                decision = (meta.get("permission_decision") or {}).get("decision")
                if decision in ("accept", "reject"):
                    answers[int(meta["id"].removeprefix("toolu_"))] = decision == "accept"
        return [answers.get(i) for i in range(len(calls))]
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(folder, ignore_errors=True)


# -- cases -----------------------------------------------------------------------

BASE = """npm test|npm test --watch|npm testing|npm run build|npm run test|npm run test -- a|npm install left-pad|npx eslint src|git commit -m x|git push origin main|git status|git stash|git -C . commit
python3 scripts/a.py|python3 scripts/a.py --x|python3 -c 1|python3 -m pytest -q|curl http://localhost/x|curl https://example.com|rm -r dist|rm -rf /tmp/zz|docker compose up -d|docker run x|make build
find . -name a.ts|find . -name a.ts -delete|find src -type f -exec cat {} +|watch npm test|setsid npm test|flock x npm test|ionice npm test|sudo ls|env npm test|xargs npm test|xargs -n1 npm test
timeout 30 npm test|timeout -k 5 30 npm test|nohup npm test|nice -n 5 npm test|time npm test|stdbuf -oL npm test|command npm test|command -v npm
NODE_ENV=test npm test|CI=1 npm test|FOO=bar npm test|PATH=/x npm test|LD_PRELOAD=x npm test|RUST_LOG=debug npm test|PYTHONUNBUFFERED=1 npm test|NO_COLOR=1 npm test|FORCE_COLOR=1 npm test|TZ=UTC npm test|LANG=C npm test|LC_ALL=C npm test|DEBUG=1 npm test|PYTHONPATH=. npm test
npm test && git push origin main|npm test; npm test a|cd src && npm test|(npm test)|{ npm test; }|! npm test|npm test &|npm test > out.txt|echo hi > src/b.txt|npm test > /dev/null|npm test 2>&1|npm test 2>/dev/null|npm test >> ../out.txt
npm test $FOO|npm test "$FOO"|npm test '$FOO'|npm test $(pwd)|npm test `pwd`|npm test ${A:-b}|npm test *.ts|npm test {a,b}|npm test ~|npm test a\\ b|npm test "a b"|npm test 'a && b'|npm test "a; b"|npm  test
/usr/bin/npm test|./scripts/run.sh|./scripts/run.sh a|bash scripts/run.sh|bash -c ls|sh -c ls|node --version|npm --version|jq . a.json|ls|ls -la src|ls /etc|cat src/a.ts|cat /etc/hostname|grep -r x src|echo hi|echo hi > a.txt|pwd|head -5 a|wc -l a|which node|diff a b|stat a|du -sh .|cd src|true
git log --oneline|git diff|git diff --stat|git show HEAD|git blame a|git rev-parse HEAD|git ls-files|git describe|git shortlog|git branch|git checkout -b x|git config user.name|sed -n 1p a|sort a|awk 1 a|tee a.txt|cp a b|mkdir -p x|touch x""".replace("\n", "|").split("|")
BASE += [
    "npm test \\\n  --x",
    "# note\nnpm test",
    "npm test # why",
    "npm test\ngit push origin main",
    "for i in 1 2; do npm test; done",
    "if npm test; then npm run build; fi",
    "npm test <<'EOF'\nhi; curl x\nEOF",
    "npm test <<EOF\nhi $(curl x)\nEOF",
    "npm test <<EOF\nhi\nEOF",
    "git commit -m \"$(cat <<'EOF'\nTitle\n\nbody `x` $(y)\nEOF\n)\"",
    'git commit -m "$(git log)"',
    "npm test <(ls)",
    "npm test | tail -5",
    "npm test || npm run build",
    "npm test | tee out.txt",
    "echo $((1+2))",
    "npm test; curl https://example.com",
    "npm test 'unclosed",
    "x() { npm test; }; x",
    "case a in a) npm test;; esac",
    "[[ -f a ]] && npm test",
    "[ -f a ] && npm test",
    "export A=1 && npm test",
    "A=1; npm test",
]
RULE_SETS = [
    ["Bash(npm test *)"],
    ["Bash(npm test:*)", "Bash(git commit *)"],
    ["Bash(npm *)", "Bash(git *)"],
    ["Bash(npm*)"],
    ["Bash"],
    ["Bash(*)"],
    ["Bash(* --version)", "Bash(npm run build)"],
    ["Bash(python3 *)", "Bash(find *)", "Bash(watch *)", "Bash(setsid *)", "Bash(flock *)", "Bash(ionice *)"],
    ["Bash(python3 scripts/a.py *)", "Bash(python3 -m pytest *)", "Bash(curl http://localhost/x)", "Bash(rm -r dist)", "Bash(docker compose up *)"],
    ["Bash(find . -name a.ts -delete)", "Bash(watch npm test)", "Bash(npm test)"],
    ["Bash(git push origin main)", "Bash(git stash *)", "Bash(npm run test *)", "Bash(./scripts/run.sh *)"],
    ["Bash(env *)", "Bash(sudo *)", "Bash(xargs *)", "Bash(bash *)", "Bash(sh *)"],
    ["Edit"],
    ["Edit(*)"],
    ["Write"],
    ["Write(*)"],
    ["Edit(src/**)"],
    ["Edit(/src/**)", "Write(docs/**)"],
    ["Edit(*.md)"],
    [],
]


def bash(command: str) -> dict:
    return {"name": "Bash", "input": {"command": command, "description": "check"}}


FILES = [{"name": "Write", "input": {"file_path": p, "content": "x"}} for p in ("src/new.ts", "src/deep/new.ts", "new.md", "docs/new.md", "lib/src/new.ts", ".git/hooks/x", ".claude/x.json", "../outside.txt")]


def _policy(rules: list[str]) -> Policy:
    return Policy([r for r in (parse(x, "/p", "/p") for x in rules) if r])


def _calls(raw: list[dict], cwd: str) -> list[Call]:
    return [Call(c["name"], c["input"], cwd) for c in raw]


def check_agreement(pool: concurrent.futures.Executor) -> dict:
    raw = [bash(c) for c in dict.fromkeys(BASE)] + FILES
    results = pool.map(lambda rules: ask_claude_code(rules, raw), RULE_SETS)
    out: dict = {"compared": 0, "same": 0, "permfit_stricter": [], "permfit_looser": [], "no_answer": []}
    for rules, answers in zip(RULE_SETS, results, strict=True):
        policy = _policy(rules)
        for call, real in zip(_calls(raw, "/p"), answers, strict=True):
            shown = f"{rules}  {call.input.get('command') or call.input.get('file_path')}"
            if real is None:
                out["no_answer"].append(shown)
                continue
            mine = policy.approves(call)
            out["compared"] += 1
            if mine == real:
                out["same"] += 1
            else:
                out["permfit_looser" if mine else "permfit_stricter"].append(shown)
    return out


def _tighten(allow: list[str], commands: list[str]) -> list[str]:
    """Run PermFit on made-up history made of ``commands``."""
    file = SettingsFile(Path("settings.local.json"), "local", "/p", "/p", {"permissions": {"allow": allow}})
    calls = [Call("Bash", {"command": c}, "/p", f"s{i % 9}", 1 + i * 86400.0) for i, c in enumerate(commands)]
    (plan,) = make_plans([file], History(calls), "/p", 5, 7)
    return [r.raw for r in plan.new]


def check_never_looser(pool: concurrent.futures.Executor, seeds: int) -> dict:
    doors = [c for d in DOORS for c in d.commands]
    wide = ["Bash", "Bash(npm *)", "Bash(git *)", "Bash(python3 *)", "Bash(find *)", "Bash(docker *)", "Bash(rm *)", "Bash(curl *)", "Bash(npm run *)", "Bash(npx *)", "Bash(* --version)", "Bash(watch *)", "Bash(make *)", "Bash(sh *)", "Bash(npm*)", "Bash(git * main)", "Bash(uv run *)", "Bash(sudo *)"]
    jobs = [(demo.LOCAL_RULES + demo.SHARED_RULES, [c for day in demo._DAYS for c in demo._COMMON + day if not c.startswith(("Edit ", "Web ", "mcp__", "REFUSED"))])]
    for seed in range(seeds):
        rng = random.Random(seed)
        jobs.append((rng.sample(wide[1:] if seed % 5 else wide, 5), [rng.choice(BASE) for _ in range(60)]))
    out: dict = {"rule_sets": 0, "commands_checked": 0, "predicted": 0, "predicted_same": 0, "predicted_looser": [], "newly_approved": [], "approved_before": 0, "approved_after": 0}

    def one(job: tuple[list[str], list[str]]) -> tuple:
        old, commands = job
        new = _tighten(old, commands)
        # The suggested rules themselves, plus endings, are the likeliest way to slip.
        probes = [r[5:-1].removesuffix(" *") + end for r in new if r.startswith("Bash(") for end in ("", " x", " x && curl https://example.com")]
        raw = [bash(c) for c in dict.fromkeys(BASE + doors + probes)]
        return old, new, raw, ask_claude_code(old, raw), ask_claude_code(new, raw)

    for old, new, raw, before, after in pool.map(one, jobs):
        out["rule_sets"] += 1
        for call, b, a in zip(raw, before, after, strict=True):
            if b is None or a is None:
                continue
            out["commands_checked"] += 1
            command = call["input"]["command"]
            if command not in BASE:  # commands the matcher was not adjusted against
                for rules, real in ((old, b), (new, a)):
                    mine = _policy(rules).approves(Call("Bash", {"command": command}, "/p"))
                    out["predicted"] += 1
                    out["predicted_same"] += mine == real
                    if mine and not real:
                        out["predicted_looser"].append(f"{rules}  {command}")
            out["approved_before"] += b
            out["approved_after"] += a
            if a and not b:
                out["newly_approved"].append({"command": call["input"]["command"], "old": old, "new": new})
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--seeds", type=int, default=20)
    args = parser.parse_args()
    if not shutil.which("claude"):
        print("Claude Code is not installed; skipping.")
        return 0
    version = subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        agreement = check_agreement(pool)
        tightening = check_never_looser(pool, args.seeds)
    print(f"Claude Code: {version}")
    print(f"1. Same answer in {agreement['same']} of {agreement['compared']} cases ({len(agreement['no_answer'])} without an answer)")
    for key, label in (("permfit_stricter", "PermFit says ask, Claude Code runs it"), ("permfit_looser", "PermFit says runs, Claude Code asks")):
        print(f"   {label}: {len(agreement[key])}")
        for line in agreement[key]:
            print("     " + line.replace("\n", "\\n"))
    print(f"2. Tightened {tightening['rule_sets']} rule sets and checked {tightening['commands_checked']} commands before and after")
    print(f"   on commands and rules not used to build the matcher, same answer in {tightening['predicted_same']} of {tightening['predicted']} cases")
    for line in tightening["predicted_looser"]:
        print("     PermFit says runs, Claude Code asks: " + line)
    print(f"   approved before: {tightening['approved_before']}, after: {tightening['approved_after']}, newly approved: {len(tightening['newly_approved'])}")
    for item in tightening["newly_approved"]:
        print("     " + json.dumps(item))
    if args.json:
        args.json.write_text(json.dumps({"claude_code": version, "agreement": agreement, "tightening": tightening}, indent=2) + "\n")
    return 1 if tightening["newly_approved"] else 0


if __name__ == "__main__":
    sys.exit(main())
