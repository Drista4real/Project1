"""TC23: add the TLS gateway to an initialized disposable API stack."""

import os
from pathlib import Path
import subprocess
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def main():
    if os.environ.get("E2E_LOCAL") != "true":
        raise SystemExit("TC23 requires an explicitly enabled local test stack")
    for path in [".env.ci", ".certs.ci/server.crt", ".certs.ci/server.key"]:
        if not (ROOT / path).is_file():
            raise SystemExit("Generate disposable credentials and TLS files first")

    project = "tc23-" + uuid4().hex[:12]
    prefix = [
        "docker", "compose", "-f", "compose.yaml", "-p", project,
        "--env-file", ".env.ci", "--profile", "postman",
    ]

    def compose(*args, capture=False):
        return subprocess.run(
            [*prefix, *args], cwd=ROOT, check=True, text=True,
            stdout=subprocess.PIPE if capture else None,
        ).stdout

    def policy():
        result = compose(
            "exec", "-T", "db", "psql", "-XAt", "-U", "supabase_admin",
            "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-c",
            "SELECT oid FROM pg_policy WHERE polrelid='public.profiles'::regclass "
            "AND polname='profiles_select_own'", capture=True,
        ).strip()
        if not result.isdigit():
            raise RuntimeError("Expected one profiles_select_own policy")
        return result

    start = ("up", "--detach", "--wait", "--wait-timeout", "240")
    try:
        compose(*start, "--build", "api")
        before = policy()
        compose(*start, "postman-gateway")
        if policy() != before:
            raise RuntimeError("The original policy was replaced")
        print("TC23 PASS: gateway healthy, original policy preserved", flush=True)
    finally:
        compose("down", "--volumes", "--remove-orphans")


if __name__ == "__main__":
    main()
