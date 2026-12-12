param([string]$Device = 'chrome', [switch]$Detach)
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$webDevices = @('chrome', 'edge', 'web-server')
$desktopDevices = @('windows', 'linux', 'macos')
$targetConfig = if ($Device -in $webDevices -or $Device -in $desktopDevices) { 'web' } else { 'android' }
$configPath = Join-Path $PSScriptRoot "runtime/flutter-$targetConfig.json"
if (-not (Test-Path -LiteralPath $configPath)) {
    throw 'Run python dev/local/demo.py start first.'
}
Push-Location (Join-Path $projectRoot 'frontend')
try {
    $options = @('run', '-d', $Device, "--dart-define-from-file=$configPath")
    if ($Device -in $webDevices) { $options += '--web-port=5173' }
    if ($Detach) { $options += '--no-resident' }
    flutter @options
    if ($LASTEXITCODE -ne 0) { throw 'Flutter run failed.' }
} finally { Pop-Location }
