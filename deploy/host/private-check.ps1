# make private-check for Windows, Docker Desktop (W1; DOC3-private_deployment §P.3.10): rewrite
# compose_ps.json and runtime.json, then amber.deployment.cli check inside api. The check decides.
# Exit: the check's own code: 0 no blocking finding, 1 blocking finding, 2 could not run.
# NOT EXECUTED in development (no PowerShell on the build machine).
$script:ScriptName = 'private-check.ps1'
. (Join-Path $PSScriptRoot 'lib.ps1')

$amberHome = Get-AmberHome
if (-not (Write-HostFacts $amberHome)) {
    [Console]::Error.WriteLine('private-check: some host facts were not written; the check fails closed on them')
}
$result = Invoke-AmberCli @('check')
$result.Output | Out-Host
switch ($result.Code) {
    0 { Write-Host 'private-check: no blocking finding'; exit 0 }
    1 { [Console]::Error.WriteLine('private-check: blocking finding'); exit 1 }
    default { [Console]::Error.WriteLine("private-check: check could not run (exit $($result.Code))"); exit 2 }
}
