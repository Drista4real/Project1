# Resolve the same Android SDK for startup and standalone connectivity checks.
$ErrorActionPreference = 'Stop'
$adb = Get-Command adb.exe -ErrorAction SilentlyContinue
if ($adb) { return $adb.Source }
$properties = Join-Path $PSScriptRoot '../../frontend/android/local.properties'
$sdk = $env:ANDROID_HOME
if (-not $sdk) { $sdk = $env:ANDROID_SDK_ROOT }
if (Test-Path -LiteralPath $properties) {
    $line = Get-Content -LiteralPath $properties | Where-Object { $_ -like 'sdk.dir=*' } | Select-Object -First 1
    if ($line) { $sdk = $line.Substring(8).Replace('\\', '\').Replace('\:', ':') }
}
if ($sdk) {
    $path = Join-Path $sdk 'platform-tools/adb.exe'
    if (Test-Path -LiteralPath $path -PathType Leaf) { return $path }
}
throw 'Cannot find adb.exe. Set ANDROID_HOME or add platform-tools to PATH.'
