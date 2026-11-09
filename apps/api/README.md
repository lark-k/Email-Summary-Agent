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

Configuration is read from environment variables or a `.env` file. Copy `.env.example` from the repository root to `.env` and adjust it.
