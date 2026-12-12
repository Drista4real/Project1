param(
    [Parameter(Mandatory)]
    [ValidatePattern('^emulator-[0-9]+$')]
    [string]$Device,
    [switch]$Ai
)
$ErrorActionPreference = 'Stop'
$configPath = Join-Path $PSScriptRoot 'runtime/flutter-android.json'
if (-not (Test-Path -LiteralPath $configPath)) {
    throw 'Run python dev/local/demo.py start first.'
}
$config = Get-Content -Raw -LiteralPath $configPath | ConvertFrom-Json
if ($config.API_BASE_URL -ne 'http://10.0.2.2:18000' -or
    $config.SUPABASE_URL -ne 'http://10.0.2.2:18001') {
    throw 'Unexpected Android demo URLs. Regenerate the local configuration.'
}

$adb = (Get-Command adb.exe -ErrorAction SilentlyContinue).Source
if (-not $adb) {
    $properties = Join-Path $PSScriptRoot '../../frontend/android/local.properties'
    $sdk = $env:ANDROID_HOME
    if (Test-Path -LiteralPath $properties) {
        $line = Get-Content -LiteralPath $properties | Where-Object { $_ -like 'sdk.dir=*' }
        if ($line) { $sdk = $line.Substring(8).Replace('\\', '\').Replace('\:', ':') }
    }
    if (-not $sdk) { throw 'Set ANDROID_HOME or add adb.exe to PATH.' }
    $adb = Join-Path $sdk 'platform-tools/adb.exe'
}
$booted = & $adb -s $Device shell getprop sys.boot_completed
if ($LASTEXITCODE -ne 0 -or "$booted".Trim() -ne '1') {
    throw "Wait for $Device to boot. Check the ID with flutter devices."
}

function Test-DemoEndpoint([int]$Port, [string]$Path, [string]$Field, [string]$Expected) {
    # Keep stdin open briefly. Android toybox nc can exit on EOF before the reply.
    $request = "GET $Path HTTP/1.1\r\nHost: 10.0.2.2:$Port\r\nConnection: close\r\n\r\n"
    $command = "(printf '$request'; sleep 1) | toybox nc -w 5 -W 5 10.0.2.2 $Port"
    $lines = @(& $adb -s $Device shell -T $command)
    if ($LASTEXITCODE -ne 0 -or $lines.Count -lt 2 -or $lines[0] -notmatch '^HTTP/1\.[01] 200 ') {
        throw "$Device cannot reach 10.0.2.2:$Port$Path with HTTP 200. Check Docker and the selected mode."
    }
    # ADB on Windows can insert blank lines between individual HTTP headers.
    $body = ($lines -join "`n") -replace '(?s)\A[^{]*', ''
    if (($body | ConvertFrom-Json).$Field -ne $Expected) {
        throw "Unexpected response from $Path. Expected $Field=$Expected."
    }
    Write-Output "$Device  10.0.2.2:$Port$Path  HTTP 200  $Expected"
}

Test-DemoEndpoint 18000 '/health' 'status' 'ok'
Test-DemoEndpoint 18001 '/auth/v1/health' 'name' 'GoTrue'
if ($Ai) { Test-DemoEndpoint 18000 '/ready/ai' 'status' 'ready' }
