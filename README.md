# Mini phone verification

FastAPI implementation of `POST /api/mini/auth/phone-verify`, with a Redis access-token cache, a CRM adapter stub, PostgreSQL models and an Alembic migration.

## Run

Requires Python 3.11+, PostgreSQL and Redis for service operation. Configure these environment variables before starting the API:

- `DATABASE_URL`: SQLAlchemy URL, for example `postgresql+psycopg://db-user@db-host/database`.
- `REDIS_URL`: Redis URL, for example `redis://host:6379/0`.
- `WECHAT_APP_ID` and `WECHAT_APP_SECRET`: credentials used by the server-side WeChat token request.
- `PHONE_HASH_SECRET`: private HMAC key used to derive `phone_hash`; keep it in the deployment secret store.
- `ORG_ID` and `SITE_ID`: UUIDs for the tenant and site (optional; development UUID defaults are provided).

Install dependencies, apply the migration and run the API:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.mini.auth.api:app --host 127.0.0.1 --port 8000
```

On Windows, activate the virtual environment with `.venv\\Scripts\\activate`.

The request JSON is `{"phone_code":"..."}`. The current `X-Openid` header is an identity integration stub for this isolated module; production must replace it with the authenticated mini-program identity dependency. The response model contains only `matched`, `reason`, `auth_status` and `enterprise_short_name`. Error responses use HTTP 409 for `CONTACT_ALREADY_BOUND`, HTTP 429 for the daily limit and HTTP 502 for upstream/storage errors.

## CRM integration stub

`stubs/crm.py` defines `MemberDirectory.find_member_contact_by_phone(phone)` and the `MemberContact` result used by the service. `InMemoryCrmStub` accepts an injected fictional phone-to-contact mapping and is used by tests. Replace this adapter with the CRM client when the CRM dependency is available; keep the returned membership-active, primary-contact and bound-openid fields. The API defaults to an empty stub, so no real member directory is queried by this repository.

`stubs/wechat.py` contains the production WeChat phone-code exchange adapter. Tests inject a local fake and never call WeChat. `get_access_token()` stores the token in Redis, refreshes when five minutes or less remain, and uses a Redis NX/PX lock with a second cache check to coordinate concurrent callers.

## Data handling

The phone number returned from WeChat is used in memory for the CRM lookup and HMAC calculation. Only the HMAC is written to `mini_users.phone_hash`. Response schemas omit the phone number and its mask. Application logs record fixed result labels only; third-party exception text is not logged. `staff_review_events` records the openid and contact identifier for employee follow-up when a CRM contact is bound to a different openid.

## Tests

Phone verification tests require PostgreSQL 16 and `DATABASE_URL` using the `postgresql+psycopg://` scheme. They refuse SQLite, other PostgreSQL major versions, and databases without the expected Alembic revision. CRM and WeChat remain local stubs; the token concurrency tests use fakeredis.

Create a dedicated test database, set `DATABASE_URL`, then run:

```sh
pip install -r requirements.txt
alembic upgrade head
python -m pytest -q
```

The test fixture checks that PostgreSQL 16 is connected and migration `0002_unique_member_contact` is current, and clears test rows before and after each fixture. It includes a PostgreSQL unique-contact collision test and a UTC calendar-day rollover test for the five-attempt limit.
