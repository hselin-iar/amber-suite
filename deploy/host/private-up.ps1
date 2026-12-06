# make private-up for Windows, Docker Desktop (W1; DOC3-private_deployment §P.3.10).
# The same steps as private-up.sh minus the host rule (RT-10 is skipped: docker_desktop):
#   1. the operator confirms that Docker Desktop "Send usage statistics" and "Automatically check
#      for updates" are off (E14); the answers go to ${AMBER_HOME}\hostfacts\desktop_settings.json
#   2. docker compose up -d --wait
#   3. compose_ps.json and runtime.json once (no refresher on Windows: private-check.ps1 rewrites them)
#   4. amber.deployment.cli check inside api
# Exit: 0 check passed (console URL printed), 1 blocking finding, 2 check could not run or a
#       setting is missing, 3 the stack failed to start.
# NOT EXECUTED in development (no PowerShell on the build machine).
$script:ScriptName = 'private-up.ps1'
. (Join-Path $PSScriptRoot 'lib.ps1')

$amberHome = Get-AmberHome
foreach ($sub in @('hostfacts', 'requests')) {
    New-Item -ItemType Directory -Force -Path (Join-Path $amberHome $sub) | Out-Null
}

Write-Host 'Windows / Docker Desktop: no host egress rule (RT-10 skipped); the zero-egress claim rests on the network-off run plus capture.'
function Read-YesNo([string]$Question) {
    while ($true) {
        $answer = (Read-Host "$Question [y/n]").Trim().ToLowerInvariant()
        if ($answer -eq 'y' -or $answer -eq 'yes') { return $true }
        if ($answer -eq 'n' -or $answer -eq 'no') { return $false }
    }
}
$usageOff = Read-YesNo 'Docker Desktop > Settings > General: is "Send usage statistics" OFF?'
$updatesOff = Read-YesNo 'Docker Desktop > Settings > Software updates: is "Automatically check for updates" OFF?'
$settings = '{{"ts": "{0}", "send_usage_statistics_off": {1}, "automatic_update_check_off": {2}}}' -f `
    (Get-UtcNow), $usageOff.ToString().ToLowerInvariant(), $updatesOff.ToString().ToLowerInvariant()
Write-AtomicUtf8 (Join-Path $amberHome 'hostfacts\desktop_settings.json') $settings
if (-not ($usageOff -and $updatesOff)) {
    [Console]::Error.WriteLine('private-up: Docker Desktop telemetry or update checks are on (E14); recorded in desktop_settings.json')
}

if ((Invoke-Compose @('up', '-d', '--wait')) -ne 0) { Stop-Amber 3 'docker compose up failed' }
if (-not (Write-HostFacts $amberHome)) {
    [Console]::Error.WriteLine('private-up: some host facts were not written; the check fails closed on them')
}

$result = Invoke-AmberCli @('check')
$result.Output | Out-Host
switch ($result.Code) {
    0 { Write-Host "private-up: check passed. Console: $($script:ConsoleUrl)"; exit 0 }
    1 { [Console]::Error.WriteLine('private-up: check found a blocking finding; runs are refused until it is fixed'); exit 1 }
    default { [Console]::Error.WriteLine("private-up: check could not run (exit $($result.Code))"); exit 2 }
}
