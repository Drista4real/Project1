"""Run API56–67 against the project’s in-memory test fixtures via Newman."""

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[3] / "backend"
# Settings are cached when app.main is imported. None of these endpoints needs LoRA.
if __name__ == "__main__":
    os.environ["CLASSIFIER_WARMUP"] = "false"
sys.path[:0] = [str(BACKEND), str(BACKEND / "tests/unit")]
import test_chat_endpoints as chat
import test_community as feed
import uvicorn
from app.domain.chat import ChatUnavailable
from app.main import app

ROOT = Path(__file__).resolve().parent
REPORT = ROOT / "newman"


class Provider:
    """Provide a deterministic success or an explicit 503 for API67-03."""

    is_mock = False

    async def complete(self, **kw: Any) -> tuple[str, tuple[()]]:
        """Respond without contacting a model provider."""
        if kw["user_input"] == "TV4 unavailable":
            raise ChatUnavailable("TV4 provider unavailable", code="busy", status=503)
        return "Xin chào TV4!", ()


@contextmanager
def local_stack(i: int) -> Iterator[str]:
    """Start one loopback server and discard the fixture after one collection."""
    fixture = (
        feed.community_env.__wrapped__() if i < 62 else chat.client.__wrapped__(None)
    )
    next(fixture)
    if i >= 62:
        service = app.dependency_overrides[chat.get_chat_service]()
        service.model = Provider()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.025)
            if not server.started:
                raise RuntimeError("Local ASGI server did not start")
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(8)
            next(fixture, None)
            app.dependency_overrides.clear()


def main() -> None:
    """Run the selected collections with independent fixtures and JUnit reports."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", type=int, choices=range(56, 68))
    selected = parser.parse_args().api
    REPORT.mkdir(exist_ok=True)
    executable = shutil.which("newman.cmd" if os.name == "nt" else "newman")
    if not executable:
        raise SystemExit("Newman 6 is required")
    bad = []
    for i in [selected] if selected else range(56, 68):
        name = f"API{i}"
        with local_stack(i) as base:
            proc = subprocess.run(
                [
                    executable,
                    "run",
                    str(ROOT / "collections" / (name + ".postman_collection.json")),
                    "--environment",
                    str(ROOT / "TV4.postman_environment.json"),
                    "--env-var",
                    "baseUrl=" + base,
                    "--timeout-request",
                    "12000",
                    "--color",
                    "off",
                    "-r",
                    "cli,junit",
                    "--reporter-junit-export",
                    str(REPORT / (name + ".xml")),
                ],
                capture_output=True,
                check=False,
                timeout=80,
            )
            (REPORT / (name + ".log")).write_bytes(proc.stdout + proc.stderr)
            print(name, proc.returncode, flush=True)
            if proc.returncode:
                bad.append(name)
    if bad:
        raise SystemExit("Failed: " + ", ".join(bad))


if __name__ == "__main__":
    main()
