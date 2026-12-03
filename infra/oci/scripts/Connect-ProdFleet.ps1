# SSH to prod fleet via OCI Bastion (Hyderabad).
#
# Prereq: Active Bastion session OCID in prod-bastion.config.ps1 (copy from .example).
#
# Usage:
#   .\infra\oci\scripts\Connect-ProdFleet.ps1 cache-1
#   .\infra\oci\scripts\Connect-ProdFleet.ps1 app-1
#
# cache-1: Bastion → cache IP (session target).
# db-*: Bastion → cache-1 → db (Managed SSH session cannot -W to other data IPs).
# app-*: Bastion → cache-1 → app (deploy key on cache; NSG SSH-DEP).

param(
    [Parameter(Position = 0, Mandatory = $true)]
    [ValidateSet("cache-1", "app-1", "app-2", "db-1", "db-2")]
    [string]$HostName
)

$ErrorActionPreference = "Stop"

$ScriptDir = $PSScriptRoot
$ConfigPath = Join-Path $ScriptDir "prod-bastion.config.ps1"
if (-not (Test-Path $ConfigPath)) {
    throw "Missing $ConfigPath — copy prod-bastion.config.ps1.example and set ProdBastionSessionOcid."
}
. $ConfigPath

if ([string]::IsNullOrWhiteSpace($ProdBastionSessionOcid) -or $ProdBastionSessionOcid -match "REPLACE_ME") {
    throw "Set ProdBastionSessionOcid in prod-bastion.config.ps1 (from Console → Bastion → Sessions)."
}
if ($ProdBastionSessionOcid -match "ocid1\.bastion\.oc1\.") {
    throw @"
ProdBastionSessionOcid is the BASTION resource OCID (Details tab), not a session.

Fix: Bastion → mana-guruji-prod-bastion → Sessions → open Session-... (Active)
     Copy the SESSION OCID (starts with ocid1.bastionsession.oc1...)
     Or use ⋮ → Copy SSH command (uses session id in the ProxyCommand user@host).
"@
}
if ($ProdBastionSessionOcid -notmatch "bastionsession") {
    throw "ProdBastionSessionOcid should contain 'bastionsession' (Managed SSH session OCID)."
}
if (-not (Test-Path $ProdSshPrivateKey)) {
    throw "Private key not found: $ProdSshPrivateKey"
}

$FleetIps = @{
    "cache-1" = "10.50.2.144"
    "db-1"    = "10.50.2.157"
    "db-2"    = "10.50.2.246"
    "app-1"   = "10.50.1.167"
    "app-2"   = "10.50.1.207"
}

$CacheIp = $FleetIps["cache-1"]
$TargetIp = $FleetIps[$HostName]
$BastionUserAtHost = "${ProdBastionSessionOcid}@${ProdBastionHost}"

$ProxyInner = "ssh -i `"$ProdSshPrivateKey`" -W %h:%p -p 22 $BastionUserAtHost"
$ProxyArg = "ssh -i `"$ProdSshPrivateKey`" -o ProxyCommand=`"$ProxyInner`" -p 22 ${ProdSshUser}@${TargetIp}"

$HopKey = if ($ProdHopPrivateKeyOnCache) { $ProdHopPrivateKeyOnCache } else { "~/.ssh/id_ed25519_prod_deploy" }

$AppHosts = @("app-1", "app-2")
$DbHosts = @("db-1", "db-2")

if ($HostName -in $AppHosts) {
  # Laptop → Bastion → cache-1 → app-N (deploy key on cache; see PROD_RUNNER_CACHE1_INSTALL.md §4)
  $RemoteCmd = "ssh -i $HopKey -o StrictHostKeyChecking=accept-new -o BatchMode=no ${ProdSshUser}@${TargetIp}"
  & ssh -i $ProdSshPrivateKey -o "ProxyCommand=$ProxyInner" -p 22 "${ProdSshUser}@${CacheIp}" -t $RemoteCmd
  exit $LASTEXITCODE
}

if ($HostName -in $DbHosts) {
  # Managed SSH session is bound to cache-1 — hop to db with laptop key on cache (or ssh-agent -A).
  $DbHopKey = if ($ProdDbHopPrivateKeyOnCache) { $ProdDbHopPrivateKeyOnCache } else { "~/.ssh/id_laptop_bootstrap" }
  $RemoteCmd = "if [ ! -f $DbHopKey ]; then echo 'Missing $DbHopKey on cache-1 — copy laptop id_ed25519 (chmod 600). See PROD_PHASE_D_STEP_BY_STEP.md'; exit 1; fi; ssh -i $DbHopKey -o StrictHostKeyChecking=accept-new -o BatchMode=no ${ProdSshUser}@${TargetIp}"
  & ssh -i $ProdSshPrivateKey -o "ProxyCommand=$ProxyInner" -p 22 "${ProdSshUser}@${CacheIp}" -t $RemoteCmd
  exit $LASTEXITCODE
}

if ($HostName -ne "cache-1") {
  throw "Unsupported host: $HostName"
}

& ssh -i $ProdSshPrivateKey -o "ProxyCommand=$ProxyInner" -p 22 "${ProdSshUser}@${CacheIp}"
exit $LASTEXITCODE