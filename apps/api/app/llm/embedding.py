"""Optional embedding clients. The snapshot names the model; the API key stays in the environment.

Vectors are 1536-dimensional, the size of `example.embedding`. A missing model, a different
model, or a hash that no longer matches the text means the vector is stale and is not searched.
"""

import hashlib
import math
from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Any

import httpx2
import structlog

from app.core.config import Settings

logger = structlog.get_logger(__name__)

EMBEDDING_DIMENSIONS = 1536
_BATCH = 16


class EmbeddingError(Exception):
    """The embedding service could not be reached or returned an unusable vector."""


class EmbeddingClient(ABC):
    provider: str
    model: str

    @property
    def identity(self) -> str:
        return f"{self.provider}:{self.model}"

    @abstractmethod
    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """One vector per text, in order, each of length `EMBEDDING_DIMENSIONS`."""

    def close(self) -> None:  # noqa: B027
        """Release network connections; clients without any have nothing to do."""


class FakeEmbedding(EmbeddingClient):
    """Deterministic local vectors, so tests and offline runs need no embedding service."""

    provider = "fake"

    def __init__(self, model: str = "fake-hash-v1") -> None:
        self.model = model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [_hash_vector(text) for text in texts]


class OpenAIEmbedding(EmbeddingClient):
    """`POST {base_url}/embeddings` on an OpenAI-compatible service."""

    provider = "openai"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 30.0,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        self.model = model
        self.timeout = timeout
        self.url = f"{base_url.rstrip('/')}/embeddings"
        self._http = httpx2.Client(
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        ordered: list[list[float] | None] = [None] * len(texts)
        for start in range(0, len(texts), _BATCH):
            chunk = list(texts[start : start + _BATCH])
            rows = self._post(chunk).get("data")
            if not isinstance(rows, list) or len(rows) != len(chunk):
                raise EmbeddingError("invalid_response")
            for row in rows:
                if not isinstance(row, dict):
                    raise EmbeddingError("invalid_response")
                index = row.get("index")
                if not isinstance(index, int) or not 0 <= index < len(chunk):
                    raise EmbeddingError("invalid_response")
                ordered[start + index] = _checked(row.get("embedding"))
        if any(vector is None for vector in ordered):
            raise EmbeddingError("invalid_response")
        return [vector for vector in ordered if vector is not None]

    def _post(self, texts: Sequence[str]) -> dict[str, Any]:
        # The body contains the text, so a failure log records only the status.
        body = {
            "model": self.model,
            "input": list(texts),
            "dimensions": EMBEDDING_DIMENSIONS,
        }
        try:
            response = self._http.post(self.url, json=body, timeout=self.timeout)
        except httpx2.HTTPError as exc:
            logger.warning("embedding_call_failed", error=type(exc).__name__, count=len(texts))
            raise EmbeddingError(type(exc).__name__) from exc
        if response.status_code != 200:
            logger.warning("embedding_call_failed", status=response.status_code, count=len(texts))
            raise EmbeddingError(f"http_{response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise EmbeddingError("invalid_response") from exc
        if not isinstance(payload, dict):
            raise EmbeddingError("invalid_response")
        return payload


def embedding_document(subject: str | None, text: str) -> str:
    return f"{subject or ''}\n{text}"


def embedding_text_hash(subject: str | None, text: str) -> str:
    """Identity of the text a vector was computed from."""
    return hashlib.sha256(embedding_document(subject, text).encode()).hexdigest()


def embedding_settings(settings: Settings) -> dict[str, Any] | None:
    """Snapshot value. `None` keeps full-text retrieval. The API key is never included."""
    if settings.embedding_provider == "none":
        return None
    return {
        "provider": settings.embedding_provider,
        "model": settings.embedding_model,
        "dimensions": EMBEDDING_DIMENSIONS,
        "base_url": settings.embedding_base_url.rstrip("/"),
    }


def create_embedding_client(
    snapshot: dict[str, Any] | None, settings: Settings
) -> EmbeddingClient | None:
    """A client for the snapshot's model, or None when retrieval stays on full text."""
    spec = (snapshot or {}).get("embedding")
    if not isinstance(spec, dict):
        return None
    model = spec.get("model")
    if not isinstance(model, str) or not model or spec.get("dimensions") != EMBEDDING_DIMENSIONS:
        if (
            isinstance(spec.get("dimensions"), int)
            and spec.get("dimensions") != EMBEDDING_DIMENSIONS
        ):
            logger.warning("embedding_dimensions_unsupported", dimensions=spec.get("dimensions"))
        return None
    provider = spec.get("provider")
    if provider == "fake":
        return FakeEmbedding(model)
    if provider == "openai":
        if settings.embedding_api_key is None:
            logger.warning("embedding_api_key_missing")
            return None
        return OpenAIEmbedding(
            base_url=str(spec.get("base_url") or settings.embedding_base_url),
            api_key=settings.embedding_api_key.get_secret_value(),
            model=model,
            timeout=settings.embedding_timeout_seconds,
        )
    return None


def _checked(vector: object) -> list[float]:
    if (
        not isinstance(vector, list)
        or len(vector) != EMBEDDING_DIMENSIONS
        or not all(isinstance(value, (int, float)) for value in vector)
    ):
        raise EmbeddingError("invalid_vector")
    return [float(value) for value in vector]


def _hash_vector(text: str) -> list[float]:
    acc = [0.0] * EMBEDDING_DIMENSIONS
    for token in text.casefold().split() or ["empty"]:
        digest = hashlib.sha256(token.encode()).digest()
        for offset in range(0, len(digest) - 1, 2):
            index = int.from_bytes(digest[offset : offset + 2], "big") % EMBEDDING_DIMENSIONS
            acc[index] += 1.0 if digest[offset] % 2 == 0 else -1.0
    norm = math.sqrt(sum(value * value for value in acc)) or 1.0
    return [value / norm for value in acc]
