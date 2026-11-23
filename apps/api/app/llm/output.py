"""The classification output schema and its validation."""

import json
from collections.abc import Collection
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)

from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import CategoryCode, Signal

SUMMARY_MAX_CHARS = 500
TEXT_MAX_CHARS = 300
MODEL_SIGNALS = tuple(s for s in Signal if s is not Signal.HAS_ATTACHMENT)


def _blank_to_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


Summary = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=SUMMARY_MAX_CHARS)
]
OptionalText = Annotated[
    Annotated[str, StringConstraints(strip_whitespace=True, max_length=TEXT_MAX_CHARS)] | None,
    BeforeValidator(_blank_to_none),
]


class ClassificationOutput(BaseModel):
    """A valid answer. Every key is required; `customer` and `ask` may be null."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    category: Annotated[
        str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", min_length=1, max_length=64)
    ]
    confidence: float = Field(ge=0, le=1, strict=True, allow_inf_nan=False)
    summary_en: Summary
    summary_zh: Summary
    # Customer or company name, inferred from the signature and the sender.
    customer: OptionalText
    # What the customer asks for.
    ask: OptionalText
    signals: tuple[Signal, ...]
    is_marketing: bool = Field(strict=True)


class InvalidOutputError(ValueError):
    """The answer does not fit the schema. `errors` never quote the answer itself."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = tuple(errors)


@dataclass(frozen=True)
class ParsedOutput:
    output: ClassificationOutput
    # Signal values the model gave that are not model signals; they are left out.
    dropped_signals: tuple[str, ...] = ()


def _signals(raw: list[Any], has_attachments: bool) -> tuple[list[Signal], list[str]]:
    given = {str(value) for value in raw}
    kept = [s for s in MODEL_SIGNALS if s.value in given]
    if has_attachments:
        kept.append(Signal.HAS_ATTACHMENT)
    dropped = [value for value in dict.fromkeys(map(str, raw)) if value not in MODEL_SIGNALS]
    return kept, dropped


def _describe(error: Any) -> str:
    location = ".".join(str(part) for part in error["loc"]) or "output"
    return f"{location}: {error['msg']}"


def parse_output(
    content: str | dict[str, Any],
    *,
    has_attachments: bool,
    allowed: Collection[str] | None = None,
    decided: tuple[str, float, bool] | None = None,
) -> ParsedOutput:
    """Validate an answer. Signals come in schema order; `has_attachment` is set by code.

    `allowed` is the active catalog. Without it, only the seeded category codes are accepted.
    """
    data: object = content
    if isinstance(content, str):
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            raise InvalidOutputError(["output: not valid JSON"]) from None
    if not isinstance(data, dict):
        raise InvalidOutputError(["output: must be a JSON object"])

    data = dict(data)
    if decided is not None:
        category, confidence, is_marketing = decided
        data["category"] = category
        data["confidence"] = confidence
        data["is_marketing"] = is_marketing
    dropped: list[str] = []
    if isinstance(data.get("signals"), list):
        data["signals"], dropped = _signals(data["signals"], has_attachments)
    try:
        output = ClassificationOutput.model_validate(data)
    except ValidationError as exc:
        errors = exc.errors(include_url=False, include_input=False, include_context=False)
        raise InvalidOutputError([_describe(e) for e in errors]) from None
    permitted = set(allowed) if allowed is not None else {item.value for item in CategoryCode}
    permitted.add(UNCLASSIFIED_CODE)
    if output.category not in permitted:
        raise InvalidOutputError(["category: not an offered category"])
    return ParsedOutput(output, tuple(dropped))
