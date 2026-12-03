# Push ssh_authorized_keys to running prod fleet instances (in-place API update).
# Use after editing ssh_public_key in terraform.tfvars — do NOT terraform apply instances for key-only changes.
#
# Usage:
#   . .\infra\oci\scripts\Set-OciConfig.ps1
#   .\infra\oci\scripts\Add-ProdFleetSshMetadata.ps1
#
param(
    [string]$TfVarsPath = (Join-Path $PSScriptRoot "..\terraform\environments\production\terraform.tfvars")
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $TfVarsPath)) {
    throw "Missing $TfVarsPath"
}

$content = Get-Content -Raw -LiteralPath $TfVarsPath
if ($content -match 'ssh_public_key\s*=\s*<<-EOKEY\s*\r?\n([\s\S]*?)\r?\nEOKEY') {
    $keysBlock = $Matches[1].TrimEnd()
} elseif ($content -match 'ssh_public_key\s*=\s*"([^"]+)"') {
    $keysBlock = $Matches[1]
} else {
    throw "Could not parse ssh_public_key from terraform.tfvars"
}

$compartmentId = "ocid1.compartment.oc1..aaaaaaaaxwhg7s53pft6uq5rdtdwl5hvk7te5b7rcesf3fylrviliszvchsa"
$hosts = @("app-1", "app-2", "cache-1", "db-1", "db-2")

$metaJson = @{ ssh_authorized_keys = $keysBlock } | ConvertTo-Json -Compress
$metaFile = Join-Path $env:TEMP "oci-prod-ssh-metadata.json"
[System.IO.File]::WriteAllText($metaFile, $metaJson, (New-Object System.Text.UTF8Encoding $false))

Write-Host @"
OCI blocks changing ssh_authorized_keys on running instances (API 400).
Use ONE of:
  A) Console: Compute -> app-1 / app-2 -> Edit -> Add SSH key -> paste deploy .pub from cache
  B) On cache-1: scripts/linux/prod_append_deploy_key_on_apps.sh (one-time laptop key bootstrap)
See spec/plans/PROD_G2_STEP_BY_STEP.md Part D3b.

This script only prints the keys you need to paste:
"@
$keysBlock -split "`n" | ForEach-Object { Write-Host "  $_" }
Write-Host ""
Write-Host "Deploy key (put on app-1 + app-2 only for G2):"
($keysBlock -split "`n" | Select-Object -Last 1)