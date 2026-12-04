#!/usr/bin/env python3
"""Repo-side deploy preflight (G1/G2). Exit 1 if required code/bootstrap artifacts missing."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def check_g1_engine() -> None:
    text = _read(ROOT / "app/db/engine.py")
    if "prepare_threshold" not in text or "connect_args" not in text:
        raise SystemExit("G1 FAIL: app/db/engine.py missing connect_args prepare_threshold")
    if re.search(r"prepare_threshold\s*:\s*None", text) is None and re.search(
        r"['\"]prepare_threshold['\"]\s*:\s*None", text
    ) is None:
        raise SystemExit("G1 FAIL: engine.py prepare_threshold=None not found")


def check_g1_sweep() -> None:
    text = _read(ROOT / "app/workers/sweep.py")
    if re.search(r"prepare_threshold\s*=\s*None", text) is None:
        raise SystemExit("G1 FAIL: sweep.get_connection() missing prepare_threshold=None")


def check_g3_sql_migrate_manifest() -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    from sql_migrate_manifest import build_sql_migrate_steps, verify

    verify()
    if not build_sql_migrate_steps():
        raise SystemExit("G3 FAIL: empty sql migrate step list")


def check_prod_workflow_no_setup_python_on_self_hosted() -> None:
    """actions/setup-python cannot install arm64 on OL9 self-hosted runners (cache-1)."""
    path = ROOT / ".github" / "workflows" / "deploy-prod.yml"
    if not path.is_file():
        raise SystemExit("CI FAIL: .github/workflows/deploy-prod.yml missing")
    text = _read(path)
    # Rough job blocks: top-level "  <id>:" under jobs:
    job_re = re.compile(
        r"^  ([\w-]+):\n(.*?)(?=^  [\w-]+:\n|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    for job_id, block in job_re.findall(text):
        runs_on_m = re.search(r"^\s*runs-on:\s*(.+)$", block, re.MULTILINE)
        if not runs_on_m:
            continue
        runs_on = runs_on_m.group(1)
        if "ubuntu" in runs_on and "self-hosted" not in runs_on:
            continue
        if "self-hosted" not in runs_on and "PROD_RUNNER_LABELS" not in runs_on:
            continue
        if "setup-python" in block:
            raise SystemExit(
                f"CI FAIL: job {job_id!r} is self-hosted but uses setup-python "
                "(use PROD_VENV_DIR + ci_self_hosted_python_prepare.sh)"
            )
        if "./.github/actions/" in block and "actions/checkout" not in block:
            raise SystemExit(
                f"CI FAIL: job {job_id!r} uses a local composite action without checkout "
                "(self-hosted prod jobs use PROD_REPO_DIR on disk — inline run steps instead)"
            )


def check_g2_bootstrap() -> None:
    bootstrap = ROOT / "scripts/bootstrap.sh"
    if not bootstrap.is_file():
        raise SystemExit("G2 FAIL: scripts/bootstrap.sh missing")
    btext = bootstrap.read_text(encoding="utf-8")
    if "bootstrap_puja_migrate_role" not in btext:
        raise SystemExit("G2 FAIL: bootstrap.sh must call bootstrap_puja_migrate_role.py")
    sql = _read(ROOT / "scripts/bootstrap_puja_migrate_role.sql")
    if "puja_migrate" not in sql:
        raise SystemExit("G2 FAIL: bootstrap_puja_migrate_role.sql missing puja_migrate")
    py = _read(ROOT / "scripts/bootstrap_puja_migrate_role.py")
    if "ALTER DEFAULT PRIVILEGES" not in py:
        raise SystemExit("G2 FAIL: bootstrap_puja_migrate_role.py missing default privileges")


def main() -> int:
    check_g1_engine()
    check_g1_sweep()
    check_prod_workflow_no_setup_python_on_self_hosted()
    check_g2_bootstrap()
    check_g3_sql_migrate_manifest()
    print("deploy_preflight_repo: G1 + G2 + G3 + prod workflow self-hosted Python OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
