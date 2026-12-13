"""Exercise the Windows demo entry point without starting real services."""

import shutil
import subprocess
from pathlib import Path

import pytest

SHELL = shutil.which("pwsh") or shutil.which("powershell")
pytestmark = pytest.mark.skipif(not SHELL, reason="PowerShell required")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def launch(tmp_path):
    """Copy the entry point into a sandbox with fake Docker, ADB and Flutter."""
    local = tmp_path / "dev/local"
    local.mkdir(parents=True)
    shutil.copy(ROOT / "start-local.ps1", tmp_path)
    (local / "get-adb.ps1").write_text("'adb.exe'")
    (local / "check-android.ps1").write_text(
        'param($Device,[switch]$Ai) "probe $Device $Ai"\n'
        "if ($Mode -eq 'booting' -and ++$global:probes -eq 1) "
        "{ throw 'Android network starting' }\n"
        "if ($Mode -eq 'unreachable') { throw 'Cannot reach local API' }"
    )
    (local / "run-app.ps1").write_text(
        'param($Device,[switch]$Detach) "app $Device $Detach"'
    )
    (tmp_path / "test.ps1").write_text(
        r"""
param($Mode)
$ErrorActionPreference = 'Stop'
$global:LASTEXITCODE = 0
$global:probes = 0
function Start-Sleep {}
$global:running = $Mode -ne 'cold'
function docker {
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'info' -and $Mode -eq 'cold') {
        $global:LASTEXITCODE = 1
    }
    if ($args[0] -eq 'desktop') { "desktop $args" }
}
function python {
    "backend $args"
    $global:LASTEXITCODE = [int]($Mode -eq 'failed')
}
function flutter {
    "flutter $args"
    $global:running = $true
    $global:LASTEXITCODE = 0
}
function adb.exe {
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'devices') {
        "phone123`tdevice"
        "emulator-5554`tdevice"
        if ($global:running) { "emulator-5560`tdevice" }
    } elseif ($args[2] -eq 'emu') {
        if ($args[1] -eq 'emulator-5560') { 'Kakeibo_API_35' } else { 'Other' }
    } elseif ($args[2] -eq 'shell') { '1' }
}
& ./start-local.ps1 -Cloud:($Mode -eq 'cold') -Light:($Mode -eq 'light')
"""
    )

    def run(mode):
        return subprocess.run(
            [SHELL, "-NoProfile", "-File", "test.ps1", mode],
            cwd=tmp_path,
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
        )

    return run


@pytest.mark.parametrize("mode", ["warm", "cold"])
def test_selects_matching_avd_and_checks_before_launch(launch, mode):
    result = launch(mode)
    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert ("desktop start" in output) == (mode == "cold")
    assert ("--launch Kakeibo_API_35" in output) == (mode == "cold")
    assert "start --ai" in output
    assert ("--cloud" in output) == (mode == "cold")
    assert output.index("probe emulator-5560 True") < output.index(
        "app emulator-5560 True"
    )


def test_light_mode_skips_model_and_cloud(launch):
    result = launch("light")
    assert result.returncode == 0, result.stderr
    assert "--ai" not in result.stdout and "--cloud" not in result.stdout
    assert "probe emulator-5560 False" in result.stdout


@pytest.mark.parametrize("mode", ["failed", "unreachable"])
def test_failed_checks_block_flutter(launch, mode):
    result = launch(mode)
    assert result.returncode != 0
    assert "backend " in result.stdout
    assert "app emulator-" not in result.stdout


def test_retries_until_android_network_is_available(launch):
    result = launch("booting")
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("probe emulator-5560 True") == 2
    assert result.stdout.count("app emulator-5560 True") == 1
