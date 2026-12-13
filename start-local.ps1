param(
    [ValidatePattern('^[A-Za-z0-9_.-]+$')]
    [string]$Avd = 'Kakeibo_API_35',
    [switch]$Cloud,
    [switch]$Light
)
$ErrorActionPreference = 'Stop'
$local = Join-Path $PSScriptRoot 'dev/local'
foreach ($tool in 'docker', 'python', 'flutter') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "Missing $tool in PATH. See dev/local/README.md."
    }
}
$adb = & "$local/get-adb.ps1"

function Find-DemoEmulator {
    $devices = & $adb devices
    if ($LASTEXITCODE -ne 0) { throw 'Cannot list Android devices with ADB.' }
    foreach ($line in $devices) {
        if ($line -notmatch '^(emulator-\d+)\s+device\s*$') { continue }
        $serial = $Matches[1]
        $names = @(& $adb -s $serial emu avd name)
        if ($LASTEXITCODE -eq 0 -and $names -and $names[0].Trim() -ceq $Avd) {
            return $serial
        }
    }
}

Write-Host '[1/4] Checking Docker Desktop'
# Windows PowerShell 5.1 treats redirected stderr as a terminating error
# under Stop. Let the exit code decide whether Docker Desktop needs starting.
& {
    $ErrorActionPreference = 'Continue'
    docker info --format '{{.ServerVersion}}' 2>$null
}
if ($LASTEXITCODE -ne 0) {
    docker desktop start --timeout 120
    if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop and retry.' }
}

Write-Host '[2/4] Starting local Supabase and FastAPI'
$options = @('start')
if (-not $Light) { $options += '--ai' }
if ($Cloud) { $options += '--cloud' }
python -X utf8 "$local/demo.py" @options
if ($LASTEXITCODE -ne 0) { throw 'Local backend startup failed. See the error above.' }

Write-Host "[3/4] Checking Android emulator $Avd"
$device = Find-DemoEmulator
if (-not $device) {
    flutter emulators --launch $Avd
    if ($LASTEXITCODE -ne 0) { throw "Cannot launch $Avd. Check 'flutter emulators' and use -Avd." }
}
$deadline = [DateTime]::UtcNow.AddMinutes(3)
do {
    if (-not $device) { $device = Find-DemoEmulator }
    if ($device) {
        $booted = & $adb -s $device shell getprop sys.boot_completed
        if ($LASTEXITCODE -eq 0 -and "$booted".Trim() -eq '1') { break }
    }
    if ([DateTime]::UtcNow -ge $deadline) { throw "Timed out waiting for $Avd. Check 'flutter devices'." }
    Start-Sleep -Seconds 2
    $device = $null
} while ($true)
# On a cold boot, Android can report boot_completed before networking is ready.
for ($attempt = 1; $attempt -le 3; $attempt++) {
    try {
        & "$local/check-android.ps1" -Device $device -Ai:(-not $Light)
        break
    } catch {
        if ($attempt -eq 3) { throw }
        Write-Warning "Android check failed: $($_.Exception.Message) Retrying in 3s."
        Start-Sleep -Seconds 3
    }
}

Write-Host "[4/4] Launching Kakeibo Zen on $device"
& "$local/run-app.ps1" -Device $device -Detach
