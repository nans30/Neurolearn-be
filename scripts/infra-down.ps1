# Stop lightweight local WSL2 infra and release RAM back to Windows.
$pidFile = Join-Path $PSScriptRoot ".wsl-infra.pid"

if (Test-Path $pidFile) {
    $existingPid = Get-Content $pidFile -ErrorAction SilentlyContinue
    if ($existingPid) {
        Stop-Process -Id $existingPid -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
}

wsl --shutdown
Write-Host "Local WSL2 infra stopped and RAM released."
