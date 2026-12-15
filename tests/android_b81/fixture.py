"""Disposable local wallet, SQL cross-check and a narrowly scoped media fixture."""

import http.client
import json
import secrets
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen

API = "http://127.0.0.1:18150"
AUTH = "http://127.0.0.1:18151"
TEXT = "ăn trưa 65k"
APP = "ca1352d25d4b78b5e7406381492289f3ba0851e8"
PACKAGE = "com.example.project_one"


def call(url, headers, body=None, method=None):
    data = None if body is None else json.dumps(body).encode()
    with urlopen(Request(url, data, headers, method=method), timeout=20) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


def compose(root):
    return [
        "docker",
        "compose",
        "-p",
        "b81tv1-95d7",
        "--env-file",
        str(root / "tests/backend-e2e/.env.ci"),
        "-f",
        str(root / "tests/backend-e2e/compose.yaml"),
        "-f",
        str(root / "tests/browser/tc15/compose.ci.yaml"),
    ]


class Wallet:
    def __init__(self, root):
        self.root = root
        env = root / "tests/backend-e2e/.env.ci"
        key = next(
            l.split("=", 1)[1]
            for l in env.read_text().splitlines()
            if l.startswith("TEST_ANON_KEY=")
        )
        signup = {"apikey": key, "Content-Type": "application/json"}
        self.email = "b81" + secrets.token_hex(5) + "@example.test"
        self.password = "B81a" + secrets.token_hex(9)
        body = {"email": self.email, "password": self.password}
        call(AUTH + "/auth/v1/signup", signup, body)
        user = call(AUTH + "/auth/v1/token?grant_type=password", signup, body)
        self.headers = {
            "Authorization": "Bearer " + user["access_token"],
            "Content-Type": "application/json",
        }
        (wallet,) = call(API + "/api/v1/accounts", self.headers)
        self.id = int(wallet["id"])
        if float(wallet["balance"]) != 0:
            raise ValueError("Expected empty disposable wallet")
        call(
            API + "/api/v1/manage/accounts/" + str(self.id),
            self.headers,
            {"name": "B81", "balance": "100000"},
            "PATCH",
        )

    def state(self):
        (wallet,) = call(API + "/api/v1/accounts", self.headers)
        rows = call(API + "/api/v1/transactions?limit=100", self.headers)
        if isinstance(rows, dict):
            rows = rows.get("items", rows.get("transactions"))
        db = subprocess.check_output(
            compose(self.root)
            + [
                "exec",
                "-T",
                "db",
                "psql",
                "-U",
                "postgres",
                "-d",
                "postgres",
                "-Atc",
                f"""select json_build_object('wallet', a.id, 'balance', a.balance,
            'rows', (select coalesce(json_agg(json_build_array(id,amount,transaction_type)
            order by id),'[]') from public.transactions where account_id=a.id))
            from public.accounts a where a.id={self.id}""",
            ],
            timeout=20,
        )
        sql = json.loads(db)
        api = {
            "wallet": wallet["id"],
            "balance": float(wallet["balance"]),
            "rows": sorted(
                [[r["id"], float(r["amount"]), r["transaction_type"]] for r in rows]
            ),
        }
        if sql != api or api["wallet"] != self.id:
            raise AssertionError("Different API and SQL state")
        return {"api": api, "sql": sql, "match": True}

    def cleanup(self, state):
        if len(state["api"]["rows"]) != 1:
            raise AssertionError("Expected exactly one test transaction")
        tid, amount, kind = state["api"]["rows"][0]
        if (amount, kind) != (60000, "expense"):
            raise AssertionError("Refusing to delete unknown row")
        call(
            API + "/api/v1/transactions/" + str(int(tid)), self.headers, method="DELETE"
        )


class Gateway(BaseHTTPRequestHandler):
    """Forward to A8 only. Never log headers, media bytes or session credentials."""

    def log_message(self, *args):
        pass

    def handle_api(self):
        path = self.path.split("?")[0]
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        trace = {"method": self.command, "path": path, "size": len(raw), "source": "A8"}
        if not path.startswith("/api/v1/"):
            self.send_error(404)
            return
        if path.endswith(("/audio", "/receipt")):
            trace["source"] = "fixture"
            if path.endswith("/audio") and self.server.case == 6 and raw:
                status, data = 200, {"text": TEXT}
            elif path.endswith("/receipt") and self.server.case == 8 and raw:
                status, data = (
                    200,
                    {
                        "drafts": [
                            {
                                "text": "Hóa đơn B8",
                                "normalized_text": "hóa đơn b8",
                                "amount": 60000,
                                "transaction_type": "expense",
                                "category": "Ăn uống & Đi chợ",
                                "confidence": 1.0,
                                "source": "receipt",
                                "warnings": [],
                                "occurred_on": "2026-12-12",
                            }
                        ]
                    },
                )
            else:
                status, data = (
                    503,
                    {
                        "detail": "Không thể đọc hóa đơn lúc này. Hãy thử lại hoặc nhập thủ công."
                    },
                )
            out = json.dumps(data, ensure_ascii=False).encode()
            trace["response"] = data
        else:
            if path.endswith("/ingestion/text"):
                req = json.loads(raw)
                trace.update(text=req.get("text"), allow_cloud=req.get("allow_cloud"))
            conn = http.client.HTTPConnection("127.0.0.1", 18150, timeout=27)
            headers = {
                k: self.headers[k]
                for k in ("Content-Type", "Authorization")
                if k in self.headers
            }
            conn.request(self.command, self.path, raw, headers)
            response = conn.getresponse()
            status, out = response.status, response.read()
            conn.close()
        trace["status"] = status
        self.server.events.append(trace)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_POST = do_GET = do_PATCH = do_DELETE = do_PUT = handle_api


def serve():
    proxy = ThreadingHTTPServer(("127.0.0.1", 18152), Gateway)
    proxy.case, proxy.events = 0, []
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    return proxy
