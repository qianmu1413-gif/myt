param(
  [string]$BaseUrl = $(if ($env:CODEX_API_BASE_URL) { $env:CODEX_API_BASE_URL } else { 'http://43.155.218.15:8317/v1' }),
  [string]$ApiKey = $env:OPENAI_API_KEY,
  [string]$Model = 'gpt-5.4',
  [string]$ReasoningEffort = 'medium',
  [switch]$KeepChatGptAuth,
  [switch]$NoRestart
)

$ErrorActionPreference = 'Stop'

if ([string]::IsNullOrWhiteSpace($ApiKey)) {
  throw "请先通过 -ApiKey 参数或 OPENAI_API_KEY 环境变量提供 API Key。"
}

function Backup-IfExists {
  param(
    [Parameter(Mandatory = $true)][string]$Path,
    [Parameter(Mandatory = $true)][string]$Suffix
  )

  if (Test-Path -LiteralPath $Path) {
    $backup = "$Path.$Suffix"
    Move-Item -LiteralPath $Path -Destination $backup -Force
    return $backup
  }

  return $null
}

$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$codexHome = Join-Path $HOME '.codex'
$configPath = Join-Path $codexHome 'config.toml'
$authPath = Join-Path $codexHome 'auth.json'
$modelsCachePath = Join-Path $codexHome 'models_cache.json'

if (-not (Test-Path -LiteralPath $codexHome)) {
  throw "Codex home not found: $codexHome"
}

$headers = @{
  Authorization = "Bearer $ApiKey"
}

Write-Host "[1/6] Testing /models ..."
$models = Invoke-RestMethod -Uri "$BaseUrl/models" -Headers $headers -Method Get -TimeoutSec 20
if (-not $models.data) {
  throw "API /models returned no models."
}

if (-not ($models.data | Where-Object { $_.id -eq $Model })) {
  $available = ($models.data | Select-Object -ExpandProperty id) -join ', '
  throw "Model '$Model' not found. Available: $available"
}

Write-Host "[2/6] Testing /responses ..."
$responseHeaders = @{
  Authorization = "Bearer $ApiKey"
  'Content-Type' = 'application/json'
}
$body = @{
  model = $Model
  input = 'Reply with exactly: pong'
} | ConvertTo-Json
$response = Invoke-RestMethod -Uri "$BaseUrl/responses" -Headers $responseHeaders -Method Post -Body $body -TimeoutSec 30
$outputText = @($response.output)[0].content[0].text
if ($outputText -ne 'pong') {
  throw "API /responses test failed. Expected 'pong', got '$outputText'"
}

Write-Host "[3/6] Writing env-based Codex config ..."
$configBackup = $null
if (Test-Path -LiteralPath $configPath) {
  $configBackup = "$configPath.bak-$timestamp-before-api-mode"
  Copy-Item -LiteralPath $configPath -Destination $configBackup -Force
}

$config = @"
model = "$Model"
model_reasoning_effort = "$ReasoningEffort"

[features]
multi_agent = true

[windows]
sandbox = "elevated"
"@
Set-Content -LiteralPath $configPath -Value $config -Encoding UTF8

$env:OPENAI_API_KEY = $ApiKey
$env:CODEX_API_BASE_URL = $BaseUrl
[Environment]::SetEnvironmentVariable('OPENAI_API_KEY', $ApiKey, 'User')
[Environment]::SetEnvironmentVariable('CODEX_API_BASE_URL', $BaseUrl, 'User')

Write-Host "[4/6] Clearing caches that pin ChatGPT mode ..."
$authBackup = $null
if (-not $KeepChatGptAuth) {
  $authBackup = Backup-IfExists -Path $authPath -Suffix "bak-$timestamp-disabled-for-api-mode"
}
$modelsCacheBackup = Backup-IfExists -Path $modelsCachePath -Suffix "bak-$timestamp-refresh-model-list"

Write-Host "[5/6] Detecting Codex app path ..."
$package = Get-AppxPackage OpenAI.Codex | Select-Object -First 1
if (-not $package) {
  throw "OpenAI Codex app package not found."
}
$codexExe = Join-Path $package.InstallLocation 'app\Codex.exe'
if (-not (Test-Path -LiteralPath $codexExe)) {
  throw "Codex executable not found: $codexExe"
}

Write-Host "[6/6] Prepared."
Write-Host "Config:           $configPath"
if ($configBackup) { Write-Host "Config backup:    $configBackup" }
Write-Host "User OPENAI key:  set"
Write-Host "User API base:    $BaseUrl"
if ($authBackup) { Write-Host "Auth backup:      $authBackup" } else { Write-Host "Auth backup:      kept current ChatGPT auth" }
if ($modelsCacheBackup) { Write-Host "Models backup:    $modelsCacheBackup" }
Write-Host "Codex exe:        $codexExe"

if ($NoRestart) {
  Write-Host "Skipped restart because -NoRestart was set."
  exit 0
}

Write-Host "Restarting Codex ..."
Get-Process -Name Codex -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 2
Start-Process -FilePath $codexExe -WorkingDirectory (Split-Path -Parent $codexExe)
Write-Host "Codex restart command sent."
Write-Host "Open a new thread and check whether the model switcher now lists the API models."
