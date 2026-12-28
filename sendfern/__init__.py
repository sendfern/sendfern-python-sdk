"""Sendfern Python client. Standard library only."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from datetime import datetime
from typing import Any

__all__ = ["Sendfern", "SendfernError", "verify_webhook"]
__version__ = "0.1.3"
DEFAULT_BASE_URL = "https://api.sendfern.com"


class SendfernError(Exception):
    """An API error: the API's `type`, `code`, `message`, `param`, and the HTTP
    `status` (0 when Sendfern could not be reached)."""

    def __init__(self, type: str, code: str, message: str, param: str | None, status: int):
        super().__init__(message)
        self.type, self.code, self.message, self.param, self.status = (
            type,
            code,
            message,
            param,
            status,
        )

    def __repr__(self):
        return f"SendfernError(status={self.status}, code={self.code!r}, message={self.message!r})"


def _q(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def _with_query(path: str, params: dict | None) -> str:
    clean = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    return f"{path}?{urllib.parse.urlencode(clean)}" if clean else path


class _Resource:
    def __init__(self, client: Sendfern):
        self._c = client


class Emails(_Resource):
    def send(self, idempotency_key: str | None = None, **email) -> dict:
        """`send(from_="...", to=..., subject=..., html=...)`: `from_` because
        `from` is a Python keyword."""
        return self._c.request("POST", "/v1/emails", _email(email), idempotency_key=idempotency_key)

    def batch(self, emails: list[dict], idempotency_key: str | None = None) -> dict:
        return self._c.request(
            "POST", "/v1/emails/batch", [_email(e) for e in emails], idempotency_key=idempotency_key
        )

    def get(self, id: str) -> dict:
        return self._c.request("GET", f"/v1/emails/{_q(id)}")

    def list(self, **params) -> dict:
        return self._c.request("GET", _with_query("/v1/emails", params))

    def cancel(self, id: str) -> dict:
        return self._c.request("POST", f"/v1/emails/{_q(id)}/cancel")

    def resend(self, id: str) -> dict:
        return self._c.request("POST", f"/v1/emails/{_q(id)}/resend")


def _email(email: dict) -> dict:
    email = dict(email)
    if "from_" in email:
        email["from"] = email.pop("from_")
    if isinstance(email.get("scheduled_at"), datetime):
        email["scheduled_at"] = email["scheduled_at"].isoformat()
    return email


class _Crud(_Resource):
    path = ""

    def create(self, **body) -> dict:
        return self._c.request("POST", self.path, body)

    def list(self, **params) -> dict:
        return self._c.request("GET", _with_query(self.path, params))

    def get(self, id: str) -> dict:
        return self._c.request("GET", f"{self.path}/{_q(id)}")

    def update(self, id: str, **body) -> dict:
        return self._c.request("PATCH", f"{self.path}/{_q(id)}", body)

    def remove(self, id: str) -> None:
        return self._c.request("DELETE", f"{self.path}/{_q(id)}")


class Domains(_Crud):
    path = "/v1/domains"

    def verify(self, id: str) -> dict:
        return self._c.request("POST", f"{self.path}/{_q(id)}/verify")


class Templates(_Crud):
    path = "/v1/templates"

    def render(self, id: str, variables: dict | None = None) -> dict:
        return self._c.request(
            "POST", f"{self.path}/{_q(id)}/render", {"variables": variables or {}}
        )


class Audiences(_Crud):
    path = "/v1/audiences"


class Contacts(_Resource):
    def upsert(self, audience_id: str, **contact) -> dict:
        return self._c.request("POST", f"/v1/audiences/{_q(audience_id)}/contacts", contact)

    def list(self, audience_id: str, **params) -> dict:
        return self._c.request(
            "GET", _with_query(f"/v1/audiences/{_q(audience_id)}/contacts", params)
        )

    def get(self, id: str) -> dict:
        return self._c.request("GET", f"/v1/contacts/{_q(id)}")

    def update(self, id: str, **body) -> dict:
        return self._c.request("PATCH", f"/v1/contacts/{_q(id)}", body)

    def remove(self, id: str) -> None:
        return self._c.request("DELETE", f"/v1/contacts/{_q(id)}")


class Broadcasts(_Crud):
    path = "/v1/broadcasts"

    def create(self, **body) -> dict:
        return super().create(**_email(body))

    def checks(self, id: str) -> dict:
        return self._c.request("POST", f"{self.path}/{_q(id)}/checks")

    def send(self, id: str, scheduled_at: datetime | str | None = None) -> dict:
        body = {}
        if scheduled_at:
            body["scheduled_at"] = (
                scheduled_at.isoformat() if isinstance(scheduled_at, datetime) else scheduled_at
            )
        return self._c.request("POST", f"{self.path}/{_q(id)}/send", body)

    def cancel(self, id: str) -> dict:
        return self._c.request("POST", f"{self.path}/{_q(id)}/cancel")

    def test(self, id: str, to: str) -> dict:
        return self._c.request("POST", f"{self.path}/{_q(id)}/test", {"to": to})


class Sections(_Resource):
    """Saved sections: newsletter blocks kept for reuse. They have no update."""

    def create(self, name: str, blocks: list[dict]) -> dict:
        return self._c.request("POST", "/v1/sections", {"name": name, "blocks": blocks})

    def list(self, **params) -> dict:
        return self._c.request("GET", _with_query("/v1/sections", params))

    def get(self, id: str) -> dict:
        return self._c.request("GET", f"/v1/sections/{_q(id)}")

    def remove(self, id: str) -> None:
        return self._c.request("DELETE", f"/v1/sections/{_q(id)}")


class Suppressions(_Resource):
    def create(self, email: str) -> dict:
        return self._c.request("POST", "/v1/suppressions", {"email": email})

    def list(self, **params) -> dict:
        return self._c.request("GET", _with_query("/v1/suppressions", params))

    def remove(self, id: str) -> None:
        return self._c.request("DELETE", f"/v1/suppressions/{_q(id)}")


class Webhooks(_Crud):
    path = "/v1/webhooks"

    def deliveries(self, id: str, **params) -> dict:
        return self._c.request("GET", _with_query(f"{self.path}/{_q(id)}/deliveries", params))

    def test(self, id: str) -> dict:
        return self._c.request("POST", f"{self.path}/{_q(id)}/test")

    def retry(self, id: str, delivery_id: str) -> dict:
        return self._c.request("POST", f"{self.path}/{_q(id)}/deliveries/{_q(delivery_id)}/retry")


class ApiKeys(_Resource):
    def list(self, **params) -> dict:
        return self._c.request("GET", _with_query("/v1/api-keys", params))

    def revoke(self, id: str) -> None:
        return self._c.request("DELETE", f"/v1/api-keys/{_q(id)}")


class Sendfern:
    """`Sendfern(api_key)`. The key can come from SENDFERN_API_KEY. `base_url` (or
    SENDFERN_BASE_URL) defaults to https://api.sendfern.com."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        *,
        timeout: float = 30,
        max_retries: int = 2,
    ):
        self.api_key = api_key or os.environ.get("SENDFERN_API_KEY")
        if not self.api_key:
            raise ValueError(
                "Pass an API key (sk_live_... or sk_test_...) or set SENDFERN_API_KEY."
            )
        base_url = base_url or os.environ.get("SENDFERN_BASE_URL") or DEFAULT_BASE_URL
        self.base_url = base_url.rstrip("/")
        self.timeout, self.max_retries = timeout, max_retries
        self.emails = Emails(self)
        self.domains = Domains(self)
        self.templates = Templates(self)
        self.audiences = Audiences(self)
        self.contacts = Contacts(self)
        self.broadcasts = Broadcasts(self)
        self.sections = Sections(self)
        self.suppressions = Suppressions(self)
        self.webhooks = Webhooks(self)
        self.api_keys = ApiKeys(self)

    def stats(self, **params) -> dict:
        """`stats(from_="2026-11-01", to="2026-11-25")`: `from_` because `from` is a keyword."""
        if "from_" in params:
            params["from"] = params.pop("from_")
        return self.request("GET", _with_query("/v1/stats", params))

    def usage(self) -> dict:
        return self.request("GET", "/v1/usage")

    def paginate(self, list_page, **params) -> Iterator[dict]:
        """Every item of every page: `for e in sk.paginate(sk.emails.list, status="bounced")`."""
        page = list_page(**params)
        while True:
            yield from page["data"]
            if not page.get("has_more") or not page.get("next"):
                return
            url = urllib.parse.urlsplit(page["next"])
            page = self.request("GET", url.path + (f"?{url.query}" if url.query else ""))

    def request(
        self, method: str, path: str, body: Any = None, *, idempotency_key: str | None = None
    ):
        """One call. 429, 5xx and network errors are retried with backoff, but a POST
        only with an idempotency key, so a retry never sends twice."""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": f"sendfern-python/{__version__}",
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        safe = method != "POST" or bool(idempotency_key)
        attempt = 0
        while True:
            req = urllib.request.Request(
                self.base_url + path, data=data, method=method, headers=headers
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as res:
                    raw = res.read()
                    return json.loads(raw) if raw and res.status != 204 else None
            except urllib.error.HTTPError as exc:
                status, raw = exc.code, exc.read()
                retry_after = exc.headers.get("Retry-After")
                if (status == 429 or (status >= 500 and safe)) and attempt < self.max_retries:
                    time.sleep(float(retry_after) if retry_after else _backoff(attempt))
                    attempt += 1
                    continue
                try:
                    err = json.loads(raw).get("error", {})
                except ValueError:
                    err = {}
                raise SendfernError(
                    err.get("type", "api_error"),
                    err.get("code", "unexpected_response"),
                    err.get("message", f"Unexpected response ({status})"),
                    err.get("param"),
                    status,
                ) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if safe and attempt < self.max_retries:
                    time.sleep(_backoff(attempt))
                    attempt += 1
                    continue
                raise SendfernError(
                    "api_error", "network_error", f"Could not reach Sendfern: {exc}", None, 0
                ) from None


def _backoff(attempt: int) -> float:
    return min(8.0, 0.5 * 2**attempt) * random.uniform(0.5, 1.0)


def verify_webhook(
    secret: str,
    header: str | None,
    raw_body: str | bytes,
    *,
    tolerance_seconds: int = 300,
    now: float | None = None,
) -> bool:
    """Check X-Sendfern-Signature (`t=<unix>,v1=<hex>`): HMAC-SHA256 of `t.body` with
    the endpoint's secret, and no older than `tolerance_seconds`."""
    if isinstance(raw_body, bytes):
        raw_body = raw_body.decode()
    try:
        parts = dict(p.split("=", 1) for p in (header or "").split(","))
        t = int(parts["t"])
        given = parts["v1"]
    except (ValueError, KeyError):
        return False
    if abs((now if now is not None else time.time()) - t) > tolerance_seconds:
        return False
    expected = hmac.new(
        secret.encode(), f"{parts['t']}.{raw_body}".encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, given)
