#!/usr/bin/env bash
# GitHub "Re-run failed jobs" freezes workflow YAML at the original run commit — deploy fixes on main
# will not apply. Require a new workflow_dispatch for prod self-hosted jobs.
set -euo pipefail

attempt="${GITHUB_RUN_ATTEMPT:-1}"
sha="${GITHUB_SHA:-unknown}"

if [[ "${attempt}" -gt 1 ]]; then
  echo "[ci_fresh_workflow_dispatch_only] ERROR: GITHUB_RUN_ATTEMPT=${attempt}" >&2
  echo "  Re-run reuses workflow YAML from commit ${sha} (before any merge you did after the failed run)." >&2
  echo "  Actions → Deploy production → Run workflow → branch **main** → same inputs." >&2
  echo "  Do not use Re-run failed jobs after changing .github/workflows/deploy-prod.yml." >&2
  exit 1
fi

echo "[ci_fresh_workflow_dispatch_only] OK attempt=1 workflow_sha=${sha}"