"""read_health_workers_token.py — dotenv-safe token for prod SSH health."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "linux" / "read_health_workers_token.py"


def test_reads_strips_and_validates_hex_token(tmp_path: Path) -> None:
    env = tmp_path / "api.env"
    env.write_text("HEALTH_WORKERS_TOKEN=ab12cd34\r\n", encoding="utf-8")
    out = subprocess.check_output([sys.executable, str(SCRIPT), str(env)], text=True)
    assert out == "ab12cd34"


def test_rejects_empty(tmp_path: Path) -> None:
    env = tmp_path / "api.env"
    env.write_text("HEALTH_WORKERS_TOKEN=\n", encoding="utf-8")
    proc = subprocess.run([sys.executable, str(SCRIPT), str(env)], capture_output=True, text=True)
    assert proc.returncode != 0