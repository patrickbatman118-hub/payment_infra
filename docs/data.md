Configured authentication: JetBrains

I read every `raise`, `except`, exception handler and `logger.*` call in `app/` and `scripts/`. I haven't changed any
code.

## Findings, worst first

### 1. 🔴 Merchant duplicate handling: the DB error never gets caught, and it puts PII in the logs

`app/merchants/repository.py:1`

```python
from sqlite3 import IntegrityError  # wrong class
```

SQLAlchemy raises `sqlalchemy.exc.IntegrityError`, not `sqlite3.IntegrityError`, so this `except` never matches. If two
applications for the same email arrive at once, or a GSTIN is reused, the raw DB error goes to
`unhandled_exception_handler` (`app/main.py:23`), which does:

```python
logger.error(f"Unhandled error: {exc}")
```

SQLAlchemy's error text includes the full SQL statement and its bound values:
`[parameters: ('Acme', 'individual', 'ABCDE1234F', ..., 'a@b.com', '9876543210')]`. That puts **PAN, GSTIN, email and
phone in your logs**. The client still gets a generic 500, so the response is safe, but the logs are not.

There's also a second bug. `gstin` is `unique=True` (`app/models/merchant.py:31`), so a GSTIN collision would be
reported as "Merchant with email X already exists". Read `exc.orig.diag.constraint_name` (asyncpg/psycopg) to tell the
two apart, or report both as one generic conflict.

Fix:

- `from sqlalchemy.exc import IntegrityError`
- add `hide_parameters=True` to `create_async_engine` (`app/core/database.py:7`) so DB errors stop carrying values
- make sure `echo=True` (dev only, line 9) can never be on in prod: it logs every query's parameters.

### 2. 🔴 `MerchantAlreadyExists` / `UserEmailAlreadyExists` send the email back in the response

`app/core/exceptions.py:24` and `:120`, plus `payment_infra_exception_handler` (`:106`), which returns `str(exc)`.
`/merchants/apply` and `/register` need no login, so:

```
POST /merchants/apply {email: "victim@corp.com"} → 409 "Merchant with email victim@corp.com already exists"
```

- **Enumeration:** anyone can check whether an email is a merchant or user on your platform.
- **Reflection:** the email gets copied into responses, which end up in proxy, APM and browser logs.

`UserEmailAlreadyExists` has no class-level `detail`, so `auth_exception_handler` falls back to `str(exc)`, which
contains the email.

Fix: use a fixed message ("Unable to process application"). Better still, always return 202 and send "you already have
an account" by email. Note that your `service.py:13` log line already avoids the email. The exception message is what
leaks it.

### 3. 🟠 `LedgerImbalanceError` sends internal accounting data to the client

`app/core/exceptions.py:99`. This is a 500, meaning a server-side invariant broke, yet `str(exc)` with the payment ID,
debits and credits goes into the response. The caller can't act on it, and it shows how your ledger works internally.
**Rule: 5xx responses are always generic.** Keep the detail in the log (`service.py:129` already does this) and return a
correlation ID.

### 4. 🟠 422 validation errors echo secrets and PII back

FastAPI's default `RequestValidationError` response includes an `input` field with the submitted value:

- `RegisterRequest.check_pass` is a `model_validator`, so `input` is the **whole body, including `password` and
  `confirm_password`**.
- The PAN and phone validators echo the PAN and phone.

Fix: register a `RequestValidationError` handler that keeps only `loc`, `msg` and `type`, and drops `input` and `ctx`.

### 5. 🟠 One design for all exception handlers: `str(exc)` as a fallback

All three handlers use `getattr(exc, 'detail', str(exc))` or plain `str(exc)`. That means anything a developer puts in
an exception message is sent to the client by default. That's how #2 and #3 happened. Flip the default: give every
exception class a fixed `public_message`, keep `str(exc)` and its attributes for logs only, and return a generic message
if `public_message` is missing.

### 6. 🟡 Login reveals which emails exist through response time

`app/auth/service.py:42`: if the user doesn't exist, `verify_password` (bcrypt, about 100ms) never runs, so unknown
emails get a noticeably faster response. Fix: compare against a dummy bcrypt hash when the user isn't found. The generic
`InvalidCredentials` you already use is correct.

