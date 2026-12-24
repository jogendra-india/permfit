import json
import stat

import pytest

from permfit import demo
from permfit.cli import main
from permfit.redact import MASK, has_secret, redact


def local(root):
    return root / ".claude" / "settings.local.json"


@pytest.mark.parametrize("extra", [[], ["--json"]])
def test_scan_changes_nothing_and_never_shows_a_secret(sample, capsys, tmp_path, extra):
    root, _ = sample
    before = local(root).read_bytes()
    page = tmp_path / "report.html"
    assert main(["scan", str(root), "--html", str(page), *extra]) == 0
    out = capsys.readouterr()
    assert MASK in out.out
    for shown in (out.out, out.err, page.read_text()):
        assert demo.FAKE_TOKEN not in shown
    assert local(root).read_bytes() == before
    if extra:
        assert json.loads(out.out)["doors"]["run"] == {"label": "Run any program or script", "before": True, "after": False}


def test_apply_then_undo(sample, tmp_path, capsys):
    root, config = sample
    path = local(root)
    data = json.loads(path.read_text()) | {"model": "keep me"}
    data["permissions"]["deny"] = ["Bash(git push --force *)"]
    path.write_text(json.dumps(data))
    path.chmod(0o640)
    original = path.read_bytes()
    shared = (root / ".claude" / "settings.json").read_bytes()
    user = (config / "settings.json").read_bytes()

    assert main(["apply", str(root), "--yes"]) == 0
    after = json.loads(path.read_text())
    assert after["model"] == "keep me"
    assert after["permissions"]["deny"] == ["Bash(git push --force *)"]
    assert "Bash(python3 *)" not in after["permissions"]["allow"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert (root / ".claude" / "settings.json").read_bytes() == shared
    assert (config / "settings.json").read_bytes() == user
    (backup,) = (tmp_path / "state" / "permfit" / "backups").iterdir()
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert not [p for p in path.parent.iterdir() if p.name.startswith(".permfit")]

    assert main(["undo", str(root)]) == 0
    assert path.read_bytes() == original
    assert main(["undo", str(root)]) == 1  # nothing left to undo
    capsys.readouterr()


def test_apply_twice_finds_nothing_more(sample, capsys):
    root, _ = sample
    assert main(["apply", str(root), "--yes", "--include-shared", "--include-user"]) == 0
    capsys.readouterr()
    assert main(["apply", str(root), "--yes", "--include-shared", "--include-user"]) == 0
    assert "Nothing to change." in capsys.readouterr().out


def test_undo_leaves_later_edits_alone(sample, capsys):
    root, _ = sample
    main(["apply", str(root), "--yes"])
    local(root).write_text('{"permissions": {"allow": ["Bash(mine)"]}}')
    assert main(["undo", str(root)]) == 1
    assert "Bash(mine)" in local(root).read_text()


def test_apply_without_an_answer_writes_nothing(sample, monkeypatch, capsys):
    root, _ = sample
    before = local(root).read_bytes()
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert main(["apply", str(root)]) == 2
    assert local(root).read_bytes() == before


def test_broken_settings_are_left_alone(sample, capsys):
    root, _ = sample
    local(root).write_text("{ not json")
    assert main(["apply", str(root), "--yes"]) == 2
    assert local(root).read_text() == "{ not json"
    assert "not valid JSON" in capsys.readouterr().err


def test_no_settings(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert main(["scan", str(tmp_path)]) == 2
    assert "permfit demo" in capsys.readouterr().err


def test_odd_history_lines_are_skipped(sample, capsys):
    root, config = sample
    folder = next((config / "projects").iterdir())
    (folder / "odd.jsonl").write_text('{"tool_use"\n[1,"tool_use"]\n{"message":{"content":"\\"tool_use\\""}}\n{"message":{"content":[{"type":"tool_use","name":"Bash","input":"x"}]}}\n\x00\n')
    assert main(["scan", str(root)]) == 0
    assert "1 history lines could not be read" in capsys.readouterr().out


def test_demo(capsys):
    assert main(["demo"]) == 0
    assert "made-up" in capsys.readouterr().out


@pytest.mark.parametrize(
    "text",
    [
        f"curl -H 'Authorization: Bearer {demo.FAKE_TOKEN}' x",
        "PGPASSWORD=hunter2 psql",
        "DB_PASSWORD='s3cretpass' ./run",
        "curl https://user:passw0rd@example.com",
        "tool --api-key abcdef123456",
        "curl -H 'X-Api-Key: abcdef123456' x",
        "export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE",
    ],
)
def test_secrets_are_found(text):
    assert has_secret(text)
    assert redact(redact(text)) == redact(text)


@pytest.mark.parametrize("text", ["npm run test *", "TOKEN=$TOKEN ./run", "curl -H 'Authorization: Bearer $TOKEN' x", "git commit -m 'rename token field'", "tool --token *", "curl http://localhost:3000/a@b", "python3 tokenizer.py --tokens=5"])
def test_ordinary_text_is_not_a_secret(text):
    assert not has_secret(text)
