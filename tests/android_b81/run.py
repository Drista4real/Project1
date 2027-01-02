"""B8.1 Android UI regression. Runs against a disposable, local build only."""

import argparse
import csv
import json
import re
import subprocess
import time
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

from device import (
    PACKAGE,
    SERIAL,
    Emulator,
    click,
    dump,
    edits,
    field,
    find,
    key,
    label,
    mid,
    need,
    screen,
    shell,
    strings,
    swipe,
    tap,
    wait,
)
from fixture import TEXT, Wallet, serve

ROOT = Path.cwd()  # start.ps1 runs here even with an external target checkout.
APK = ROOT / "frontend/build/app/outputs/flutter-apk/app-debug.apk"
HERE = Path(__file__).resolve().parent
REVIEW = "Kiểm tra giao dịch"
VIEW = "Xem giao dịch"
APPLY = "Áp dụng thay đổi"
ISSUES = {2: "BR-174", 5: "BR-173"}


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def start():
    shell("am", "force-stop", PACKAGE)
    shell("am", "start", "-n", PACKAGE + "/.MainActivity")
    time.sleep(4)


def home():
    ns = wait("Sổ thu chi", 35)
    if find(ns, "Bỏ qua") is not None:
        click(ns, "Bỏ qua")
        time.sleep(1)
        ns = wait("Sổ thu chi")
    return ns


def quick(restart=True):
    if restart:
        start()
    ns = home()
    plus = next(
        n
        for n in ns
        if n.get("class", "").endswith("Button")
        and not label(n)
        and abs(mid(n)[0] - 360) < 30
        and mid(n)[1] > 1400
    )
    tap(*mid(plus))
    click(wait("Nhập nhanh AI"), "Nhập nhanh AI", True)
    return wait(VIEW)


def post_network(srv):
    return [e for e in srv.events if e["method"] == "POST"]


def ingested(srv):
    return [(r["path"].split("/")[-1], r["status"]) for r in post_network(srv)]


def login(wallet):
    ns = wait("Đăng nhập")
    for index, value in enumerate([wallet.email, wallet.password]):
        field = edits(ns)[index]
        tap(*mid(field))
        time.sleep(1.5)
        if not any(n.get("focused") == "true" for n in edits(dump())):
            raise AssertionError("Form focus failed")
        shell("input", "text", value)
        time.sleep(0.45)
        if not any(len(n.get("text", "")) == len(value) for n in edits(dump())):
            raise AssertionError("Form input failed")
        key("KEYCODE_BACK")
        time.sleep(0.9)
        ns = dump()
    click(ns, "Đăng nhập")
    return home()


