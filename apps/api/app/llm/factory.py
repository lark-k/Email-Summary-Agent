"""Pick the `LLMClient` and the category `Classifier` from settings."""

from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.llm.base import LLMClient
from app.llm.budget import DbTokenBudget
from app.llm.classifier import Classifier, FakeClassifier
from app.llm.fake import FakeLLM
from app.llm.jev import JevClassifier
from app.llm.openai_compat import OpenAICompatClient
from app.llm.prompt import PromptRules, load_prompt_rules


def create_llm_client(
    settings: Settings,
    session_factory: sessionmaker[Session] | None = None,
    *,
    effective_config: dict[str, Any] | None = None,
) -> LLMClient:
    """`session_factory` keeps the daily token count of the real client; FakeLLM needs none."""
    if effective_config is not None:
        # Credentials stay in the current environment; behavioral parameters are pinned.
        settings = settings.model_copy(update=effective_config["model"])
    if settings.llm_provider == "fake":
        return FakeLLM()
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


def create_classifier(
    settings: Settings, effective_config: dict[str, Any] | None = None
) -> Classifier | None:
    """The category model named by the snapshot. Its key stays in the environment."""
    if effective_config and effective_config.get("workflows"):
        # The new workflows resolve their own classifiers. Do not require an unused Jev key.
        return None
    provider = settings.classifier_provider
    model = settings.classifier_model
    recorded = (effective_config or {}).get("model") or {}
    if isinstance(recorded, dict):
        if recorded.get("classifier_provider") in ("fake", "jev"):
            provider = recorded["classifier_provider"]
        if isinstance(recorded.get("classifier_model"), str) and recorded["classifier_model"]:
            model = recorded["classifier_model"]
    if provider == "fake" or model == FakeClassifier.model:
        return FakeClassifier()
    if settings.typesafe_api_key is None:
        raise ValueError("TYPESAFE_API_KEY is required when CLASSIFIER_PROVIDER=jev")
    return JevClassifier(
        base_url=settings.typesafe_base_url,
        api_key=settings.typesafe_api_key.get_secret_value(),
        model=model,
    )
