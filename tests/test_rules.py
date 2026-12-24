import pytest

from permfit.rules import Call, Policy, covers, is_dead, parse


def rule(text):
    return parse(text, "/p", "/p")


def runs(rules, command):
    return Policy([rule(r) for r in rules]).approves(Call("Bash", {"command": command}, "/p"))


# Every row was observed with Claude Code 2.1.358.
@pytest.mark.parametrize(
    "allow, command, expected",
    [
        ("Bash(npm test *)", "npm test", True),
        ("Bash(npm test *)", "npm testing", False),
        ("Bash(npm test:*)", "npm test --x", True),
        ("Bash(npm test *)", "npm test && git push origin main", False),
        ("Bash(npm test *)", "timeout 30 npm test", True),
        ("Bash(npm test *)", "/usr/bin/npm test", False),
        ("Bash(npm test *)", "npm test > out.txt", False),
        ("Bash(npm test)", "npm test --x", False),
        ("Bash(npm test)", "npm  test", False),
        ("Bash(npm test *)", "npm  test", True),
        ("Bash(* --version)", "npm --version", True),
        ("Bash(find *)", "find . -name a.ts -delete", False),
        ("Bash(find . -name a.ts -delete)", "find . -name a.ts -delete", True),
        ("Bash(watch *)", "watch npm test", False),
        ("Bash(watch npm test)", "watch npm test", True),
        ("Bash", "find . -delete; (curl x) > /tmp/y", True),
    ],
)
def test_bash_matching(allow, command, expected):
    assert runs([allow], command) is expected


def test_ask_and_deny_win():
    policy = Policy([rule("Bash")], ask=[rule("Bash(git push *)")], deny=[rule("Bash(rm *)")])
    assert policy.approves(Call("Bash", {"command": "npm test"}))
    assert not policy.approves(Call("Bash", {"command": "npm test && git push"}))
    assert not policy.approves(Call("Bash", {"command": "FOO=1 rm x"}))


@pytest.mark.parametrize(
    "allow, tool, path, expected",
    [
        ("Edit", "Edit", "/elsewhere/a", True),
        ("Edit(*)", "Edit", "/elsewhere/a", False),
        ("Edit(*)", "Edit", "/p/src/a", True),
        ("Edit(src/**)", "Write", "/p/src/a", True),
        ("Edit(src/**)", "Edit", "/p/lib/src/a", False),
        ("Edit(/src/**)", "Edit", "/p/src/deep/a", True),
        ("Edit(//tmp/a)", "Edit", "/tmp/a", True),
        ("Edit(*.md)", "Edit", "/p/docs/a.md", True),
        ("Edit(/**)", "Edit", "/p/.git/config", False),
        ("Write(docs/**)", "Write", "/p/docs/a", False),
        ("Read(src/../**)", "Read", "/p/../etc/passwd", False),
    ],
)
def test_file_rules(allow, tool, path, expected):
    assert Policy([rule(allow)]).approves(Call(tool, {"file_path": path}, "/p")) is expected


@pytest.mark.parametrize(
    "allow, url, expected",
    [
        ("WebFetch(domain:example.com)", "https://EXAMPLE.com/a", True),
        ("WebFetch(domain:example.com)", "https://a.example.com", False),
        ("WebFetch(domain:*.example.com)", "https://a.b.example.com", True),
        ("WebFetch(domain:*.example.com)", "https://example.com", False),
        ("WebFetch(domain:example.*)", "https://example.evil.com", False),
        ("WebFetch(domain:example.com)", "https://example.com.evil.org", False),
        ("WebFetch(domain:example.com)", "https://example.com@evil.org", False),
    ],
)
def test_web_rules(allow, url, expected):
    assert Policy([rule(allow)]).approves(Call("WebFetch", {"url": url})) is expected


def test_mcp_rules():
    for allow in ("mcp__github", "mcp__github__*", "mcp__github__get_issue", "mcp__github__get_*"):
        assert Policy([rule(allow)]).approves(Call("mcp__github__get_issue", {}))
        assert not Policy([rule(allow)]).approves(Call("mcp__gitlab__get_issue", {}))


def test_rules_that_never_match():
    for text in ("Write(docs/**)", "Grep(src/**)", "mcp__*", "*", "mcp__github__x(repo:y)"):
        assert is_dead(rule(text)), text
    for text in ("Write", "Write(*)", "mcp__github__*", "Bash(x)", "Edit(docs/**)"):
        assert not is_dead(rule(text)), text


@pytest.mark.parametrize(
    "wide, narrow, expected",
    [
        ("Bash(npm run *)", "Bash(npm run test *)", True),
        ("Bash(npm run *)", "Bash(npm run)", True),
        ("Bash(npm run *)", "Bash(npm *)", False),
        ("Bash(npm run *)", "Bash(npm run*)", False),
        ("Bash(npm*)", "Bash(npm run *)", True),
        ("Bash(git * main)", "Bash(git push *)", False),
        ("Bash(* --version)", "Bash(node --version)", True),
        ("Bash", "Bash(anything *)", True),
        # An exact rule can approve what its wildcard parent never does.
        ("Bash(find *)", "Bash(find . -delete)", False),
        ("Bash(watch *)", "Bash(watch npm test)", False),
        ("Bash(npm *)", "Bash(npm test $FOO)", False),
        ("Bash(npm *)", "Bash(npm test && curl x)", False),
        # Edit(path) covers other tools and shell redirects; Edit(*) does not.
        ("Edit", "Edit(*)", True),
        ("Edit", "Edit(/src/**)", False),
        ("Edit(*)", "Edit", False),
        ("Write", "Edit(*)", False),
        # A domain rule also opens the sandbox to that site; a bare rule does not.
        ("WebFetch", "WebFetch(domain:example.com)", False),
        ("WebFetch(domain:*)", "WebFetch(domain:example.com)", True),
        ("WebFetch(domain:*.example.com)", "WebFetch(domain:example.com)", False),
        ("mcp__github", "mcp__github__get_issue", True),
        ("mcp__github__get_issue", "mcp__github", False),
        ("Write(docs/**)", "Write", False),
    ],
)
def test_covers(wide, narrow, expected):
    assert covers(rule(wide), rule(narrow)) is expected
