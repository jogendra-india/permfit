from pathlib import Path

import pytest

from permfit import demo
from permfit.analyze import analyze, make_plans
from permfit.doors import open_doors
from permfit.history import History, read
from permfit.narrow import ONE_JOB, SUBCOMMANDS, THIRD_WORD, pattern_for
from permfit.rules import Call, Policy, parse
from permfit.settings import SettingsFile, discover
from permfit.shell import split


def tighten(allow, commands, scope="local", **kw):
    calls = [c if isinstance(c, Call) else Call("Bash", {"command": c}, "/p", f"s{i}", 1 + i * 86400.0) for i, c in enumerate(commands)]
    calls += [Call("Bash", {"command": "true"}, "/p", f"pad{i}", 1 + i * 86400.0) for i in range(9)]
    file = SettingsFile(Path("s.json"), scope, "/p", "/p", {"permissions": {"allow": allow}})
    (plan,) = make_plans([file], History(calls), "/p", kw.get("sessions", 5), kw.get("days", 7))
    return plan


def new(*args, **kw):
    return [r.raw for r in tighten(*args, **kw).new]


def test_unused_rules_go_and_used_rules_stay():
    assert new(["Bash(npm run lint *)", "Bash(npm run old *)"], ["npm run lint -- --fix"]) == ["Bash(npm run lint *)"]


def test_use_inside_a_longer_command_counts():
    assert new(["Bash(npm run lint *)"], ["cd web && FOO=$BAR npm run lint | tail"]) == ["Bash(npm run lint *)"]


def test_a_call_you_refused_does_not_count():
    refused = Call("Bash", {"command": "ssh prod"}, "/p", "s0", 1.0, refused=True)
    assert new(["Bash(ssh *)"], [refused]) == []


@pytest.mark.parametrize(
    "allow, command, expected",
    [
        ("Bash(npm run *)", "npm run test -- -q", ["Bash(npm run test *)"]),
        ("Bash(python3 *)", "python3 scripts/a.py --x", ["Bash(python3 scripts/a.py *)"]),
        ("Bash(python3 *)", "python3 -m pytest -q", ["Bash(python3 -m pytest *)"]),
        ("Bash(python3 *)", "python3 -c 'print(1)'", []),
        ("Bash(python3 *)", "python3 /tmp/a.py", []),
        ("Bash(python3 *)", "python3 ../a.py", []),
        ("Bash(uv run *)", "uv run python -m mypy .", ["Bash(uv run python -m mypy *)"]),
        ("Bash(npx *)", "npx eslint src", ["Bash(npx eslint *)"]),
        ("Bash(gh *)", "gh pr view 3", ["Bash(gh pr view *)"]),
        ("Bash(git *)", "git push origin main", ["Bash(git push origin main)"]),
        ("Bash(curl *)", "curl http://localhost:3000/health", ["Bash(curl http://localhost:3000/health)"]),
        ("Bash(curl *)", "curl http://localhost:3000/?token=abcdefgh12345", []),
        ("Bash(rm *)", "rm -r build/*", []),
        ("Bash(sudo *)", "sudo ls", []),
        ("Bash", "jq .a b.json x.json /etc/x", ["Bash(jq *)"]),
    ],
)
def test_broad_rules_are_narrowed_to_real_use(allow, command, expected):
    assert new([allow], [command, command]) == expected


def test_risky_commands_need_to_be_seen_twice():
    assert new(["Bash(curl *)"], ["curl http://localhost/a"]) == []


def test_other_tools():
    calls = [Call("mcp__git__log", {}, "/p", "a", 1.0), Call("WebFetch", {"url": "https://docs.example.com/x"}, "/p", "a", 1.0), Call("Edit", {"file_path": "/p/a"}, "/p", "a", 1.0)]
    assert new(["mcp__git"], calls) == ["mcp__git__log"]
    assert new(["WebFetch(domain:*)"], calls) == ["WebFetch(domain:docs.example.com)"]
    assert new(["Edit"], calls) == ["Edit(*)"]


