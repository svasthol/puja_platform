# Wrap terraform init/plan/apply with timestamped logs under environments/production/.
# Terraform writes progress to stderr; do not use $ErrorActionPreference Stop on the pipeline.
#
# Usage:
#   . .\infra\oci\scripts\Set-OciConfig.ps1
#   .\infra\oci\scripts\Invoke-ProdTerraform.ps1 -Action plan -PlanFile phase-a.tfplan
#   .\infra\oci\scripts\Invoke-ProdTerraform.ps1 -Action apply -PlanFile phase-a.tfplan
param(
    [ValidateSet("init", "validate", "plan", "apply", "output")]
    [string]$Action = "plan",
    [string]$PlanFile = "",
    [switch]$AutoApprove
)

$ProdDir = Join-Path $PSScriptRoot "..\terraform\environments\production" | Resolve-Path
$Ts = Get-Date -Format "yyyyMMdd-HHmmss"
$LogDir = Join-Path $ProdDir "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogPath = Join-Path $LogDir "terraform-$Action-$Ts.log"

function Invoke-TerraformLogged {
    param([scriptblock]$Command)
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $Command 2>&1
        $output | Tee-Object -FilePath $LogPath
        if ($LASTEXITCODE -ne 0) {
            throw "terraform exited with code $LASTEXITCODE (see $LogPath)"
        }
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

Push-Location $ProdDir
try {
    switch ($Action) {
        "init" {
            Invoke-TerraformLogged { terraform init -no-color }
        }
        "validate" {
            Invoke-TerraformLogged { terraform validate -no-color }
        }
        "plan" {
            if ($PlanFile) {
                Invoke-TerraformLogged { terraform plan -no-color "-out=$PlanFile" }
            } else {
                Invoke-TerraformLogged { terraform plan -no-color }
            }
        }
        "apply" {
            if (-not $PlanFile) { throw "apply requires -PlanFile (saved plan) OR re-run plan after interrupt" }
            if ($AutoApprove) {
                Invoke-TerraformLogged { terraform apply -no-color -auto-approve $PlanFile }
            } else {
                Invoke-TerraformLogged { terraform apply -no-color $PlanFile }
            }
        }
        "output" {
            Invoke-TerraformLogged { terraform output -no-color }
        }
    }
    Write-Host "Log saved: $LogPath"
} finally {
    Pop-Location
}