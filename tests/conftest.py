import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from permfit import demo


@pytest.fixture
def sample(tmp_path, monkeypatch):
    """The made-up demo project, with HOME and the backup folder in tmp_path."""
    root, config = demo.build(tmp_path)
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return root, config
