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

Configuration is read from environment variables, then from `.env` in the repository root. Copy `.env.example` to `.env` in the repository root and adjust it. Environment variables take precedence over `.env`.
