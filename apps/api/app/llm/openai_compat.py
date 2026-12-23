"""`OpenAICompatClient`: chat completions with JSON output on any OpenAI-compatible service.

The call log has the provider, endpoint host, region, model, token counts and the names of
the mail fields sent; never mail content, prompts, answers or provider error bodies.
"""

import time
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlsplit

import httpx2
import structlog

from app.llm.base import ClassificationRequest, LLMClient, LLMError, LLMResponse, TokenUsage
from app.llm.budget import TokenBudget
from app.llm.prompt import PromptRules, build_messages, input_fields

logger = structlog.get_logger(__name__)

RETRY_STATUS = frozenset({408, 429, 500, 502, 503, 504})
BACKOFF_SECONDS = 1.0
MAX_BACKOFF_SECONDS = 30.0


class OpenAICompatClient(LLMClient):
    provider = "openai"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        rules: PromptRules,
        budget: TokenBudget,
        timeout: float = 30.0,
        max_retries: int = 2,
        temperature: float = 0.0,
        max_output_tokens: int = 1024,
        region: str = "",
        transport: httpx2.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.url = f"{base_url.rstrip('/')}/chat/completions"
        self.endpoint = urlsplit(self.url).hostname or ""
        self.model = self._request_model(model)
        self.rules = rules
        self.budget = budget
        self.max_retries = max_retries
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self.timeout = timeout
        self.region = region
        self._sleep = sleep
        self._http = httpx2.Client(
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def _request_model(self, name: str) -> str:
        # Older snapshots pinned the retired name for non-thinking DeepSeek Chat.
        # Keep their identifiers intact and adapt only the official API request.
        if self.endpoint == "api.deepseek.com" and name == "deepseek-chat":
            return "deepseek-flash"
        return name

    def classify(
        self,
        request: ClassificationRequest,
        *,
        errors: Sequence[str] = (),
        decision: str | None = None,
    ) -> LLMResponse:
        self.budget.check()
        config = request.processing_config
        model = config["model"] if config else {}
        rules = (
            PromptRules.model_validate(config["pipeline"]["prompt_rules"]) if config else self.rules
        )
        if model and (
            model["llm_provider"] != self.provider
            or model["llm_base_url"].rstrip("/") + "/chat/completions" != self.url
        ):
            raise LLMError("client does not match active configuration")
        selected_model = self._request_model(model.get("llm_model", self.model))
        body = {
            "model": selected_model,
            "messages": build_messages(request, rules, errors, decision=decision),
            "response_format": {"type": "json_object"},
            "temperature": model.get("llm_temperature", self.temperature),
            "max_tokens": model.get("llm_max_output_tokens", self.max_output_tokens),
            "stream": False,
        }
        if self.endpoint == "api.deepseek.com" and selected_model == "deepseek-flash":
            # Keep the output allowance for the structured summary.
            body["thinking"] = {"type": "disabled"}
        log = logger.bind(
            provider=self.provider,
            endpoint=self.endpoint,
            region=model.get("llm_region", self.region) or None,
            model=selected_model,
            input_fields=input_fields(request),
            messages=len(request.messages),
            retry_of_invalid=bool(errors),
        )
        started = time.monotonic()
        data, attempts = self._post(
            body,
            log,
            max_retries=model.get("llm_max_retries", self.max_retries),
            timeout=model.get("llm_timeout_seconds", self.timeout),
        )
        usage = _usage(data)
        model = data.get("model") if isinstance(data.get("model"), str) else selected_model
        self.budget.record(self.provider, model, usage)
        log.info(
            "llm_call",
            served_by=model,
            attempts=attempts,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            duration_ms=round((time.monotonic() - started) * 1000),
        )
        return LLMResponse(content=_content(data), model=model, usage=usage)

    def _post(
        self, body: dict[str, Any], log: Any, *, max_retries: int, timeout: float
    ) -> tuple[dict[str, Any], int]:
        """The decoded response and the number of attempts it took."""
        attempt = 0
        while True:
            attempt += 1
            result, status = self._attempt(body, timeout=timeout)
            if isinstance(result, dict):
                return result, attempt
            retryable = status is None or status in RETRY_STATUS
            if not retryable or attempt > max_retries:
                log.error("llm_call_failed", attempts=attempt, status=status, error=result)
                raise LLMError(f"model call failed: {result}")
            log.warning("llm_call_retry", attempt=attempt, status=status, error=result)
            self._sleep(min(BACKOFF_SECONDS * 2 ** (attempt - 1), MAX_BACKOFF_SECONDS))

    def _attempt(
        self, body: dict[str, Any], *, timeout: float
    ) -> tuple[dict[str, Any] | str, int | None]:
        """The decoded response, or an error code with the HTTP status when there was one."""
        try:
            response = self._http.post(self.url, json=body, timeout=timeout)
        except httpx2.TimeoutException:
            return "timeout", None
        except httpx2.TransportError as exc:
            return type(exc).__name__, None
        if response.status_code != 200:
            return f"http_{response.status_code}", response.status_code
        try:
            data = response.json()
        except ValueError:
            return "invalid_response", 200
        if not isinstance(data, dict) or not isinstance(data.get("choices"), list):
            return "invalid_response", 200
        return data, 200


def _usage(data: dict[str, Any]) -> TokenUsage:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return TokenUsage()

    def count(key: str) -> int:
        value = usage.get(key)
        return value if isinstance(value, int) and value >= 0 else 0

    return TokenUsage(
        prompt_tokens=count("prompt_tokens"), completion_tokens=count("completion_tokens")
    )


def _content(data: dict[str, Any]) -> str:
    """The answer text; a missing or empty one fails validation like any other bad answer."""
    choices = data["choices"]
    message = choices[0].get("message") if choices and isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    return content if isinstance(content, str) else ""
