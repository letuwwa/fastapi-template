# FastAPI Template

FastAPI starter project with PostgreSQL, SQLAlchemy, Alembic migrations, JWT
authentication with refresh-token rotation, session revocation, password changes,
CORS, Docker, and a reusable admin-role dependency. See [Known Gaps](#known-gaps)
for what it does not include.

## Stack

- Python 3.14+
- FastAPI
- PostgreSQL 18
- SQLAlchemy 2
- Alembic
- Pydantic Settings
- PyJWT
- pwdlib with Argon2
- uv
- Ruff

## Requirements

- Local API: uv and Python 3.14 or later. Use native PostgreSQL or the Compose
  PostgreSQL service.
- Full stack in containers: Docker with Compose.

## Local Setup

Install dependencies:

```bash
uv sync --locked
```

Copy the example configuration and replace the blank JWT secret:

```bash
cp .env.example .env
openssl rand -hex 32
```

Paste the generated value into `JWT_SECRET_KEY` in `.env`. See
[`.env.example`](.env.example) for all settings and local defaults. The
example generates a 64-character hexadecimal value, which works with all
three supported signing algorithms.
Access-token lifetime must not exceed refresh-token lifetime.
Token lifetimes must also fit within Python's supported datetime range; invalid
values are rejected at startup.
Supported signing algorithms are `HS256` (default), `HS384`, and `HS512`.
Keys must contain at least 32 characters and at least 32, 48, or 64 UTF-8 bytes,
respectively. Use a separate signing secret in each deployed environment.

`ALLOWED_ORIGINS` is a JSON list of explicit origins. Wildcard `*` is rejected
because CORS credentials are enabled. `BACKEND_PORT` only controls the published
Docker host port; for a local server, use the FastAPI CLI's `--port` option.
Both configured port numbers must be between 1 and 65535. Unknown `.env` entries
remain errors so configuration typos are caught at startup.

## Database

### Native PostgreSQL

Create the configured local database if it does not exist:

```bash
createdb -h localhost -p 5432 -U postgres fastapi_template
```

Run migrations:

```bash
uv run alembic upgrade head
```

The template keeps a single base migration, `c4e17b82d95a`, which creates the
whole schema. Projects built from the template should add new migrations on top.

Databases created from an earlier base cannot be upgraded automatically: Alembic
reports that it cannot locate their revision. Check the current one with
`SELECT version_num FROM alembic_version`, back up the database, then:

1. From `8489b5758f6b` or the older head `7c91e2b4a6d8`, first rename any
   usernames that differ only by case, then add the username index:

   ```sql
   SELECT lower(username), count(*) FROM users
   GROUP BY lower(username) HAVING count(*) > 1;

   CREATE UNIQUE INDEX uq_users_username_lower ON users (lower(username));
   ```

   A database at `8489b5758f6b` must already have the `ck_users_username_no_at`
   constraint and the `ix_token_blocklist_expires_at` index. If it does not, use
   a checkout from before the first squash to upgrade it to `7c91e2b4a6d8`,
   renaming any usernames that contain `@` beforehand.
2. From any earlier base, including `2f6c0a9d41be`, add the token version:

   ```sql
   ALTER TABLE users ADD COLUMN token_version INTEGER DEFAULT 0 NOT NULL;
   ```

3. From the current checkout, record the new base and confirm the schema matches:

   ```bash
   uv run alembic stamp --purge c4e17b82d95a
   uv run alembic check
   ```

Downgrading to `base` drops the application tables and the `user_role` enum.

Create a migration after model changes:

```bash
uv run alembic revision --autogenerate -m "describe change"
```

### Docker PostgreSQL

To create only the project database on localhost, set `JWT_SECRET_KEY` in
`.env`, then run:

```bash
docker compose up -d postgres
```

The default host port is `5432`. If it is already occupied, choose another
localhost port without changing the container port:

```env
POSTGRES_PORT=5434
```

For a locally running API, set `POSTGRES_HOST=localhost` and use the published
`POSTGRES_PORT`. Once PostgreSQL is healthy, run `uv run alembic upgrade head`
before starting the API.

## Run Locally

Start the development server:

```bash
uv run fastapi dev app/main.py
```

The API runs at `http://localhost:8000`. Interactive docs are available at
`http://localhost:8000/docs`.

Check that the API process responds:

```bash
curl http://localhost:8000/
```

## Docker

Copy `.env.example` to `.env` and set `JWT_SECRET_KEY` as described in
[Local Setup](#local-setup). Build and run the API with PostgreSQL:

```bash
docker compose up --build
```

Compose reads `JWT_SECRET_KEY` from `.env` and refuses to start the backend when
it is missing, preventing accidental use of a public default signing key.

The backend waits for PostgreSQL to become healthy, runs Alembic migrations,
then starts FastAPI on `http://localhost:8000`.

Docker Compose starts a non-root `backend` service and a PostgreSQL 18 service.
Both published ports bind to `127.0.0.1`. The backend connects to
`postgres:5432` inside Compose.

PostgreSQL is exposed to localhost on `POSTGRES_PORT`, defaulting to `5432`.
The API is exposed on `BACKEND_PORT`, defaulting to `8000`.

The PostgreSQL image stores data in an anonymous Docker volume and is intended
here for disposable local development. After `docker compose down`, a subsequent
`up` does not automatically reuse that volume. Use a named volume and backups
when persistence is required.

Stop and remove the containers:

```bash
docker compose down
```

For disposable data, `docker compose down --volumes` also removes the anonymous
database volume. This deletes the database contents.

Check service health and logs:

```bash
docker compose ps
docker compose logs backend postgres
```

## Authentication

Register a user:

```bash
curl -X POST http://localhost:8000/api/v1/users \
  -H "Content-Type: application/json" \
  -d '{
    "email": "user@example.com",
    "username": "exampleuser",
    "first_name": "Example",
    "last_name": "User",
    "password": "password123456"
  }'
```

Login with an email or username:

```bash
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=user@example.com&password=password123456"
```

Use the OAuth2-compatible token endpoint from Swagger UI:

```bash
curl -X POST http://localhost:8000/api/v1/auth/token \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=user@example.com&password=password123456"
```

Call an authenticated endpoint:

```bash
curl http://localhost:8000/api/v1/users/me \
  -H "Authorization: Bearer <access-token>"
```

Rotate a session with a refresh token. The old access and refresh tokens are
revoked, and a new token pair is returned:

```bash
curl -X POST http://localhost:8000/api/v1/auth/refresh \
  -H "Authorization: Bearer <refresh-token>"
```

Logout by revoking the session associated with the presented access or refresh
token. Both tokens in the pair are invalidated:

```bash
curl -X POST http://localhost:8000/api/v1/auth/logout \
  -H "Authorization: Bearer <access-or-refresh-token>"
```

Logout every session of the current user, including the presented one:

```bash
curl -X POST http://localhost:8000/api/v1/auth/logout-all \
  -H "Authorization: Bearer <access-token>"
```

Change the password. This also revokes every existing session and returns a new
token pair, which the client must use from then on:

```bash
curl -X POST http://localhost:8000/api/v1/users/me/password \
  -H "Authorization: Bearer <access-token>" \
  -H "Content-Type: application/json" \
  -d '{"current_password": "password123456", "new_password": "new-password-123"}'
```

Changing the password, changing the email address, and deleting the account all
require `current_password`. An incorrect password returns `403` rather than `401`,
so clients can tell it apart from an expired token. Omitting it returns `422` for
password changes and account deletion, and `403` for email changes.

Each token carries the user's `token_version`. Logging out everywhere or changing
the password increments it, which invalidates all earlier tokens. Tokens issued
before this claim was introduced are rejected, so those users must log in again.

Refresh rotation is single-use: concurrent requests using the same refresh
token allow only one success; the other returns `401`. Clients should serialize
refresh requests. A successful refresh starts a new session with a fresh refresh
lifetime. Logout revokes only the presented pair, not other logins or a newer
pair created by an earlier refresh. Authorization checks the user's current
database role, active status, and token version, rather than trusting the role
stored in the JWT. Writes to the same account are serialized; a request returns
`401` if the account was deleted or its password changed after it authenticated.

Malformed, expired, or revoked tokens return `401` with a Bearer challenge.
An unrecognized stored password hash also rejects login with `401` and emits a
warning without including the hash or password; the account's stored data must
be repaired separately.
Refresh and logout remove expired blocklist entries. Expired rows can remain
during idle periods.

## API Routes

```text
GET   /                            Health-style root response
POST  /api/v1/users                Create a regular user and return token pair
GET   /api/v1/users/me             Return the current user
PATCH /api/v1/users/me             Update the current user's profile
DELETE /api/v1/users/me            Permanently delete the current account
POST  /api/v1/users/me/password    Change the password and revoke all sessions
POST  /api/v1/auth/login           Return the user and token pair
POST  /api/v1/auth/token           Return an OAuth2-compatible token pair
POST  /api/v1/auth/refresh         Rotate a refresh token and return a new token pair
POST  /api/v1/auth/logout          Revoke the presented token's entire session
POST  /api/v1/auth/logout-all      Revoke all of the user's sessions
```

Newly registered users use the `regular` role. The base migration creates the
users and token blocklist tables; it does not seed an admin user.

Registration, profile, and password routes live in the `users` module; the `auth`
module handles login, token issuance, refresh, and logout. The old `/auth/register`,
`/auth/me`, and demo `/auth/admin-only` endpoints have been removed.
The reusable `require_admin` dependency remains available for protected routes.

Update your profile with an access token:

```bash
curl -X PATCH http://localhost:8000/api/v1/users/me \
  -H "Authorization: Bearer <access-token>" \
  -H "Content-Type: application/json" \
  -d '{"email": "new@example.com", "first_name": "Updated", "current_password": "password123456"}'
```

`PATCH /users/me` accepts any subset of `email`, `username`, `first_name`, and
`last_name`, using the registration validation rules below. Omitted fields stay
unchanged; an empty object returns the existing profile. Changing the email also
requires `current_password`; other changes do not. Explicit `null` values,
unknown fields, new passwords, roles, IDs, and active status are rejected with `422`.
Email is normalized to lowercase and surrounding whitespace is trimmed. A
conflicting email or username returns `409` without applying any changes.
The response contains the updated user without password fields. Existing tokens
continue to work; subsequent logins use the updated email or username.

Delete your account with an access token:

```bash
curl -X DELETE http://localhost:8000/api/v1/users/me \
  -H "Authorization: Bearer <access-token>" \
  -H "Content-Type: application/json" \
  -d '{"current_password": "password123456"}'
```

`DELETE /api/v1/users/me` permanently removes the authenticated user's account
and its token blocklist entries in one transaction, returning `204 No Content`
with an empty body. All sessions for that account immediately fail subsequent
authentication because the user no longer exists. Other accounts are unaffected.
Missing, invalid, expired, revoked, refresh, or inactive-account tokens return
`401`. Repeating deletion with the old token also returns `401`.
The deleted email and username can be registered again as a new account;
previous tokens cannot authenticate that account. There is no account recovery.

## User Validation

```text
email       Max 255 characters
username    1-100 ASCII letters, digits, underscores, or hyphens after trimming
password    8-128 characters
first_name  1-30 characters after trimming surrounding whitespace
last_name   1-30 characters after trimming surrounding whitespace
```

Email addresses are validated and normalized to lowercase before storage and
login. Usernames cannot contain `@`, preventing ambiguous login identifiers.
Usernames are unique regardless of case, but keep the case they were registered
with, and login by username is case-sensitive. Names cannot contain NUL characters.

Validation errors (`422`) omit the submitted `input` values so that passwords are
never echoed back in responses.

## Quality

Run Ruff:

```bash
uv run ruff check .
uv run ruff format --check .
```

Run the test suite:

```bash
uv run pytest
```

Measure application line and branch coverage (an 85% minimum is enforced):

```bash
uv run pytest --cov
```

The default suite uses an isolated in-memory SQLite database and test settings;
it does not connect to the configured application database. HTTP tests cover
registration, profile updates and validation, password changes, account deletion,
session invalidation, removed routes, login, authorization, refresh/logout,
malformed JWTs, and CORS.
`httpx2` is a development dependency used by Starlette's test client.

Run PostgreSQL-specific migration and concurrency checks against a **test**
database with permission to create schemas:

```bash
TEST_POSTGRES_URL='postgresql+psycopg2://user:password@localhost:5432/test_db' \
  uv run pytest tests/postgres_checks.py -W error
```

These explicitly invoked checks create a unique schema per test and remove it
afterward. They verify upgrade/downgrade/upgrade, model-to-migration alignment,
username uniqueness, simultaneous registration, profile update, and refresh
requests, and account changes that overlap a deletion or password change.

To run all tests together and include migration files in coverage:

```bash
TEST_POSTGRES_URL='postgresql+psycopg2://user:password@localhost:5432/test_db' \
  uv run --locked pytest tests/test_*.py tests/postgres_checks.py \
  --cov=app --cov=./alembic -W error
```

Use the filesystem path `./alembic` for coverage to avoid selecting the installed
Alembic library. The default suite also checks offline migration SQL generation.

[GitHub Actions](.github/workflows/tests.yml) runs that command on pull
requests and pushes to `main`, using a PostgreSQL 18 service. A separate job
runs the Ruff lint and formatting checks.

Update and inspect dependencies:

```bash
uv lock --upgrade
uv tree --outdated --depth 1
```

Review dependency updates before committing them; `uv lock --upgrade` updates
the full lockfile. To check the existing lockfile without upgrading, run
`uv lock --check`.

## Deployment Boundaries

Before public exposure, configure HTTPS, trusted proxy handling, request/body
limits, and rate limits at your gateway or shared application infrastructure.
Rate-limit registration, login, refresh, and every endpoint that accepts
`current_password`, which a stolen access token could otherwise be used to guess. Unknown-user login attempts verify a dummy
password hash, but that does not prevent brute force or resource exhaustion.
Registration intentionally reports duplicate identifiers with `409`.

Use separate signing secrets and least-privilege database credentials for each
environment. Secret fields are omitted from settings representations and text
validation errors; do not log settings dictionaries, tokens, or passwords.

## Known Gaps

Needed before real users:

- **Rate limiting:** the application does not limit requests or failed logins.
- **Password reset:** a user who forgets their password cannot recover the account.
- **Email verification:** anyone can register, or change to, an address they do not
  own.
- **Persistent storage:** Compose keeps PostgreSQL data in an anonymous volume, and
  there are no backups.

Smaller gaps:

- **First admin:** there is no command to grant the `admin` role; it must be set in
  the database. No bundled route uses `require_admin` yet.
- **Health check:** `GET /` only checks that the API process responds, so it and the
  Compose health check pass while the database is down.
- **Refresh token reuse:** replaying a used refresh token returns `401` but does not
  revoke the session created from it. Use `logout-all` or change the password.
- **Migrations at startup:** every container runs `alembic upgrade head` when it
  starts. Run migrations as a separate step before using several replicas.
- **Observability:** there is no structured request logging, metrics, or tracing.
- **Dependency automation:** CI does not audit dependencies or build the Docker image.

## Project Layout

```text
app/main.py                       FastAPI application and middleware
app/api/router.py                 API router registration
app/api/v1/auth.py                Login, token, refresh, and logout routes
app/api/v1/users.py               Registration, profile, password, and account deletion routes
app/api/v1/schemas/               Request and response schemas
app/core/security.py              Password hashing, JWT logic, and account locking
app/core/settings.py              Environment settings
app/db/deps.py                    Database session dependency
app/db/models/base_model.py       Shared model fields
app/db/models/user.py             User model and roles
app/db/models/token_blocklist.py  Revoked token model
alembic/versions/                 Alembic migrations
docker-compose.yml                Backend and PostgreSQL services
Dockerfile                        Backend image
docker/entrypoint.sh              Migrations and container process startup
tests/                            API, security, settings, and database tests
tests/postgres_checks.py          Explicit PostgreSQL migration and concurrency checks
.github/workflows/tests.yml       CI for Ruff and the default and PostgreSQL test suites
```
