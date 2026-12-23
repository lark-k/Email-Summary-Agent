# API, worker and CLI image. Build from apps/api; compose.yaml runs it as api, worker and migrate.
# Where Docker Hub is unreachable, pass a mirror, e.g. public.ecr.aws/docker/library/python:3.12-slim.
ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, against an empty package, so code changes reuse this layer.
COPY pyproject.toml README.md ./
RUN mkdir app && touch app/__init__.py && pip install . && rm -rf app

COPY app ./app
COPY alembic.ini ./
RUN pip install --no-deps --force-reinstall .

RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data/outbox /data/model-bundles /app/digest-preview \
    && chown app /data/outbox /data/model-bundles /app/digest-preview
USER app

ENV OUTBOX_DIR=/data/outbox
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
