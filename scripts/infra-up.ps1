# Start lightweight local PostgreSQL 18 (pgvector) + Redis 8 inside WSL2 Ubuntu.
# Keeps WSL2 awake with a 0% CPU sleep handle until scripts\infra-down.ps1 is run.
$ErrorActionPreference = "Stop"

$pidFile = Join-Path $PSScriptRoot ".wsl-infra.pid"

if (Test-Path $pidFile) {
    $existingPid = Get-Content $pidFile -ErrorAction SilentlyContinue
    if ($existingPid -and (Get-Process -Id $existingPid -ErrorAction SilentlyContinue)) {
        Write-Host "WSL2 local infra keep-alive is already running (PID $existingPid)."
    } else {
        Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
    }
}

if (-not (Test-Path $pidFile)) {
    $proc = Start-Process -FilePath "wsl.exe" -ArgumentList "-d", "Ubuntu", "--", "sleep", "infinity" -WindowStyle Hidden -PassThru
    Set-Content -Path $pidFile -Value $proc.Id
    Start-Sleep -Seconds 2
}

wsl -d Ubuntu -u root -- bash -c "systemctl start postgresql redis-server && pg_isready -h 127.0.0.1 -p 5432 && redis-cli ping"
Write-Host "Local infra READY: PostgreSQL (127.0.0.1:5432 + pgvector) & Redis (127.0.0.1:6379)."
