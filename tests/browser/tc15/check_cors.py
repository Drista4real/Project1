"""Run from backend/ without a private .env."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))
from app.main import app
from fastapi.testclient import TestClient

client = TestClient(app)
for method, path in [
    ("GET", "accounts"),
    ("GET", "transactions"),
    ("POST", "transactions"),
    ("DELETE", "transactions/1"),
]:
    origin = "http://127.0.0.1:5173"
    response = client.options(
        "/api/v1/" + path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    print(
        method,
        path,
        response.status_code,
        response.headers.get("access-control-allow-origin"),
    )
    assert (
        response.status_code == 200
        and response.headers["access-control-allow-origin"] == origin
    )
    assert method in response.headers["access-control-allow-methods"]
