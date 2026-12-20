#!/usr/bin/env python3
"""Read HEALTH_WORKERS_TOKEN from api.env (dotenv-safe; strips CRLF).

Intended for prod deploy health checks over SSH:
  sudo /opt/mana-guruji/venv/bin/python .../read_health_workers_token.py /etc/mana-guruji/api.env
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from dotenv import dotenv_values

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "/etc/mana-guruji/api.env")
    if not path.is_file():
        print(f"missing api.env: {path}", file=sys.stderr)
        return 1
    raw = dotenv_values(path).get("HEALTH_WORKERS_TOKEN") or ""
    token = raw.strip()
    if not token:
        print("HEALTH_WORKERS_TOKEN unset or empty", file=sys.stderr)
        return 1
    if not _TOKEN_RE.fullmatch(token):
        print("HEALTH_WORKERS_TOKEN contains unsafe characters", file=sys.stderr)
        return 1
    print(token, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())