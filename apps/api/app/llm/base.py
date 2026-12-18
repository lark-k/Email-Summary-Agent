"""The `LLMClient` interface and what goes in and out of one model call."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Any, ClassVar, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, NonNegativeInt


class LLMError(Exception):
    """The model service could not be reached or refused the call.

    Implementations raise it after their own transport retries; it is not an invalid
    answer, so the classification is not retried or sent to review because of it.
    """


class MessageInput(BaseModel):
    """One new customer mail of the thread, already cleaned."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sender_name: str | None = None
    sender_address: str
    sent_at: AwareDatetime
    text: str
    signature: str | None = None
    attachments: tuple[str, ...] = ()


class CategoryInput(BaseModel):
    """A category the model may choose, with the description used in the prompt."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    name: str
    description: str = ""
    description_zh: str = ""


class PromptExample(BaseModel):
    """One retrieved example. It is data in the user message, never a system instruction."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    example_id: int
    category: str
    subject: str | None = None
    text: str
    note: str | None = None


class ClassificationRequest(BaseModel):
    """Everything one classification sees; nothing else of the mail reaches the model."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # Trusted processing configuration, excluded from mail data and request serialization.
    processing_config: dict[str, Any] | None = Field(default=None, exclude=True, repr=False)
    # Stable sampling identity, never serialized into the prompt.
    thread_key: str | None = Field(default=None, exclude=True, repr=False)
    incomplete_history: bool = Field(default=False, exclude=True, repr=False)
    subject: str | None = None
    messages: tuple[MessageInput, ...] = Field(min_length=1)
    categories: tuple[CategoryInput, ...] = Field(min_length=1)
    examples: tuple[PromptExample, ...] = ()

    @property
    def has_attachments(self) -> bool:
        return any(m.attachments for m in self.messages)


class TokenUsage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    prompt_tokens: NonNegativeInt = 0
    completion_tokens: NonNegativeInt = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def __add__(self, other: Self) -> Self:
        return type(self)(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
        )


class LLMResponse(BaseModel):
    """The unvalidated answer of one call: JSON text or an already decoded object."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    content: str | dict[str, Any]
    model: str
    usage: TokenUsage = TokenUsage()


class LLMClient(ABC):
    """A model service. The caller validates the answer and asks again when it is invalid."""

    provider: ClassVar[str]

    @abstractmethod
    def classify(
        self,
        request: ClassificationRequest,
        *,
        errors: Sequence[str] = (),
        decision: str | None = None,
    ) -> LLMResponse:
        """Make one call. `errors` says what was wrong with the previous answer, if any.

        `decision` is a category code already chosen by the classifier. The summary
        must describe that category, and the answer does not choose another one.
        """

    def close(self) -> None:  # noqa: B027
        """Release network connections; clients without any have nothing to do."""
