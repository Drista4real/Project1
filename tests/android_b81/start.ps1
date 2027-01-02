[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$OutputDir,
    [string]$Python = "python",
    [string]$AppRoot = "$PSScriptRoot/../..",
    [switch]$Offline
)
# Run only from a clean, disposable checkout of the target commit.
$ErrorActionPreference = "Stop"
$root = (Resolve-Path -LiteralPath $AppRoot).Path
$projectName = "b81tv1-95d7"
$port = 5584
$serial = "emulator-$port"
$sdk = $env:ANDROID_HOME
$adb = "$sdk/platform-tools/adb.exe"
$emulator = "$sdk/emulator/emulator.exe"
$manager = "$sdk/cmdline-tools/latest/bin/avdmanager.bat"
$envFile = "$root/tests/backend-e2e/.env.ci"
$compose = @("compose","-p",$projectName,"--env-file",$envFile,
    "-f","$root/tests/backend-e2e/compose.yaml","-f","$root/tests/browser/tc15/compose.ci.yaml")
$dest = [IO.Path]::GetFullPath($OutputDir)
$temp = Join-Path ([IO.Path]::GetTempPath()) ("Project1-B81-" + [guid]::NewGuid().ToString("N"))

function Invoke-TestCommand {
    param([string]$Binary, [string[]]$Arguments)
    & $Binary @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE) in $Binary" }
}

function Invoke-TestDevice {
    Invoke-TestCommand $adb (@("-s",$serial) + $args)
}

