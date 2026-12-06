# Shared helpers for deploy/host/*.ps1 (Windows, Docker Desktop: W1). Dot-sourced, never run.
# Mirrors deploy/host/lib.sh: reads only the .env keys a script needs (never sources the file),
# builds the compose command, runs the frozen `amber.deployment.cli` commands inside api, writes
# host-fact JSON (UTF-8 without BOM: the Python readers reject a BOM). No policy here.
# NOT EXECUTED in development (no PowerShell on the build machine); written for Windows
# PowerShell 5.1 and PowerShell 7.

# 'Continue', not 'Stop': Windows PowerShell 5.1 turns a native command's stderr under `2>$null`
# into a terminating error with 'Stop'. Every native call checks $LASTEXITCODE instead.
$ErrorActionPreference = 'Continue'
Set-StrictMode -Version 3.0

$script:AmberRepo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$script:AmberDeploy = Join-Path $script:AmberRepo 'deploy'
$script:EnvFile = if ($env:AMBER_ENV_FILE) { $env:AMBER_ENV_FILE } else { Join-Path $script:AmberDeploy '.env' }
$script:ConsoleUrl = 'http://127.0.0.1:3000'

function Stop-Amber([int]$Code, [string]$Message) {
    [Console]::Error.WriteLine("$($script:ScriptName): $Message")
    exit $Code
}

# The value of $Key: the environment when set, else the last `KEY=` line of the env file with one
# pair of surrounding quotes removed. $null when absent.
function Get-AmberEnv([string]$Key) {
    $fromEnv = [Environment]::GetEnvironmentVariable($Key)
    if ($fromEnv) { return $fromEnv }
    if (-not (Test-Path -LiteralPath $script:EnvFile)) { return $null }
    $value = $null
    foreach ($line in [System.IO.File]::ReadAllLines($script:EnvFile)) {
        if ($line -match "^\s*(export\s+)?$([regex]::Escape($Key))=(.*)$") {
            $value = $Matches[2].Trim()
        }
    }
    if ($null -ne $value -and $value.Length -ge 2) {
        $q = $value[0]
        if (($q -eq '"' -or $q -eq "'") -and $value[-1] -eq $q) { $value = $value.Substring(1, $value.Length - 2) }
    }
    return $value
}

function Get-RequiredEnv([string]$Key) {
    $value = Get-AmberEnv $Key
    if (-not $value -or $value.StartsWith('<')) {
        Stop-Amber 2 "set $Key in $($script:EnvFile) (deploy/.env.example has the template)"
    }
    return $value
}

function Get-AmberHome {
    $home_ = Get-RequiredEnv 'AMBER_HOME'
    if (-not [System.IO.Path]::IsPathRooted($home_)) { Stop-Amber 2 'AMBER_HOME must be an absolute path' }
    return $home_.TrimEnd('\', '/')
}

function Get-ComposeArgs {
    return @('compose', '-f', (Join-Path $script:AmberDeploy 'private.yml'), '--env-file', $script:EnvFile)
}

# Runs docker compose with $Arguments; returns only the exit code (output goes to the host, not
# the pipeline, so the caller gets a number).
function Invoke-Compose([string[]]$Arguments) {
    $all = (Get-ComposeArgs) + $Arguments
    & docker @all | Out-Host
    return $LASTEXITCODE
}

# The frozen interface: exit 0/1/2 as documented by amber.deployment.cli.
# Returns @{Code; Output (stdout lines)}; stderr goes to the console.
function Invoke-AmberCli([string[]]$Arguments) {
    $all = (Get-ComposeArgs) + @('exec', '-T', 'api', 'python', '-m', 'amber.deployment.cli') + $Arguments
    $out = @(& docker @all)
    return [pscustomobject]@{ Code = $LASTEXITCODE; Output = $out }
}

function Get-UtcNow {
    return (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
}

function Write-AtomicUtf8([string]$Path, [string]$Text) {
    $tmp = Join-Path (Split-Path -Parent $Path) (".{0}.{1}" -f (Split-Path -Leaf $Path), $PID)
    [System.IO.File]::WriteAllText($tmp, $Text, (New-Object System.Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

# compose_ps.json {ts, services} and runtime.json {ts, runtime} (same shapes as hostfacts.sh).
# runtime is docker_desktop_wsl2 only when the Docker kernel is a WSL2 kernel; otherwise no
# Runtime value fits and the file is removed (RT-10 then fails closed). Returns $true when every
# file for this host was written.
function Write-HostFacts([string]$AmberHome) {
    $dir = Join-Path $AmberHome 'hostfacts'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $ok = $true
    $kernel = & docker info --format '{{.KernelVersion}}' 2>$null
    $runtimeFile = Join-Path $dir 'runtime.json'
    if ($LASTEXITCODE -eq 0 -and "$kernel" -match 'microsoft') {
        Write-AtomicUtf8 $runtimeFile ('{{"ts": "{0}", "runtime": "docker_desktop_wsl2"}}' -f (Get-UtcNow))
    } elseif (Test-Path -LiteralPath $runtimeFile) {
        Remove-Item -LiteralPath $runtimeFile -Force
    }
    $all = (Get-ComposeArgs) + @('ps', '--format', 'json')
    $lines = & docker @all 2>$null
    if ($LASTEXITCODE -ne 0) {
        [Console]::Error.WriteLine('compose_ps.json not written (docker compose ps failed)')
        return $false
    }
    $text = (@($lines) | Where-Object { "$_".Trim() -ne '' }) -join "`n"
    if ($text -eq '') { $services = '[]' }
    elseif ($text.TrimStart().StartsWith('[')) { $services = $text }
    elseif ($text.TrimStart().StartsWith('{')) { $services = '[' + ((@($lines) | Where-Object { "$_".Trim() -ne '' }) -join ', ') + ']' }
    else {
        [Console]::Error.WriteLine('compose_ps.json not written (unexpected docker compose ps output)')
        return $false
    }
    Write-AtomicUtf8 (Join-Path $dir 'compose_ps.json') ('{{"ts": "{0}", "services": {1}}}' -f (Get-UtcNow), $services)
    return $ok
}