### 7. 🟡 Smaller log issues

| Location                  | Issue                                                                                                                                                                               |
|---------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `merchants/router.py:12`  | Logs `business_name`. For `individual` merchants that's a person's name (PII), and it's free text from the user.                                                                    |
| `payments/router.py:19`   | Logs `request.merchant_id`, which the client sends, but the code actually uses `actor.merchant_id`. The log can show a wrong merchant, which hurts audits. Log `actor.merchant_id`. |
| `main.py:23`              | f-string with `{exc}`, no traceback. Use `logger.exception("unhandled_error", exc_type=type(exc).__name__, path=request.url.path)`, after the `hide_parameters` fix.                |
| `core/logging.py:12`      | DEBUG level is hard-coded. Make it depend on the environment.                                                                                                                       |
| `payments/service.py:129` | `extra={...}` is stdlib style. structlog takes kwargs directly: `logger.error("ledger_imbalance", payment_id=..., ...)`.                                                            |
| `auth/service.py:61`      | Message says "email" but logs `user.id`. That's harmless but misleading. Logging the ID is the right choice.                                                                        |
| `exceptions.py:140`       | `TokenAlreadyRevoked.detail = 'Token already expired'` is the wrong message.                                                                                                        |

### What's already done well

- `check_access` returns `ResourceNotFound` (404) on denial, not 403, so callers can't confirm that other merchants'
  payment IDs exist.
- Login returns the same `InvalidCredentials` for an unknown user, a wrong password, an inactive user and an inactive
  merchant user.
- Auth exceptions use fixed `detail` strings, and `jti` passed as an argument stays out of the response.
- The `merchants/service.py:13` and `auth/service.py:26,36` logs deliberately leave out the email.
- Payment exceptions such as `MerchantNotActive` use `actor.merchant_id`, so they only show the caller its own data.

## Rules for writing exceptions and logs

**Responses (anyone, including attackers, can read them):**

1. Use a fixed message per error type. Never build it with f-strings from inputs or DB rows.
2. 5xx: always generic, plus a request or correlation ID.
3. Unauthenticated endpoints (register, apply, login, forgot-password) must not reveal whether an account exists. Give
   the same response, and ideally take the same time, whether it does or not.
4. Authorization failures on a resource should return 404, not 403, so its existence isn't confirmed (you already do
   this).
5. Don't echo input back, especially in validation errors.
6. IDs the caller already owns or sent (their own `payment_id`, `idempotency_key`) can be returned. Other parties' IDs
   and internal values (balances, ledger totals, SQL, stack traces, constraint names) can't.

**Logs (staff, log vendors and anyone who breaches the log store can read them):**

| ✅ OK to log                                     | ⚠️ Mask or hash                               | ❌ Never log                                   |
|--------------------------------------------------|-----------------------------------------------|------------------------------------------------|
| Internal UUIDs (user, merchant, payment, ledger) | Email → `a***@corp.com` or a hash             | Passwords, password hashes                     |
| `jti` (an identifier, not a credential)          | Phone → last 4 digits                         | Full JWTs, API keys, `Authorization` header    |
| Status, error type, scope, policy decision       | PAN → `XXXXX1234X`                            | Secret key, DB URL with credentials            |
| Amount, currency, idempotency key                | GSTIN, names, addresses                       | Card number/CVV, UPI PIN, bank account numbers |
| Path, method, latency, request ID                | IP address (depends on your retention policy) | Raw request bodies, SQL bound parameters       |

**How to write them:**

- Use structured fields, not f-strings: `logger.warning("merchant_duplicate", merchant_id=..)`. Fields are easier to
  redact, search and keep safe from log injection.
- Add a structlog processor that scrubs known keys (`password`, `pan`, `email`, `phone`, `token`, `authorization`) as a
  safety net.
- Log the internal ID, not the PII value. Store the PII once in the DB and refer to it by ID.
- Keep exception attributes (`self.email`) for logs and debugging, and never serialize them to the client.

Want me to apply these fixes? I'd start with #1 (the import, `hide_parameters`, and splitting the email and GSTIN
conflicts), #2, #4 and the handler redesign in #5.