"""Build the LLM client from pinned settings and deployment credentials."""

from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.llm.base import LLMClient
from app.llm.budget import DbTokenBudget
from app.llm.fake import FakeLLM
from app.llm.openai_compat import OpenAICompatClient
from app.llm.prompt import PromptRules, load_prompt_rules

MODEL_FIELDS = (
    "llm_provider",
    "llm_base_url",
    "llm_model",
    "llm_region",
    "llm_temperature",
    "llm_max_output_tokens",
    "llm_timeout_seconds",
    "llm_max_retries",
)


def pinned_model(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Read only supported model settings, even from an older snapshot."""
    return {k: v for k, v in snapshot["model"].items() if k in MODEL_FIELDS}


def summary_provider(settings: Settings, snapshot: dict[str, Any] | None = None) -> str:
    """Resolve the same provider for startup, budget checks and each model call."""
    model = pinned_model(snapshot) if snapshot is not None else {}
    provider = model.get("llm_provider", settings.llm_provider)
    if settings.llm_require_real:
        if settings.llm_api_key is None:
            raise ValueError("Real summaries require LLM_API_KEY")
        if settings.llm_provider != "openai":
            raise ValueError("Real summaries require LLM_PROVIDER=openai")
        if provider != "openai":
            raise ValueError(
                "This configuration pins simulated summaries. Check the active snapshot."
            )
        if model.get("llm_base_url", settings.llm_base_url).rstrip("/") != settings.llm_base_url:
            raise ValueError("The pinned summary endpoint does not match LLM_BASE_URL")
    return provider


def create_llm_client(
    settings: Settings,
    session_factory: sessionmaker[Session] | None = None,
    *,
    effective_config: dict[str, Any] | None = None,
) -> LLMClient:
    """`session_factory` keeps the daily token count of the real client; FakeLLM needs none."""
    if summary_provider(settings, effective_config) == "fake":
        return FakeLLM()
    if effective_config is not None:
        # Credentials stay in the current environment; behavioral parameters are pinned.
        settings = settings.model_copy(update=pinned_model(effective_config))
    if settings.llm_api_key is None:
        raise ValueError("LLM_API_KEY is required when LLM_PROVIDER=openai")
    if session_factory is None:
        raise ValueError("LLM_PROVIDER=openai needs a database session for the token budget")
    return OpenAICompatClient(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key.get_secret_value(),
        model=settings.llm_model,
        rules=PromptRules.model_validate(effective_config["pipeline"]["prompt_rules"])
        if effective_config
        else load_prompt_rules(settings.llm_prompt_file),
        budget=DbTokenBudget(session_factory, settings.llm_daily_token_limit, settings.tz),
        timeout=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
        temperature=settings.llm_temperature,
        max_output_tokens=settings.llm_max_output_tokens,
        region=settings.llm_region,
    )
