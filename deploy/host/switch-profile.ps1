# Host half of the profile switch for Windows, Docker Desktop (PD-22; DOC3-private_deployment
# §P.3.7). Same steps as switch-profile.sh:
#   1. only `private` has a compose file (deploy/private.yml); any other target is refused
#   2. amber.deployment.cli verify-switch in api must exit 0 and print exactly the target
#   3. wait until GET /v1/health (through the console, AMBER_HEALTH_URL) reports active_runs == 0;
#      poll SWITCH_POLL_S (5), give up after SWITCH_WAIT_S (900)
#   4. verify-switch again
#   5. restart: private-down.ps1, then private-up.ps1
# Anything that cannot be read stops the switch with nothing changed.
# Exit: 0 restarted (private-up's own code otherwise), 1 refused, 2 could not read or run,
#       4 runs still active at the deadline.
# NOT EXECUTED in development (no PowerShell on the build machine).
param([Parameter(Position = 0)][string]$Target)
$script:ScriptName = 'switch-profile.ps1'
. (Join-Path $PSScriptRoot 'lib.ps1')

$request = '/var/amber/requests/switch_request.json'
$healthUrl = if ($env:AMBER_HEALTH_URL) { $env:AMBER_HEALTH_URL } else { "$($script:ConsoleUrl)/api/v1/health" }
$waitS = if ($env:SWITCH_WAIT_S) { $env:SWITCH_WAIT_S } else { '900' }
$pollS = if ($env:SWITCH_POLL_S) { $env:SWITCH_POLL_S } else { '5' }

if (-not $Target -or $Target -cnotmatch '^[a-z][a-z0-9_]{1,31}$') { Stop-Amber 2 'usage: switch-profile.ps1 <target_profile_id>' }
if ($waitS -notmatch '^[0-9]+$') { Stop-Amber 2 'SWITCH_WAIT_S must be a non-negative integer' }
if ($pollS -notmatch '^[1-9][0-9]*$') { Stop-Amber 2 'SWITCH_POLL_S must be a positive integer' }
if ($Target -ne 'private') {
    Stop-Amber 1 "no compose file for profile '$Target': deploy/ has only the private stack (private.yml), so the host cannot restart into '$Target'. Switch not performed; the decision stays pending."
}

function Confirm-Switch {
    $result = Invoke-AmberCli @('verify-switch', '--request', $request)
    switch ($result.Code) {
        0 { }
        1 { Stop-Amber 1 'verify-switch refused the request (reason above); switch not performed' }
        default { Stop-Amber 2 "verify-switch could not run (exit $($result.Code)); switch not performed" }
    }
    $lines = @($result.Output)
    if ($lines.Count -ne 1 -or "$($lines[0])".Trim() -cne $Target) {
        Stop-Amber 1 "the recorded request is not for '$Target'; switch not performed"
    }
}

# active_runs from one /v1/health read; $null when it cannot be read.
function Get-ActiveRuns {
    try {
        $response = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 5
        $body = $response.Content | ConvertFrom-Json
    } catch {
        return $null
    }
    if ($null -eq $body -or -not ($body.PSObject.Properties.Name -contains 'active_runs')) { return $null }
    $n = $body.active_runs
    if (-not ($n -is [int] -or $n -is [long]) -or $n -lt 0) { return $null }
    return [long]$n
}

Confirm-Switch
$deadline = (Get-Date).AddSeconds([int]$waitS)
while ($true) {
    $runs = Get-ActiveRuns
    if ($null -eq $runs) { Stop-Amber 2 "cannot read active_runs from $healthUrl; switch not performed" }
    if ($runs -eq 0) { break }
    if ((Get-Date) -ge $deadline) { Stop-Amber 4 "$runs run(s) still active after ${waitS}s; switch not performed" }
    Write-Host "switch-profile: waiting for $runs active run(s) to finish"
    Start-Sleep -Seconds ([int]$pollS)
}
Confirm-Switch

Write-Host "switch-profile: restarting the stack for profile '$Target'"
& (Join-Path $PSScriptRoot 'private-down.ps1')
if ($LASTEXITCODE -ne 0) { Stop-Amber 2 'private-down failed; check the stack by hand' }
& (Join-Path $PSScriptRoot 'private-up.ps1')
exit $LASTEXITCODE
