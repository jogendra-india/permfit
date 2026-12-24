"""The one promise: whatever the input, the result never allows more than before."""

import random
from pathlib import Path

import pytest

from permfit.analyze import NotTighter, check_not_looser, make_plans
from permfit.doors import DOORS
from permfit.history import History
from permfit.rules import Call, Policy, parse
from permfit.settings import SettingsFile

HEADS = ["npm", "npm run", "npm run test", "git", "git push", "git push origin main", "python3", "python3 scripts/a.py", "find", "find . -delete", "watch", "rm", "rm -r dist", "curl", "docker", "docker compose", "npx", "uv run", "make", "sh"]
TAILS = ["", " *", "*", ":*", " * main", " --version"]
OTHER = ["Bash", "Bash(* --help)", "Edit", "Edit(*)", "Edit(src/**)", "Write", "Read", "WebFetch", "WebFetch(domain:*)", "WebFetch(domain:*.example.com)", "mcp__a", "mcp__a__*", "mcp__a__x", "Write(docs/**)", "mcp__*"]
ARGS = ["", " x", " -r", " --version", " main", " $HOME", " > out.txt", " 'a b'", " *.ts", " && curl https://example.com", " | sh", " -delete", " --token=abcdefgh123", "\nrm -rf x"]


def random_rule(rng):
    return rng.choice(OTHER) if rng.random() < 0.25 else f"Bash({rng.choice(HEADS)}{rng.choice(TAILS)})"


def random_call(rng, i):
    kind = rng.random()
    if kind < 0.75:
        tool, data = "Bash", {"command": rng.choice(HEADS) + rng.choice(ARGS)}
    elif kind < 0.85:
        tool, data = rng.choice(["Edit", "Write", "Read"]), {"file_path": rng.choice(["/p/src/a", "/p/b", "/other/c", "/p/.git/config", "~/.ssh/id"])}
    elif kind < 0.93:
        tool, data = "WebFetch", {"url": rng.choice(["https://example.com", "https://a.example.com/x", "https://b.org"])}
    else:
        tool, data = rng.choice(["mcp__a__x", "mcp__a__y", "mcp__b__x"]), {}
    return Call(tool, data, "/p", f"s{i % 9}", 1 + i * 86400.0, refused=rng.random() < 0.1)


@pytest.mark.parametrize("block", range(10))
def test_random_rules_and_histories(block):
    approved = 0
    for seed in range(block * 40, block * 40 + 40):
        rng = random.Random(seed)
        allow = [random_rule(rng) for _ in range(rng.randint(1, 8))]
        calls = [random_call(rng, i) for i in range(40)]
        file = SettingsFile(Path("s.json"), "local", "/p", "/p", {"permissions": {"allow": allow}})
        (plan,) = make_plans([file], History(calls), "/p", 5, 7)
        old, new = Policy(plan.old), Policy(plan.new)
        fresh = [random_call(rng, i) for i in range(60)]
        fresh += [Call("Bash", {"command": c}, "/p") for d in DOORS for c in d.commands]
        fresh += [Call("Bash", {"command": r.pattern.replace("*", "zz")}, "/p") for r in plan.new if r.is_bash]
        for call in calls + fresh:
            if new.approves(call):
                approved += 1
                assert old.approves(call), (seed, allow, [r.raw for r in plan.new], call)
    assert approved > 100  # the check is worth nothing if nothing is approved


def test_the_guard_refuses_a_looser_rule():
    old = [parse("Bash(npm run test *)")]
    check_not_looser(old, [parse("Bash(npm run test)")])
    with pytest.raises(NotTighter):
        check_not_looser(old, [parse("Bash(npm run *)")])
    with pytest.raises(NotTighter):
        check_not_looser([parse("Bash(find *)")], [parse("Bash(find . -delete)")])