class Runner:
    def __init__(self, out, em, wallet, srv, app_sha):
        self.app_sha = app_sha
        self.out, self.em, self.wallet, self.srv = out, em, wallet, srv

    def snap(self, name, ns=None):
        if ns is None:
            ns = dump()
        screen(self.folder / (name + ".png"))
        save(self.folder / (name + ".json"), strings(ns))
        return ns

    def fill(self, ns, keyboard=True):
        self.em.rpc("setClipboard", field(1, TEXT.encode("utf8")))
        time.sleep(1)
        click(ns, "Dán")
        time.sleep(0.6)
        if keyboard:
            tap(*mid(edits(ns)[0]))
            time.sleep(1.35)
        ns = dump()
        check(TEXT in strings(ns), "Vietnamese input was not pasted")
        check(need(ns, VIEW).get("enabled") == "true", "Preview not enabled")
        if keyboard:
            check(
                "mInputShown=true" in shell("dumpsys", "input_method"), "IME not open"
            )
        return ns

    def card(self, amount, ns=None):
        if ns is None:
            ns = wait("Chưa lưu")
        if find(ns, "Sửa giao dịch") is None:
            swipe()
            ns = dump()
        self.snap("draft", ns)
        for text in ("Chưa lưu", "1 giao dịch", "Sửa giao dịch"):
            need(ns, text)
        need(ns, amount, True)
        return ns

    def preview(self, ns, expected):
        need(ns, REVIEW)
        need(ns, expected, True)
        need(ns, "chưa được lưu", True)
        key("KEYCODE_BACK")
        time.sleep(0.75)

    def ui01(self):
        ns = quick(False)
        tap(*mid(edits(ns)[0]))
        time.sleep(1.2)
        shell("input", "keyevent", "62", "62", "62")
        time.sleep(0.45)
        key("KEYCODE_BACK")
        time.sleep(0.6)
        ns = self.snap("spaces")
        check(label(edits(ns)[0]) == "   ", "Input did not contain exactly 3 spaces")
        check(
            need(ns, VIEW).get("enabled") == "false",
            "Preview was enabled for whitespace",
        )
        check(
            not post_network(self.srv) and "Chưa lưu" not in strings(ns),
            "Unexpected request or draft",
        )

    def ui02(self):
        ns = self.snap("keyboard", self.fill(quick()))
        click(ns, VIEW)
        deadline = time.monotonic() + 6
        while True:
            ns = dump()
            first = find(ns, REVIEW) is not None or find(ns, "Chưa lưu") is not None
            if first or time.monotonic() >= deadline:
                break
            time.sleep(0.25)
        self.snap("first", ns)
        self.rec["first_tap_opened"] = first
        check(ingested(self.srv) == [("text", 200)], "First tap must submit API44 once")
        if not first:
            click(ns, VIEW)
            ns = self.snap("retry", wait(REVIEW))
        if find(ns, REVIEW) is not None:
            self.preview(ns, "65000")
        self.card("65.000")
        check(
            first, "BR-174: first tap with keyboard open received HTTP 200 but no draft"
        )

    def ui03(self):
        ns = wait("Sửa giao dịch")
        click(ns, "Sửa giao dịch")
        ns = wait(APPLY)
        need(ns, "65000", True)
        tap(*mid(edits(ns)[0]))
        time.sleep(1.45)
        shell("input", "keyevent", "123")
        shell("input", "keyevent", *(["67"] * 12))
        shell("input", "text", "60000")
        time.sleep(0.55)
        self.snap("amount")
        key("KEYCODE_BACK")
        time.sleep(0.8)
        ns = dump()
        check(label(edits(ns)[0]) == "60000", "Amount input failed")
        need(ns, "Ăn uống & Đi chợ", True)
        click(ns, APPLY)
        time.sleep(0.8)
        ns = self.card("60.000")
        need(ns, "Ăn uống & Đi chợ", True)
        check(not post_network(self.srv), "Edit must not persist")

    def ui04(self):
        ns = wait("Lưu 1 giao dịch")
        need(ns, "60.000", True)
        click(ns, "Lưu 1 giao dịch")
        ns = home()
        click(ns, "Sổ thu chi")
        ns = self.snap("ledger", wait("60.000"))
        need(ns, "40.000", True)
        check(
            ingested(self.srv) == [("transactions", 201)],
            "Expected exactly one POST 201",
        )

    def record(self, ns):
        click(ns, "Ghi âm")
        time.sleep(1.7)
        screen(self.folder / "recording.png")
        self.em.play(HERE / "vi0.wav")
        ns = wait(REVIEW, 45)
        self.snap("review", ns)
        self.preview(ns, "65000")
        self.card("65.000")

    def ui05(self):
        self.record(quick())
        calls = post_network(self.srv)
        check(ingested(self.srv) == [("text", 200)], "Expected local ASR and one API44")
        transcript = calls[0]["text"]
        self.rec["transcript"] = transcript
        check(
            "ăn trưa" in transcript.lower(), "BR-173: wrong transcript: " + transcript
        )

    def ui06(self):
        shell("am", "force-stop", PACKAGE)
        name = next(
            x
            for x in shell("run-as", PACKAGE, "ls", "files").splitlines()
            if re.fullmatch(r"phowhisper-[0-9a-f]{64}", x)
        )
        folder = "files/" + name
        mode = shell("run-as", PACKAGE, "stat", "-c", "%a", folder)
        check(re.fullmatch(r"[0-7]{3}", mode), "Unexpected directory mode")
        shell("run-as", PACKAGE, "chmod", "000", folder)
        try:
            self.record(quick())
        finally:
            shell("run-as", PACKAGE, "chmod", mode, folder)
        check(
            ingested(self.srv) == [("audio", 200), ("text", 200)],
            "Expected API45 then API44",
        )
        check(
            post_network(self.srv)[1]["allow_cloud"] is False,
            "allow_cloud must be false",
        )

    def ui07(self):
        click(quick(), "Ghi âm")
        ns = wait("Dừng ghi âm")
        self.snap("silent", ns)
        click(ns, "Dừng ghi âm")
        ns = self.snap("empty", wait("Nhập thủ công"))
        need(ns, "Không thu được tiếng nói", True)
        check(
            not post_network(self.srv) and "Chưa lưu" not in strings(ns),
            "Unexpected voice request or draft",
        )

    def choose(self, ns, cancel=False):
        click(ns, "Ảnh hóa đơn")
        click(wait("Chọn ảnh có sẵn"), "Chọn ảnh có sẵn", True)
        time.sleep(1)
        picker = self.snap("chooser", wait("B8.png"))
        if cancel:
            key("KEYCODE_BACK")
        else:
            click(picker, "B8.png,", True)
        time.sleep(1)

    def ui08(self):
        self.choose(quick())
        ns = self.snap("review", wait(REVIEW))
        need(ns, "12/12/2026", True)
        self.preview(ns, "60000")
        card = self.card("60.000")
        need(card, "12/12/2026", True)
        check(ingested(self.srv) == [("receipt", 200)], "Expected one successful API46")

    def ui09(self):
        self.choose(quick())
        ns = self.snap("unavailable", wait("Nhập thủ công"))
        need(ns, "Không thể đọc hóa đơn", True)
        check(
            ingested(self.srv) == [("receipt", 503)] and "Chưa lưu" not in strings(ns),
            "Expected API46 503 and no draft",
        )

    def ui10(self):
        click(self.fill(quick(), False), VIEW)
        self.preview(wait(REVIEW), "65000")
        before = self.card("65.000")
        old = label(need(before, "65.000", True))
        swipe(False)
        ns = self.snap("text", wait("Ảnh hóa đơn"))
        need(ns, TEXT)
        start = len(self.srv.events)
        self.choose(ns, True)
        after = self.snap("after", wait("Ảnh hóa đơn"))
        need(after, TEXT)
        swipe()
        ns = self.snap("draft-after")
        need(ns, old)
        need(ns, "Chưa lưu")
        check(
            not self.srv.events[start:] and ingested(self.srv) == [("text", 200)],
            "Cancelling should not upload, save, or change the preview",
        )

    def case(self, n):
        cid = f"UI05-{n:02d}"
        self.folder = self.out / cid
        self.folder.mkdir()
        self.srv.case = n
        self.srv.events = []
        self.rec = rec = {
            "case": cid,
            "start": now(),
            "app": self.app_sha,
            "status": "Passed",
            "issue": ISSUES.get(n, ""),
        }
        print(cid, "started", flush=True)
        def problem(stage, exc):
            if rec["status"] == "Passed" or not isinstance(exc, AssertionError):
                rec["status"] = "Failed" if isinstance(exc, AssertionError) else "Error"
            detail = f"{stage}: {type(exc).__name__} {str(exc)[:220]}"
            rec["message"] = (rec.get("message", "") + " | " + detail).lstrip(" |")

        ready = False
        try:
            rec["before"] = self.wallet.state()
            initial = rec["before"]["api"]
            check(initial["balance"] == 100000 and not initial["rows"], "Wallet was not reset")
            ready = True
            getattr(self, f"ui{n:02d}")()
        except Exception as exc:
            problem("case", exc)
            try:
                screen(self.folder / "unexpected.png")
            except Exception as capture_error:
                problem("screenshot", capture_error)
            try:
                save(self.folder / "unexpected.json", strings(dump()))
            except Exception as read_error:
                problem("UI dump", read_error)

        rec["network"] = self.srv.events.copy()
        try:
            rec["after"] = self.wallet.state()
            state = rec["after"]["api"]
            if ready and n == 4:
                check(
                    state["balance"] == 40000
                    and len(state["rows"]) == 1
                    and state["rows"][0][1:] == [60000, "expense"],
                    "Unexpected transaction or wallet balance",
                )
            elif ready:
                check(rec["before"] == rec["after"], "Unexpected persistent change")
        except Exception as exc:
            problem("wallet", exc)

        # Never delete a row inherited from a previous failed case.
        if ready and n == 4 and rec.get("after", {}).get("api", {}).get("rows"):
            try:
                self.wallet.cleanup(rec["after"])
                check(self.wallet.state() == rec["before"], "Cleanup failed")
            except Exception as exc:
                problem("cleanup", exc)
        rec["end"] = now()
        save(self.folder / "record.json", rec)
        print(cid, rec["status"], rec.get("message", ""), ingested(self.srv), flush=True)
        return rec


