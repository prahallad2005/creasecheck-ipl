<#
.SYNOPSIS
    Starts both the CreaseCheck FastAPI backend (http://127.0.0.1:8000) and
    the Vite React frontend (http://127.0.0.1:5173) together.
#>
$ErrorActionPreference = "Stop"

Write-Host "Starting CreaseCheck API on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
$apiProc = Start-Process -FilePath "uv" -ArgumentList @("run", "uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", "8000") -PassThru -NoNewWindow

Write-Host "Starting CreaseCheck Web UI on http://127.0.0.1:5173 ..." -ForegroundColor Green
$webProc = Start-Process -FilePath "npm.cmd" -ArgumentList @("run", "dev", "--", "--host", "127.0.0.1", "--port", "5173") -WorkingDirectory (Join-Path $PSScriptRoot "web") -PassThru -NoNewWindow

Write-Host ""
Write-Host "CreaseCheck is starting -> open http://127.0.0.1:5173 in your browser." -ForegroundColor Yellow
Write-Host "Press Ctrl+C to stop both servers." -ForegroundColor DarkGray

try {
    Wait-Process -Id $apiProc.Id, $webProc.Id
} finally {
    if ($apiProc -and -not $apiProc.HasExited) { Stop-Process -Id $apiProc.Id -Force -ErrorAction SilentlyContinue }
    if ($webProc -and -not $webProc.HasExited) { Stop-Process -Id $webProc.Id -Force -ErrorAction SilentlyContinue }
}
