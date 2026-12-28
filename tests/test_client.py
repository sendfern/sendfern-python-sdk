import hashlib
import hmac
import json
import os
import re
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import sendfern
from sendfern import Sendfern, SendfernError, verify_webhook

SEEN = []
HANDLER = {"fn": lambda req: (200, {})}


class _Handler(BaseHTTPRequestHandler):
    def _do(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        req = {"method": self.command, "path": self.path, "headers": dict(self.headers), "body": body}
        SEEN.append(req)
        status, payload, *extra = HANDLER["fn"](req)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for k, v in (extra[0] if extra else {}).items():
            self.send_header(k, v)
        self.end_headers()
        if status != 204:
            self.wfile.write(json.dumps(payload).encode())

    do_GET = do_POST = do_PATCH = do_DELETE = _do

    def log_message(self, *args):
        pass


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        SEEN.clear()
        self.sk = Sendfern("sk_test_abc", base_url=self.base)

    def test_needs_key(self):
        with self.assertRaises(ValueError):
            Sendfern("", base_url=self.base)

    def test_user_agent_carries_the_package_version(self):
        pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
        version = re.search(r'^version = "([^"]+)"', pyproject, re.M).group(1)
        self.assertEqual(sendfern.__version__, version)
        HANDLER["fn"] = lambda req: (200, {"data": []})
        self.sk.domains.list()
        self.assertEqual(SEEN[-1]["headers"]["User-Agent"], f"sendfern-python/{version}")

    def test_saved_sections(self):
        HANDLER["fn"] = lambda req: (204, None) if req["method"] == "DELETE" else (200, {"id": "sec_1"})
        blocks = [{"type": "heading", "text": "Hi", "level": 1}]
        self.sk.sections.create(name="Header", blocks=blocks)
        self.sk.sections.list(limit=5)
        self.sk.sections.get("sec_1")
        self.assertIsNone(self.sk.sections.remove("sec_1"))
        self.assertEqual([(r["method"], r["path"]) for r in SEEN], [
            ("POST", "/v1/sections"), ("GET", "/v1/sections?limit=5"),
            ("GET", "/v1/sections/sec_1"), ("DELETE", "/v1/sections/sec_1"),
        ])
        self.assertEqual(SEEN[0]["body"], {"name": "Header", "blocks": blocks})

    def test_stats_accepts_from_(self):
        HANDLER["fn"] = lambda req: (200, {"totals": {}, "series": []})
        self.sk.stats(from_="2026-11-01", to="2026-11-25")
        self.assertIn("from=2026-11-01", SEEN[-1]["path"])
        self.assertNotIn("from_", SEEN[-1]["path"])

    def test_default_base_url(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SENDFERN_BASE_URL", None)
            self.assertEqual(Sendfern("sk_test_x").base_url, "https://api.sendfern.com")
            os.environ["SENDFERN_BASE_URL"] = "https://mail.internal/"
            self.assertEqual(Sendfern("sk_test_x").base_url, "https://mail.internal")
            self.assertEqual(Sendfern("sk_test_x", base_url="http://localhost:8000").base_url,
                             "http://localhost:8000")

    def test_send(self):
        HANDLER["fn"] = lambda req: (201, {"id": "em_1"})
        email = self.sk.emails.send(from_="Acme <a@acme.com>", to="b@x.io", subject="Hi", text="t",
                                    scheduled_at=datetime(2026, 12, 1, 9, tzinfo=timezone.utc),
                                    idempotency_key="order-42")
        self.assertEqual(email["id"], "em_1")
        req = SEEN[0]
        self.assertEqual((req["method"], req["path"]), ("POST", "/v1/emails"))
        self.assertEqual(req["headers"]["Authorization"], "Bearer sk_test_abc")
        self.assertEqual(req["headers"]["Idempotency-Key"], "order-42")
        self.assertEqual(req["body"]["from"], "Acme <a@acme.com>")
        self.assertEqual(req["body"]["scheduled_at"], "2026-12-01T09:00:00+00:00")

    def test_errors(self):
        HANDLER["fn"] = lambda req: (400, {"error": {"type": "invalid_request_error", "code": "invalid_parameter",
                                                     "message": "Bad to.", "param": "to"}})
        with self.assertRaises(SendfernError) as ctx:
            self.sk.emails.send(from_="a@acme.com", to="x")
        self.assertEqual((ctx.exception.status, ctx.exception.code, ctx.exception.param), (400, "invalid_parameter", "to"))

    def test_retries_only_when_safe(self):
        calls = {"n": 0}

        def flaky(req):
            calls["n"] += 1
            return (503, {"error": {"message": "down"}}, {"Retry-After": "0"}) if calls["n"] < 3 else (200, {"data": [], "has_more": False, "next": None})

        HANDLER["fn"] = flaky
        self.sk.emails.list(status="sent")
        self.assertEqual(calls["n"], 3)
        calls["n"] = 0
        HANDLER["fn"] = lambda req: (calls.__setitem__("n", calls["n"] + 1), (503, {"error": {"message": "down"}}, {"Retry-After": "0"}))[1]
        with self.assertRaises(SendfernError):
            self.sk.emails.send(from_="a@acme.com", to="b@x.io", text="t")
        self.assertEqual(calls["n"], 1)

    def test_paginate_and_encoding(self):
        def pages(req):
            if "cursor=2" in req["path"]:
                return 200, {"data": [{"id": "em_3"}], "has_more": False, "next": None}
            return 200, {"data": [{"id": "em_1"}, {"id": "em_2"}], "has_more": True, "next": f"{self.base}/v1/emails?cursor=2"}

        HANDLER["fn"] = pages
        self.assertEqual([e["id"] for e in self.sk.paginate(self.sk.emails.list, status="sent", tag=None)],
                         ["em_1", "em_2", "em_3"])
        self.assertEqual(SEEN[0]["path"], "/v1/emails?status=sent")
        HANDLER["fn"] = lambda req: (204, None)
        self.assertIsNone(self.sk.domains.remove("dom_1/../x"))
        self.assertEqual(SEEN[-1]["path"], "/v1/domains/dom_1%2F..%2Fx")

    def test_verify_webhook(self):
        body, t = '{"type":"email.delivered"}', 1_800_000_000
        sig = hmac.new(b"whsec_x", f"{t}.{body}".encode(), hashlib.sha256).hexdigest()
        header = f"t={t},v1={sig}"
        self.assertTrue(verify_webhook("whsec_x", header, body, now=t))
        self.assertTrue(verify_webhook("whsec_x", header, body.encode(), now=t))
        self.assertFalse(verify_webhook("whsec_y", header, body, now=t))
        self.assertFalse(verify_webhook("whsec_x", header, body, now=t + 301))
        self.assertFalse(verify_webhook("whsec_x", "garbage", body))


if __name__ == "__main__":
    unittest.main()
