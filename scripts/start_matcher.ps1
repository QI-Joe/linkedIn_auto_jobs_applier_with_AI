# Start a separately installed Resume Matcher checkout without changing either repo.
[CmdletBinding()]
param(
    [string]$MatcherRoot = (Join-Path $PSScriptRoot '..\..\Resume-Matcher-hk')
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $MatcherRoot).Path
$backend = Join-Path $root 'apps\backend'
$frontend = Join-Path $root 'apps\frontend'
$logs = Join-Path $root 'jobs\.work'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$node = Join-Path $logs 'node-v26.13.1-win-x64\node.exe'
$next = Join-Path $frontend 'node_modules\next\dist\bin\next'
foreach ($file in @($python, $node, $next)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Missing $file. See markdown/2026-12-23-matcher-runtime.md."
    }
}

function Test-MatcherHealth([int]$Port) {
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/v1/health" -TimeoutSec 3 -MaximumRedirection 0
        return ($health.status -eq 'healthy')
    } catch {
        # The servers may take several seconds to become ready after launch.
        return $false
    }
}

function Start-MatcherComponent([int]$Port, [string]$File, [string[]]$Arguments, [string]$Folder) {
    if (Test-MatcherHealth $Port) {
        Write-Output "Healthy endpoint on $Port, leaving the running service in place."
        return
    }
    $listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    if ($Port -in $listeners.Port) {
        throw "Port $Port already in use. No existing service was stopped."
    }
    $log = Join-Path $logs ("service-{0}-{1}" -f $Port, (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $child = Start-Process -FilePath $File -ArgumentList $Arguments -WorkingDirectory $Folder -PassThru -WindowStyle Hidden -RedirectStandardOutput "$log.out.log" -RedirectStandardError "$log.err.log"
    Write-Output "Starting port $Port (PID $($child.Id))."
    $deadline = (Get-Date).AddMinutes(2)
    while ((Get-Date) -lt $deadline -and -not $child.HasExited) {
        if (Test-MatcherHealth $Port) {
            return
        }
        Start-Sleep -Seconds 1
    }
    throw "No healthy service on $Port. See $log.err.log and $log.out.log."
}

# Only the child processes need these variables. Restore the caller's environment.
$settings = @{
    'LLM_PROVIDER' = 'agent'
    'HOST' = '127.0.0.1'
    'PORT' = '8000'
    'RELOAD' = 'false'
    'FRONTEND_BASE_URL' = 'http://127.0.0.1:3000'
    'BACKEND_ORIGIN' = 'http://127.0.0.1:8000'
    'NEXT_TELEMETRY_DISABLED' = '1'
    'PATH' = "$(Split-Path -Parent $node);$env:PATH"
}
$saved = @{}
try {
    foreach ($key in $settings.Keys) {
        $saved[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, $settings[$key], 'Process')
    }
    Start-MatcherComponent 8000 $python @('-X', 'utf8', '-m', 'app.main') $backend
    $status = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/status' -TimeoutSec 15 -MaximumRedirection 0
    if (-not $status.agent_mode) {
        throw 'The backend is not in agent mode. Check the selected checkout and local settings.'
    }
    [Environment]::SetEnvironmentVariable('PORT', '3000', 'Process')
    Start-MatcherComponent 3000 $node @('node_modules/next/dist/bin/next', 'dev', '--turbopack', '-H', '127.0.0.1', '-p', '3000') $frontend
    Write-Output 'Resume Matcher is ready at http://127.0.0.1:3000/'
} finally {
    foreach ($key in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($key, $saved[$key], 'Process')
    }
}
