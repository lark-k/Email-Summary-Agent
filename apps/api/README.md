# Email Summary Agent API

FastAPI service and worker. See [Docs/architecture.md](../../Docs/architecture.md) for the design.

## Development

Requires Python 3.12+. Run these commands from `apps/api`:

```bash
uv venv --python 3.12
uv pip install -e ".[dev]"

ruff check .
ruff format --check .
pytest
```

Without uv, use `python -m venv .venv` and `pip install -e ".[dev]"` instead.

Start Postgres (with pgvector) from the repository root. Data is kept in the `postgres-data` volume; `docker compose down -v` deletes it.

```bash
docker compose up -d --wait postgres
```

Apply migrations (from `apps/api`; the URL comes from `DATABASE_URL`):

```bash
alembic upgrade head
alembic revision --autogenerate -m "describe the change"   # after changing models
alembic check                                               # models and migrations agree
```

Migrations live in `app/models/migrations/`. Every model module must be imported in `app/models/__init__.py` so autogenerate sees it.

Tests never call the real model service. To check prompt and output against it (DeepSeek or another OpenAI-compatible service), set `LLM_API_KEY` in `.env` and run the live smoke tests on demand; they classify the synthetic threads and print the agreement with the manifest, which is a reference only:

```powershell
$env:LLM_LIVE_TESTS = "1"; pytest -m live -s; Remove-Item Env:LLM_LIVE_TESTS
```

Tests that need Postgres use a separate `<database>_test` database (override with `TEST_DATABASE_URL`), created on first run. Without a reachable Postgres they are skipped locally; when `CI` is set they fail instead.

Import mail from files (from `apps/api`; `email-digest` is installed with the package, `python -m app.cli` works too). Register the groups first so mail is attributed to them; re-importing the same files changes nothing.

```bash
email-digest groups add sales@example.com --list-id sales.example.com --name Sales
email-digest groups list
email-digest import ../../evals/samples/synthetic       # files, .mbox files or directories
```

The import prints how many messages were stored, deduplicated, dropped as digest loops and left in the unknown group, then one line per failed item. It exits with 1 when some items failed (the rest is still committed) and 2 when the database is unreachable.

`import` only stores mail. `run` imports the given paths, if any, and then threads, filters, cleans, classifies and prioritizes everything still pending, including mail an earlier `import` stored and threads a previous run could not classify. Set `COMPANY_DOMAINS` and the filter lists first; the model comes from `LLM_PROVIDER`.

```bash
email-digest run ../../evals/samples/synthetic
email-digest run                                        # only what is still pending
```

It prints one line per step with the count and duration. A thread whose classification fails is rolled back alone and tried again on the next run; the run then exits with 1, as it does when the daily token limit stops it early.

`preview` renders the daily or weekly digest of everything into `digest-preview/` (or `--out DIR`) as `.html` and `.txt`, for checking content and layout by hand. Without `--date` it covers the previous day, or the previous Monday-to-Sunday week, in `TIMEZONE`. Links in the digest point to `CONSOLE_BASE_URL`.

```bash
email-digest preview daily --date 2026-11-02 --language zh-CN
email-digest preview weekly --date 2026-11-02            # a week starts on a Monday
```

`send` issues the period's digest for every enabled recipient rule and delivers it with `EMAIL_SENDER`. `file` writes one `.eml` and one `.html` per recipient into `OUTBOX_DIR` (default `outbox/`). Running it again is safe: a finalized digest never changes, and only deliveries that have not gone out are retried, after 2, 4 and 8 minutes, at most four attempts in total. Mail synced after its period was finalized appears in the next digest under late additions. Sending a period again needs a new revision.

```bash
email-digest send daily --date 2026-11-02
email-digest send weekly                                # the previous week
```

It prints one line per rule with the digest status and how many recipients it was delivered to, then the failed deliveries; it exits with 1 while a digest is not fully sent.

Scheduled jobs run only in the worker, a separate process (from `apps/api`):

```bash
email-digest-worker                                     # or: python -m app.worker
```

It runs these jobs, with times in `TIMEZONE`:

| Job | When | What it does |
| --- | --- | --- |
| `sync` | at start, then every `SYNC_INTERVAL_MINUTES` (5) | fetch new mail, then thread, filter and clean it. With `MAIL_SOURCE=file` it imports `MAIL_IMPORT_DIR` each time, skipping mail already stored; without it, only mail `import` stored is processed |
| `classify` | at start, then every `CLASSIFY_INTERVAL_MINUTES` (1) | classify threads with new customer mail and set priorities; fails while the daily token limit is reached or threads fail |
| `daily_digest` | daily at `DIGEST_SEND_TIME` (08:00) | sync, run classification until nothing is pending, finalize the previous day's digests while no sync runs, then send them |
| `weekly_digest` | Mondays at `DIGEST_SEND_TIME` | the same for the previous Monday-to-Sunday week |

