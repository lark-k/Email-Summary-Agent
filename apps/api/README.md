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

Start the API and check it:

```bash
uvicorn app.main:app --reload
curl http://127.0.0.1:8000/health
```

Set `LOG_FORMAT=console` for human-readable logs during local development.

## Conventions

- Logs are structured (JSON by default). Each request is logged once with `request_id`, method, path, status, and duration; the id is returned in the `X-Request-ID` header.
- Errors return codes only, never display text: `{"error": {"code": "not_found"}}`, with optional `details` such as `[{"field": "query.limit", "code": "int_parsing"}]`. The admin console translates codes. Codes are defined in `app/core/errors.py`; raise `AppError` from application code.

Configuration is read from environment variables, then from `.env` in the repository root. Copy `.env.example` to `.env` in the repository root and adjust it. Environment variables take precedence over `.env`.
