# Windows host zero-egress capture helper (DOC3-private_deployment §P.3.12).
# Holds no policy: drives pktmon + netsh advfirewall logging and exports compose/WSL CIDRs.
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string]$OutDir = "reports\proof_capture",
    [int]$MinFirewallKb = 20480
)

$ErrorActionPreference = "Stop"

function Invoke-Step {
    param([string]$Cmd)
    if ($DryRun) {
        Write-Output "+ $Cmd"
    } else {
        Invoke-Expression $Cmd
    }
}

if (-not $DryRun) {
    New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
}

Invoke-Step "netsh advfirewall set allprofiles logging allowedconnections enable"
Invoke-Step "netsh advfirewall set allprofiles logging droppedconnections enable"
Invoke-Step "netsh advfirewall set allprofiles logging maxfilesize $MinFirewallKb"

Invoke-Step "pktmon filter remove"
Invoke-Step "pktmon filter add -t tcp syn"
Invoke-Step "pktmon filter add -t udp -p 53"
Invoke-Step "pktmon start -c --comp nics"

if (-not $DryRun) {
    Write-Output "Run the target workload now, then press Enter to stop pktmon..."
    $null = Read-Host
}

Invoke-Step "pktmon stop"
Invoke-Step "pktmon etl2txt PktMon.etl -o `"$OutDir\pktmon.txt`""

$fwLog = "$env:windir\system32\logfiles\firewall\pfirewall.log"
if ($DryRun) {
    Write-Output "+ copy $fwLog -> $OutDir\pfirewall.log"
    Write-Output "+ docker network inspect ... + WSL adapter CIDRs -> $OutDir\compose_cidrs.txt"
} else {
    if (Test-Path $fwLog) {
        Copy-Item $fwLog (Join-Path $OutDir "pfirewall.log") -Force
    }
    $subnets = @()
    $nets = docker network ls -q 2>$null
    if ($nets) {
        $subnets += docker network inspect --format "{{range .IPAM.Config}}{{.Subnet}}`n{{end}}" $nets
    }
    $wsl = Get-NetIPAddress -InterfaceAlias "*WSL*" -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object { "$($_.IPAddress)/$($_.PrefixLength)" }
    ($subnets + $wsl) | Where-Object { $_ } | Set-Content (Join-Path $OutDir "compose_cidrs.txt")
}
