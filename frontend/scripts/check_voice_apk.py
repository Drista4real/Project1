"""Check the Android build against the repository's pinned PhoWhisper release."""

import hashlib
import json
import sys
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "assets/flutter_assets/assets/models/phowhisper-tiny/"


def check_apk(apk: Path) -> None:
    manifest = ROOT / "weights/onnx/phowhisper-tiny/manifest.json"
    expected = json.loads(manifest.read_text(encoding="utf-8"))
    with ZipFile(apk) as archive:
        if json.loads(archive.read(PREFIX + "manifest.json")) != expected:
            raise ValueError("APK contains an unexpected PhoWhisper manifest")
        for name, info in expected["artifacts"].items():
            entry = archive.getinfo(PREFIX + name)
            with archive.open(entry) as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if entry.file_size != info["bytes"] or digest != info["sha256"]:
                raise ValueError(f"Invalid PhoWhisper asset in APK: {name}")
            print(f"Verified {name} ({entry.file_size} bytes)")


if __name__ == "__main__":
    check_apk(Path(sys.argv[1]))
