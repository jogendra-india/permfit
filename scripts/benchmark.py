#!/usr/bin/env python3
"""Measure how long a scan takes, on made-up sessions of a chosen size.

    python scripts/benchmark.py [--mb 200]

The sessions are generated, so this says something about speed and nothing about
how people really use an agent.
"""

from __future__ import annotations

import argparse
import json
import platform
import resource
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from permfit import demo
from permfit.analyze import analyze
from permfit.history import read
from permfit.settings import discover


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mb", type=int, default=200, help="size of the made-up history")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="permfit-bench-") as name:
        root, config = demo.build(Path(name).resolve())
        folder = next((config / "projects").iterdir())
        # Most of a real session file is text and file contents, not tool calls.
        filler = json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "word " * 800}]}}) + "\n"
        size = calls = number = 0
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        while size < args.mb * 1_000_000:
            with open(folder / f"bench-{number}.jsonl", "w", encoding="utf-8") as out:
                for step in range(400):
                    data = {"command": f"npm run test -- case{step} && git commit -m 'step {number}.{step}'"}
                    stamp = (start + timedelta(hours=number, seconds=step)).isoformat()
                    entry = {"type": "assistant", "cwd": str(root), "sessionId": f"b{number}", "timestamp": stamp}
                    entry["message"] = {"content": [{"type": "tool_use", "id": f"t{number}-{step}", "name": "Bash", "input": data}]}
                    size += out.write(json.dumps(entry) + "\n") + out.write(filler)
                    calls += 1
            number += 1
        began = time.perf_counter()
        history = read(config)
        loaded = time.perf_counter()
        analyze(discover(root, config), history, root)
        ended = time.perf_counter()
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 if sys.platform != "darwin" else 1024 * 1024)
    print(f"{size / 1e6:.0f} MB, {number} sessions, {len(history.calls)} tool calls (made-up)")
    print(f"read {loaded - began:.1f} s, analyse {ended - loaded:.1f} s, peak memory {peak:.0f} MB")
    print(f"Python {platform.python_version()} on {platform.system()} {platform.machine()}")


if __name__ == "__main__":
    main()
