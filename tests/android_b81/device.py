"""Small ADB/UI Automator driver for the disposable API 35 emulator."""

import os
import re
import subprocess
import tempfile
import time
import wave
import xml.etree.ElementTree as ET
from pathlib import Path

import grpc

PACKAGE = "com.example.project_one"
SERIAL = "emulator-5584"


def adb(*args, binary=False, timeout=25):
    command = [
        str(Path(os.environ["ANDROID_HOME"]) / "platform-tools" / "adb"),
        "-s",
        SERIAL,
    ]
    p = subprocess.run(
        command + list(map(str, args)),
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if p.returncode:
        raise RuntimeError("ADB failed: " + str(args[0]))
    return p.stdout if binary else p.stdout.decode("utf8", "replace").strip()


def shell(*args):
    return adb("shell", *args)


def tap(x, y):
    shell("input", "tap", int(x), int(y))


def key(code):
    shell("input", "keyevent", code)


def swipe(up=True):
    start, end = (940, 292) if up else (320, 1030)
    shell("input", "swipe", 520, start, 520, end, 440)
    time.sleep(0.42)


def label(node):
    return node.get("text") or node.get("content-desc") or ""


def mid(node):
    x, y, a, b = map(int, re.findall(r"\d+", node.get("bounds")))
    return (x + a) // 2, (y + b) // 2


def dump():
    for _ in range(3):
        xml = adb("exec-out", "uiautomator", "dump", "/dev/tty", binary=True)
        if b"</hierarchy>" in xml:
            block = xml[xml.index(b"<hierarchy") : xml.index(b"</hierarchy>") + 12]
            return list(ET.fromstring(block).iter("node"))
        time.sleep(0.5)
    raise RuntimeError("UI Automator could not read screen")


def strings(nodes):
    return [label(x) for x in nodes if label(x)]


def find(nodes, value, *, partial=False):
    return next(
        (n for n in nodes if (value in label(n) if partial else value == label(n))),
        None,
    )


def need(nodes, value, partial=False):
    result = find(nodes, value, partial=partial)
    if result is None:
        raise AssertionError("Not visible: " + value)
    return result


def click(nodes, value, partial=False):
    tap(*mid(need(nodes, value, partial)))


def edits(nodes):
    return [n for n in nodes if n.get("class", "").endswith("EditText")]


def wait(value, seconds=18):
    stop = time.monotonic() + seconds
    while True:
        curr = dump()
        if find(curr, value, partial=True) is not None:
            return curr
        if time.monotonic() >= stop:
            raise AssertionError("Timeout waiting for " + value)
        time.sleep(0.4)


def screen(dest):
    png = adb("exec-out", "screencap", "-p", binary=True)
    if not png.startswith(b"\x89PNG") or len(png) < 1000:
        raise RuntimeError("Invalid screenshot")
    dest.write_bytes(png)


def varint(n):
    return bytes([128 | (n & 127)]) + varint(n >> 7) if n > 127 else bytes([n])


def field(tag, data):
    return varint((tag << 3) | 2) + varint(len(data)) + data


class Emulator:
    """SDK emulator_controller.proto subset. Keep emulator authorization in memory."""

    def __init__(self):
        if adb("emu", "avd", "name").splitlines()[0] != "TV1_B81":
            raise RuntimeError("Use a fresh TV1_B81 emulator only")
        shell_port = SERIAL.split("-")[1]
        for path in (Path(tempfile.gettempdir()) / "avd" / "running").glob("pid_*.ini"):
            opts = dict(
                line.split("=", 1)
                for line in path.read_text().splitlines()
                if "=" in line
            )
            if (
                opts.get("port.serial") == shell_port
                and opts.get("avd.name") == "TV1_B81"
            ):
                break
        else:
            raise RuntimeError("Start SDK emulator with -grpc-use-token")
        self.channel = grpc.insecure_channel("127.0.0.1:" + str(int(opts["grpc.port"])))
        self.meta = (("authorization", "Bearer " + opts["grpc.token"]),)
        self.api = "/android.emulation.control.EmulatorController/"
        self.rpc("setMicrophoneState", b"")
        if self.rpc("getMicrophoneState", b"") not in (b"", b"\x08\x00"):
            raise RuntimeError("Host microphone must be disabled")

    def rpc(self, method, payload):
        return self.channel.unary_unary(self.api + method)(
            payload, metadata=self.meta, timeout=4
        )

    def play(self, filename):
        with wave.open(str(filename), "rb") as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
                raise ValueError("Expected PCM16 mono")
            rate = wav.getframerate()
            raw = wav.readframes(wav.getnframes())
        fmt = b"\x08" + varint(rate) + b"\x18\x01\x20\x01"

        def packets():
            block = rate // 50 * 2
            start = time.monotonic()
            for offset in range(0, len(raw), block):
                time.sleep(max(0, start + offset / (2 * rate) - time.monotonic()))
                yield field(1, fmt) + field(3, raw[offset : offset + block])

        self.channel.stream_unary(self.api + "injectAudio")(
            packets(), metadata=self.meta, timeout=12
        )
