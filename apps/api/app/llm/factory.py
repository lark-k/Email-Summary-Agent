"""Pick the `LLMClient` implementation from `LLM_PROVIDER`."""

from app.core.config import Settings
from app.llm.base import LLMClient
from app.llm.fake import FakeLLM


def create_llm_client(settings: Settings) -> LLMClient:
    if settings.llm_provider == "fake":
        return FakeLLM()
    raise NotImplementedError(f"LLM_PROVIDER={settings.llm_provider} is not available yet")
