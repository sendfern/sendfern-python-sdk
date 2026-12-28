# Sendfern for Python

The official Python client for the [Sendfern](https://sendfern.com) email API.
Send transactional email, manage domains, and run newsletters from Python 3.10+.
It uses only the standard library and is fully typed.

- [Documentation](https://sendfern.com/docs/sdks/python)
- [API reference](https://sendfern.com/docs/api)

## Install

```bash
pip install sendfern
```

## Quickstart

Create an API key in the dashboard, then:

```python
from sendfern import Sendfern

sendfern = Sendfern("sk_live_...")  # or set SENDFERN_API_KEY

email = sendfern.emails.send(
    from_="Acme <hello@acme.com>",  # `from` is a Python keyword
    to="user@example.com",
    subject="Welcome to Acme",
    html="<p>Thanks for signing up.</p>",
    idempotency_key=f"welcome-{user.id}",
)
print(email["id"])  # em_...
```

The From address must be on a domain you have verified. A test key
(`sk_test_...`) accepts the same calls but sends nothing, so you can try the
API before your domain is ready.

## Configuration

| Argument | Environment variable | Default |
|---|---|---|
| `api_key` | `SENDFERN_API_KEY` | required |
| `base_url` | `SENDFERN_BASE_URL` | `https://api.sendfern.com` |

## Resources

| Resource | Methods |
|---|---|
| `emails` | `send`, `batch`, `get`, `list`, `cancel`, `resend` |
| `domains` | `create(name=...)`, `list`, `get`, `verify`, `update` (tracking), `remove` |
| `templates` | `create`, `list`, `get`, `update`, `remove`, `render(id, variables)` |
| `audiences`, `contacts` | create, list, get, update, remove; `contacts.upsert(audience_id, email=..., first_name=...)` |
| `broadcasts` | create, list, get, update, remove, `checks`, `send(id, scheduled_at=...)`, `cancel`, `test(id, to)` |
| `sections` | create, list, get, remove (newsletter blocks saved for reuse) |
| `suppressions`, `webhooks`, `api_keys` | the same operations as the API |
| `stats(from_=..., to=..., ...)`, `usage()` | sending statistics and plan usage |

Send with a stored template:

```python
sendfern.emails.send(
    from_="Acme <hello@acme.com>",
    to="user@example.com",
    template_id="tpl_...",
    variables={"first_name": "Jane"},
)
```

Walk every page of a list:

```python
for email in sendfern.paginate(sendfern.emails.list, status="bounced"):
    print(email["to"])
```

## Errors and retries

A failed call raises `SendfernError` with the API's `type`, `code`, `message`
and `param`, plus the HTTP `status` (0 when the API could not be reached).

```python
from sendfern import SendfernError

try:
    sendfern.emails.send(...)
except SendfernError as err:
    print(err.status, err.code, err.message)
```

Rate limits (429) are retried for every method, honouring `Retry-After`. Server errors
(5xx) and network errors are retried twice with backoff, but a POST only when
it has an `idempotency_key`, so a retry can never send the same email twice.

## Verify webhooks

Sendfern signs every webhook with the endpoint's secret. Check the signature
against the raw request body before you trust the payload:

```python
from sendfern import verify_webhook

# raw_body: the request body exactly as received (bytes or str)
if not verify_webhook(secret, request.headers.get("X-Sendfern-Signature"), raw_body):
    return HttpResponse(status=400)
```

Signatures older than 5 minutes are refused (`tolerance_seconds`).

## Develop

```bash
python -m unittest discover -s tests -t .
```

The tests run against a local HTTP server and never touch the network.

## License

MIT
