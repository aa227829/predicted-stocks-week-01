"""Sandbox entrypoint for predicted-stocks-week-01 (program/v1, Python 3.13, stdlib only).

What this file does, in one sentence: inside the make.fun sandbox it moves
the week's prediction file, PREDICTED.json, from the bot directory into the
output directory, and nothing else. It places no orders, reads no market
data, and talks to no API; the sandbox has no network and env_secrets is
false, so there is nothing here that could trade even by accident.

Real trading happens outside the sandbox, on our own machine. There,
run-bot.sh takes one of three modes -- open, mid, or close -- reads the
predicted.gg API key out of register.json and the submitted entry's short
commit out of commit8.txt, exports them (plus the config and state paths)
as environment variables, and hands the mode to bot.py. bot.py then does
the actual work against https://api.predicted.gg: open places the first
batch of entries, mid tops up names that are still above their 10-day
average, and close liquidates everything at the final close.

Environment variables this entrypoint honours:

- MAKEFUN_BOT_DIR: where PREDICTED.json is read from (defaults to /bot,
  the repository root inside the sandbox).
- MAKEFUN_OUTPUT_DIR: where PREDICTED.json is written to (defaults to
  /output). The directory is created if it does not exist yet.

Exit codes: 0 when the file was validated and copied, 1 when anything
went wrong (missing file, broken JSON, or a failed copy).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    try:
        raw = src.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"PREDICTED.json could not be read from {bot_dir}: {exc}", file=sys.stderr)
        return 1
    try:
        json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"PREDICTED.json in {bot_dir} is not valid JSON ({exc}); refusing to copy a broken prediction file", file=sys.stderr)
        return 1
    try:
        shutil.copyfile(src, dst)
    except OSError as exc:
        print(f"PREDICTED.json could not be copied from {bot_dir}: {exc}", file=sys.stderr)
        return 1
    print(f"PREDICTED.json copied to {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
