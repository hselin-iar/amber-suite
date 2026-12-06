# make private-down for Windows, Docker Desktop (W1; DOC3-private_deployment §P.3.10): stop the
# stack. There is no host rule and no refresher on Windows.
# Exit: 0 stopped, 1 docker compose down failed, 2 a setting is missing.
# NOT EXECUTED in development (no PowerShell on the build machine).
$script:ScriptName = 'private-down.ps1'
. (Join-Path $PSScriptRoot 'lib.ps1')

$null = Get-AmberHome
if ((Invoke-Compose @('down')) -ne 0) { Stop-Amber 1 'docker compose down failed' }
exit 0