A digest job gives sync and classification `DIGEST_WAIT_MINUTES` (30) in total; past that it sends nothing and fails without retry, so an admin can run it again. When a delivery fails, the digest job is retried after 2, 4 and 8 minutes, the delays of the delivery retries; a digest whose deliveries ran out of attempts needs a new revision. Retries are kept in memory, so a worker restart drops them.

Each job takes a Postgres advisory lock named after it, so starting several workers never runs the same job twice at once; a run that finds the lock taken is skipped. Every run is recorded in `job_run` with start and end time, attempt, processed count, per-step details and an error code. A run left `running` by a worker that died is marked failed with `interrupted` by the next run of that job.

After `JOB_ALERT_AFTER_FAILURES` (3) consecutive failed runs of a job, and at once for a failure a retry cannot fix, the worker emails `ALERT_RECIPIENTS` through `EMAIL_SENDER`; a job that stays broken alerts once until it succeeds again. Without recipients the alert is only logged.

The worker stops on Ctrl+C or SIGTERM after its running jobs finish, and exits with 2 when the database is unreachable or the configuration cannot be used at start (for example `MAIL_SOURCE=gmail`, which is not available yet).

Start the API and check it:

```bash
uvicorn app.main:app --reload
curl http://127.0.0.1:8000/health
```

Set `LOG_FORMAT=console` for human-readable logs during local development.

### Admin console sign-in

Only users registered with the CLI can sign in. An `admin` manages configuration; a `viewer` can read everything but change nothing except their own language. New users are viewers.

```bash
email-digest users add ada@example.com --role admin --name Ada   # add, or update and re-enable
email-digest users list
email-digest users disable ada@example.com                       # also ends their sessions
```

With `AUTH_MODE=dev`, signing in takes only a registered email address, without a password; use it for local development only. Google sign-in (`AUTH_MODE=google`) comes later. A session lasts `SESSION_TTL_HOURS` (12) and is kept in an HttpOnly cookie; set `SESSION_COOKIE_SECURE=true` when the console is served over HTTPS. Only a hash of the session token is stored.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/auth/config` | the sign-in mode, `dev` or `google` |
| `POST /api/auth/login` `{"email": ...}` | dev sign-in; `401 login_failed` for an unknown or disabled user |
| `POST /api/auth/logout` | end the current session |
| `GET /api/me` | the signed-in user: id, email, name, role, language |
| `PATCH /api/me` `{"language": "en" \| "zh-CN"}` | save the user's language |

Other `/api` endpoints answer `401 unauthorized` without a session and `403 forbidden` when a viewer tries to change something.

### Console read endpoints

Both roles can read these. They count the way the daily digest does: a thread belongs to every local business day (in `TIMEZONE`) on which it received kept customer mail, and to every group any of its mail reached. A thread not classified yet counts as `unclassified` with priority `medium`.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/overview?date=&group_id=` | threads per category and priority, excluded mail, and per-day totals of the 14 days up to `date` (default today); the day's numbers equal the daily digest of that day and group |
| `GET /api/threads` | threads with kept customer mail, latest customer mail first, paged by `page` and `page_size` (20, at most 100) |
| `GET /api/threads/{id}` | one thread: every message with original and cleaned text, groups and exclusion reason, and the stored model output |

`/api/threads` filters by `group_id`, `category`, `priority`, `status`, `needs_review` and the local dates `date_from` / `date_to` (both included, each optional). Repeat `category`, `priority` or `status` to match any of the values, e.g. `?priority=high&priority=medium`. Threads with only ads or notifications are left out; the excluded list will show them.

## Conventions

- Logs are structured (JSON by default). Each request is logged once with `request_id`, method, path, status, and duration; the id is returned in the `X-Request-ID` header.
- Errors return codes only, never display text: `{"error": {"code": "not_found"}}`, with optional `details` such as `[{"field": "query.limit", "code": "int_parsing"}]`. The admin console translates codes. Codes are defined in `app/core/errors.py`; raise `AppError` from application code.

Configuration is read from environment variables, then from `.env` in the repository root. Copy `.env.example` to `.env` in the repository root and adjust it. Environment variables take precedence over `.env`.