def export(out, records):
    with (out / "results.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "ID",
                "B8",
                "B8.1",
                "BR",
                "Trước",
                "Sau",
                "Số GD sau",
                "Bắt đầu",
                "Kết thúc",
                "Ghi chú",
            ]
        )
        for r in records:
            before = r.get("before", {}).get("api", {})
            after = r.get("after", {}).get("api", {})
            writer.writerow(
                [
                    r["case"],
                    "Failed" if r["issue"] else "Passed",
                    r["status"],
                    r["issue"],
                    before.get("balance"),
                    after.get("balance"),
                    len(after["rows"]) if "rows" in after else None,
                    r["start"],
                    r["end"],
                    r.get("message", ""),
                ]
            )
    suite = ET.Element(
        "testsuite",
        name="B8.1 Android 15",
        tests=str(len(records)),
        failures=str(sum(r["status"] == "Failed" for r in records)),
        errors=str(sum(r["status"] == "Error" for r in records)),
        skipped="0",
    )
    for r in records:
        secs = (
            datetime.fromisoformat(r["end"]) - datetime.fromisoformat(r["start"])
        ).total_seconds()
        t = ET.SubElement(
            suite, "testcase", name=r["case"], classname="SR_005", time=str(secs)
        )
        if r["status"] != "Passed":
            ET.SubElement(
                t,
                "failure" if r["status"] == "Failed" else "error",
                message=r["message"],
            )
    ET.ElementTree(suite).write(
        out / "junit.xml", encoding="utf-8", xml_declaration=True
    )
    sums = "".join(
        sha256(p.read_bytes()).hexdigest() + "  " + p.relative_to(out).as_posix() + "\n"
        for p in sorted(out.rglob("*"))
        if p.is_file() and p.name != "SHA256SUMS.txt"
    )
    (out / "SHA256SUMS.txt").write_text(sums, encoding="utf8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--app-sha", required=True)
    parser.add_argument("--cases", default="1,2,3,4,5,6,7,8,9,10")
    args = parser.parse_args()
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    check(sha == args.app_sha, "Checkout changed during build")
    nums = [int(n) for n in args.cases.split(",")]
    check(
        nums == sorted(set(nums)) and all(1 <= i <= 10 for i in nums),
        "Use ordered unique case numbers",
    )
    check(
        not set(nums) & {3, 4} or {2, 3, 4} <= set(nums),
        "Run the draft sequence together",
    )
    out = args.output.resolve()
    out.mkdir(parents=True)
    for filename, checksum in {
        "vi0.wav": "7629770571905f5bac373b850266cef38f598504ec9420a0b551b6efbe881bf8",
        "B8.png": "8dbdc9d845f157d880e037c95339ea30f777ad61632fde4720429da19734dd26",
    }.items():
        check(
            sha256((HERE / filename).read_bytes()).hexdigest() == checksum,
            "Fixture changed: " + filename,
        )
    em = Emulator()
    check(shell("getprop", "ro.build.version.sdk") == "35", "API 35 required")
    apk_path = shell("pm", "path", PACKAGE).removeprefix("package:")
    installed = shell("sha256sum", apk_path).split()[0]
    digest = sha256(APK.read_bytes()).hexdigest()
    check(installed == digest, "Installed build differs from APK")
    save(
        out / "run.json",
        {
            "app": sha,
            "device": "TV1_B81",
            "android": 15,
            "sdk": 35,
            "serial": SERIAL,
            "installed_sha256": installed,
            "apk_sha256": digest,
            "host_audio": False,
            "tool": "ADB + UI Automator",
            "cases": nums,
            "operator": "TV1",
            "audio": "vi0.wav",
            "fixtures": ["API45 UI05-06", "API46 UI05-08/09"],
        },
    )
    shell("wm", "size", "720x1700")
    shell("wm", "density", "280")
    srv = serve()
    records = []
    try:
        wallet = Wallet(ROOT)
        check(shell("pm", "clear", PACKAGE) == "Success", "Could not reset test app")
        shell("pm", "grant", PACKAGE, "android.permission.RECORD_AUDIO")
        start()
        login(wallet)
        runner = Runner(out, em, wallet, srv, sha)
        for n in nums:
            records.append(runner.case(n))
        save(out / "final.json", wallet.state())
    finally:
        try:
            export(out, records)
        finally:
            srv.shutdown()
            srv.server_close()
            em.channel.close()
    return int(any(r["status"] != "Passed" for r in records))


if __name__ == "__main__":
    raise SystemExit(main())
