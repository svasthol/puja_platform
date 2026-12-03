#!/usr/bin/env python3
"""Start uvicorn for local dev with Windows-safe loop and sane reload excludes."""
from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]


def main() -> int:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    preflight = subprocess.run(
        [sys.executable, str(_REPO / "scripts" / "dev_startup_preflight.py")],
        cwd=_REPO,
        check=False,
    )
    if preflight.returncode != 0:
        return preflight.returncode

    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
        reload_excludes=[
            ".venv/*",
            "**/.venv/**",
            "admin_ui/**",
            "logs/**",
            "**/__pycache__/**",
        ],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())