def test_what_cannot_be_narrowed_safely_is_left_for_you():
    outside = [Call("Edit", {"file_path": "/etc/hosts"}, "/p", "a", 1.0), Call("WebFetch", {"url": "https://a.org"}, "/p", "a", 1.0)]
    for allow in ("Edit", "WebFetch"):
        plan = tighten([allow], outside)
        assert [r.raw for r in plan.new] == [allow]
        assert plan.findings[0].action == "review"


def test_little_history_removes_nothing_as_unused():
    allow = ["Bash(npm run old *)", "Bash(python3 *)"]
    assert new(allow, [], sessions=50) == allow
    assert new(allow, [], days=50) == allow


def test_secrets_and_dead_rules_go_even_without_history():
    secret = f"Bash(curl -H 'Authorization: Bearer {demo.FAKE_TOKEN}' https://x.example)"
    assert new([secret, "Write(docs/**)", "Bash(ls *)"], [], sessions=50) == ["Bash(ls *)"]


def test_user_rules_are_judged_by_every_project_and_never_lean_on_one(sample):
    root, config = sample
    report = analyze(discover(root, config), read(config), root)
    user = next(p for p in report.plans if p.file.scope == "user")
    assert "Bash(git status)" in [r.raw for r in user.new]


def test_history_of_other_projects_does_not_keep_a_project_rule():
    calls = [Call("Bash", {"command": "npm run x"}, "/other", f"s{i}", 1 + i * 86400.0) for i in range(9)]
    calls += [Call("Bash", {"command": "true"}, "/p", f"t{i}", 1 + i * 86400.0) for i in range(9)]
    file = SettingsFile(Path("s.json"), "local", "/p", "/p", {"permissions": {"allow": ["Bash(npm run x)"]}})
    (plan,) = make_plans([file], History(calls), "/p", 5, 7)
    assert plan.new == []


def test_demo_closes_every_door_and_reports_the_cost(sample):
    root, config = sample
    report = analyze(discover(root, config), read(config), root)
    assert len(report.doors_before) == 7
    assert report.doors_after == {}
    assert report.holdout.tested == 5
    assert report.holdout.extra_prompts > 0  # the cost is shown, not hidden


@pytest.mark.parametrize(
    ("command", "rule"),
    [
        ("pytest -q tests", "pytest *"),
        ("git commit -m x", "git commit *"),
        ("git checkout -b topic", "git checkout -b *"),
        ("git checkout -- .", "git checkout -- ."),
        ("git stash", "git stash"),
        ("git stash drop", "git stash drop"),
        ("git branch -D old", "git branch -D old"),
        ("git fetch origin", "git fetch origin"),
        ("podman run alpine", "podman run alpine"),
        ("hatch run test", "hatch run test *"),
        ("hatch run ./x.sh", "hatch run ./x.sh"),
        ("sometool sync --all", "sometool sync *"),
        ("sometool --all", "sometool --all"),
        ("helm upgrade app", "helm upgrade app"),
        ("npx eslint src", "npx eslint *"),
        ("npx unknown-package", "npx unknown-package"),
        ("bash -c ls", "bash -c ls"),
        ("sudo ls", None),
        ("/tmp/x.sh", None),
    ],
)
def test_smallest_pattern(command, rule):
    (segment,) = split(command)
    assert pattern_for(segment, uses=2) == rule


def test_no_family_opens_a_door_by_itself():
    families = [f"{a} {b}" for a, bs in SUBCOMMANDS.items() for b in bs if (a, b) not in THIRD_WORD]
    families += [f"{a} {b} {c}" for (a, b), cs in THIRD_WORD.items() for c in cs or ()]
    families += sorted(ONE_JOB)
    for family in families:
        assert open_doors(Policy([parse(f"Bash({family} *)", "/p", "/p")]), "/p") == {}, family