if (Test-Path -LiteralPath $dest) { throw "Use a new output directory" }
if (Test-Path -LiteralPath $envFile) { throw "Use a clean worktree without .env.ci" }
foreach ($path in @($adb,$manager,$emulator)) {
    if (!(Test-Path -LiteralPath $path)) { throw "Missing SDK tool $path" }
}
Push-Location $root
$old = @{}
foreach ($name in "E2E_LOCAL","ANDROID_USER_HOME","ANDROID_AVD_HOME","ANDROID_EMULATOR_HOME") {
    $old[$name] = [Environment]::GetEnvironmentVariable($name)
}
$ownedStack = $false
$ownedDevice = $false
$ownedEnv = $false
try {
    $appSha = Invoke-TestCommand git @("rev-parse","--verify","HEAD")
    $changes = Invoke-TestCommand git @("status","--porcelain","--untracked-files=normal","--",
        "frontend","backend","tests/backend-e2e","tests/browser/tc15","weights")
    if ($changes) { throw "Use a clean checkout of the target application" }
    Invoke-TestCommand $Python @("-c","import grpc")
    Invoke-TestCommand docker @("info","--format","{{.ServerVersion}}")
    $filter = "label=com.docker.compose.project=$projectName"
    if ((docker ps -aq --filter $filter) -or (docker volume ls -q --filter $filter) -or
        (docker network ls -q --filter $filter)) { throw "Test project already in use" }
    if ((& $adb devices) -match "^$serial\s") { throw "ADB port already occupied" }
    foreach ($n in 18150,18151,18152,5584,5585,8584) {
        if (Get-NetTCPConnection -LocalPort $n -State Listen -ErrorAction SilentlyContinue) {
            throw "Busy test port $n"
        }
    }
    $env:E2E_LOCAL="true"
    Invoke-TestCommand $Python @("tests/backend-e2e/docker/generate_env.py")
    $ownedEnv=$true
    $ownedStack=$true
    Invoke-TestCommand docker ($compose + @("up","--detach","--build","--wait","--wait-timeout","240","api","browser-auth"))
    $anon = ((Get-Content -LiteralPath $envFile | Where-Object { $_.StartsWith("TEST_ANON_KEY=") }) -split "=",2)[1]
    if (!$anon) { throw "No disposable test key" }
    Push-Location frontend
    try {
        $pub = @("pub","get","--enforce-lockfile")
        if ($Offline) { $pub += "--offline" }
        Invoke-TestCommand flutter $pub
        Invoke-TestCommand flutter @("build","apk","--debug","--target-platform","android-x64","--no-pub",
            "--dart-define=API_BASE_URL=http://127.0.0.1:18152",
            "--dart-define=SUPABASE_URL=http://127.0.0.1:18151","--dart-define=SUPABASE_ANON_KEY=$anon")
    } finally {
        Pop-Location
    }
    $env:ANDROID_AVD_HOME="$temp/avd"
    $env:ANDROID_USER_HOME="$temp/home"
    $env:ANDROID_EMULATOR_HOME="$temp/home"
    New-Item -ItemType Directory -Path $env:ANDROID_AVD_HOME,$env:ANDROID_USER_HOME | Out-Null
    "no" | & $manager create avd -n TV1_B81 -k "system-images;android-35;default;x86_64"
    if ($LASTEXITCODE) { throw "AVD creation failed" }
    $config = "$temp/avd/TV1_B81.avd/config.ini"
    $lines = Get-Content $config | Where-Object {
        $_ -notmatch '^(hw.lcd.(width|height|density)|hw.keyboard|hw.ramSize|hw.cpu.ncore|disk.dataPartition.size)\s*='
    }
    Set-Content $config -Encoding ascii -Value ($lines + @("hw.lcd.width=720","hw.lcd.height=1280",
        "hw.lcd.density=320","hw.keyboard=no","hw.ramSize=2560","hw.cpu.ncore=4","disk.dataPartition.size=4G"))
    $proc = Start-Process -FilePath $emulator -ArgumentList "-avd","TV1_B81","-port","5584","-no-window",
        "-no-snapshot","-no-boot-anim","-gpu","swiftshader_indirect","-grpc-use-token","-no-metrics" -WindowStyle Hidden -PassThru
    $ownedDevice=$true
    $deadline=(Get-Date).AddMinutes(5)
    while ((& $adb -s $serial shell getprop sys.boot_completed 2>$null) -ne "1") {
        if ((Get-Date) -gt $deadline -or $proc.HasExited) { throw "Emulator boot failed" }
        Start-Sleep -Seconds 3
    }
    if (!((& $adb -s $serial emu avd name) -match "^TV1_B81")) { throw "Unexpected emulator" }
    Invoke-TestDevice emu grpc 8584
    foreach ($n in 18151,18152) { Invoke-TestDevice reverse "tcp:$n" "tcp:$n" }
    foreach ($k in "window_animation_scale","transition_animation_scale","animator_duration_scale") {
        Invoke-TestDevice shell settings put global $k 0
    }
    Invoke-TestDevice shell input keyevent 82
    Invoke-TestDevice shell settings put secure show_ime_with_hard_keyboard 1
    Invoke-TestDevice shell settings put system screen_off_timeout 7200000
    Invoke-TestDevice install -r -g frontend/build/app/outputs/flutter-apk/app-debug.apk
    Invoke-TestDevice push "$PSScriptRoot/B8.png" /sdcard/Download/B8.png
    Invoke-TestDevice shell am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file:///sdcard/Download/B8.png
    Invoke-TestDevice shell am start -n com.example.project_one/.MainActivity
    Start-Sleep -Seconds 7
    & $Python -X utf8 -u "$PSScriptRoot/run.py" $dest --app-sha $appSha
    $testExit = $LASTEXITCODE
} finally {
    if ($ownedDevice -and ((& $adb -s $serial emu avd name 2>$null) -match "^TV1_B81")) {
        & $adb -s $serial emu kill
        $proc.WaitForExit(25000) | Out-Null
    }
    if ($ownedStack) { & docker @compose down --volumes --remove-orphans }
    if ($ownedEnv -and (Test-Path -LiteralPath $envFile)) { Remove-Item -LiteralPath $envFile }
    foreach ($name in $old.Keys) { [Environment]::SetEnvironmentVariable($name,$old[$name]) }
    Pop-Location
    Write-Host "Temporary emulator files: $temp"
}
exit $testExit
