$ErrorActionPreference = "Stop"
if ($PSVersionTable.PSVersion.Major -ge 7) {
    $PSNativeCommandUseErrorActionPreference = $false
}

$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$backendDir = Join-Path $repoRoot "backend"
$frontendDir = Join-Path $repoRoot "mytxt-ui"
$logDir = Join-Path $repoRoot "run-logs"
$pythonExe = Join-Path $backendDir ".venv\Scripts\python.exe"
$frontendOutLog = Join-Path $logDir "frontend.build.out.log"
$frontendErrLog = Join-Path $logDir "frontend.build.err.log"

New-Item -ItemType Directory -Force -Path $logDir | Out-Null

$existing = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique

foreach ($processId in $existing) {
    Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
}

if (-not (Test-Path $pythonExe)) {
    Write-Host "Creating backend virtual environment..." -ForegroundColor Yellow
    Push-Location $backendDir
    python -m venv .venv
    Pop-Location
}

Push-Location $backendDir

& $pythonExe -c "import fastapi, uvicorn" *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing backend dependencies..." -ForegroundColor Yellow
    & $pythonExe -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) {
        Pop-Location
        throw "Backend dependency installation failed."
    }
}

if (-not (Test-Path (Join-Path $frontendDir "node_modules"))) {
    Write-Host "Installing frontend dependencies..." -ForegroundColor Yellow
    $npmInstallProcess = Start-Process -FilePath "npm.cmd" `
        -ArgumentList "install" `
        -WorkingDirectory $frontendDir `
        -NoNewWindow `
        -Wait `
        -PassThru
    if ($npmInstallProcess.ExitCode -ne 0) {
        Pop-Location
        throw "Frontend dependency installation failed."
    }
}

Write-Host "Building frontend..." -ForegroundColor Yellow
$npmBuildProcess = Start-Process -FilePath "npm.cmd" `
    -ArgumentList "run", "build" `
    -WorkingDirectory $frontendDir `
    -RedirectStandardOutput $frontendOutLog `
    -RedirectStandardError $frontendErrLog `
    -NoNewWindow `
    -Wait `
    -PassThru
if ($npmBuildProcess.ExitCode -ne 0) {
    Pop-Location
    throw "Frontend build failed. Check $frontendErrLog"
}

$outLog = Join-Path $logDir "backend.window.out.log"
$errLog = Join-Path $logDir "backend.window.err.log"

Write-Host "Starting website at http://localhost:8000" -ForegroundColor Green
Write-Host "Logs:" -ForegroundColor Cyan
Write-Host "  $outLog"
Write-Host "  $errLog"
Write-Host "  $frontendOutLog"
Write-Host "  $frontendErrLog"

$process = Start-Process -FilePath $pythonExe `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000" `
    -WorkingDirectory $backendDir `
    -RedirectStandardOutput $outLog `
    -RedirectStandardError $errLog `
    -PassThru

$healthy = $false
for ($attempt = 0; $attempt -lt 20; $attempt++) {
    Start-Sleep -Seconds 1

    try {
        $healthResponse = Invoke-RestMethod -Uri "http://127.0.0.1:8000/health" -TimeoutSec 2
        if ($healthResponse.status -eq "healthy") {
            $healthy = $true
            break
        }
    } catch {
        if ($process.HasExited) {
            break
        }
    }
}

Pop-Location

if (-not $healthy) {
    if (-not $process.HasExited) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    }
    throw "Website failed to start. Check $errLog"
}

Write-Host "Website is running. PID: $($process.Id)" -ForegroundColor Green
