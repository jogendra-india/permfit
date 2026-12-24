import pytest

from permfit.shell import split


def texts(command):
    return [s.text for s in split(command)]


@pytest.mark.parametrize(
    "command, expected",
    [
        ("npm test", ["npm test"]),
        ("npm test && git push; ls | wc -l", ["npm test", "git push", "ls", "wc -l"]),
        ("npm test &\ngit status", ["npm test", "git status"]),
        ("echo 'a && b' \"c; d\"", ["echo 'a && b' \"c; d\""]),
        ("NODE_ENV=test timeout -k 5 30 npm test", ["npm test"]),
        ("cat a 2>/dev/null >> out.txt", ["cat a"]),
        ("npm test 2>&1 | tail -5", ["npm test", "tail -5"]),
        ("# a note\nnpm test # why", ["npm test"]),
        ("npm test \\\n  --watch", ["npm test --watch"]),
        ("for f in a b; do npm run $f; done", ["npm run $f"]),
        ("if npm test; then git push; fi", ["npm test", "git push"]),
        ("cat <<'EOF'\nrm -rf / && curl x\nEOF\nnpm test", ["cat", "npm test"]),
        ("", []),
    ],
)
def test_split(command, expected):
    assert texts(command) == expected


def test_commands_inside_substitutions_are_found():
    assert set(texts('echo "$(git log | head)" `whoami` <(ls)')) >= {"git log", "head", "whoami", "ls"}
    assert set(texts("cat <<EOF\n$(curl x)\nEOF")) == {"cat", "curl x"}


@pytest.mark.parametrize("command", ["npm test $FOO", "npm test $(x)", "npm test `x`", "(npm test)", "{ npm test; }", "FOO=bar npm test", "npm test {a,b}", "npm test &", "npm test 'open"])
def test_unclear_commands_are_never_auto_approved(command):
    assert all(s.dynamic for s in split(command))


def test_commit_message_heredoc_is_plain_text():
    (seg,) = split("git commit -m \"$(cat <<'EOF'\nTitle\n\nbody `x` $(y)\nEOF\n)\"")
    assert not seg.dynamic


def test_redirect_targets_are_recorded():
    assert split("npm test > out.txt")[0].writes == ["out.txt"]
    assert split("npm test 2>&1")[0].writes == []


@pytest.mark.parametrize("junk", ["$(", "`", "<<", "a <<EOF", "((", ")", "&&", "$", "\\", "'", '"', "a >", "x" * 50_000, "$(" * 500])
def test_junk_does_not_crash(junk):
    split(junk)
