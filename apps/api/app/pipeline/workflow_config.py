"""Validated, immutable inputs to the two classification workflows."""

import re
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.llm.fake import FakeLLM

LICENSE_LABELS = {
    "activation": "Activation failure with an existing license or key",
    "reset": "Reset or release an existing license or device binding",
    "trial": "A new free trial or evaluation license",
    "renew": "Extend an existing license, excluding invoice-only requests",
    "unclassified": "No clear request for one of the four license actions",
}
PLATFORM_BUNDLE = "3a63d66f1ef2744f3701186227fb9276fc6f2bc9be1d3e2e4a5e32d5c0ddf41e"
LICENSE_BUNDLE = "6dc504b4efb13fe8fdfd4b69b628ffef4cfc205beaefead79d32d07ad73f5bf2"
Intent = Literal["activation", "reset", "trial", "renew", "unclassified"]
Probability = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Model(Config):
    provider: Literal["f94", "gliner", "llm"]
    version: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,127}$")
    languages: tuple[Literal["en", "zh"], ...] = Field(default=("en", "zh"), min_length=1)
    prompt: str = Field(default="", max_length=2000, pattern=r"^[\x09\x0a\x0d\x20-\x7e]*$")
    # Omit the default so existing deployments retain their exact snapshot hashes.
    registered: bool = Field(default=False, strict=True, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def validate_model(self) -> Self:
        if self.registered and self.provider != "f94":
            raise ValueError("Only fitted classifiers can use the private registry")
        if self.provider == "f94" and not re.fullmatch("[a-f0-9]{64}", self.version):
            raise ValueError("F94 requires the SHA-256 of the trained bundle")
        if self.provider == "gliner" and not re.fullmatch(r"[\w.-]+", self.version):
            raise ValueError("Expected a checkpoint directory name")
        if self.provider == "f94" and self.prompt:
            raise ValueError("F94 has frozen features and no editable prompt")
        return self


class Workflow(Config):
    strategy: Literal["single", "fallback", "top3", "vote"] = "single"
    models: tuple[Model, ...]
    review: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_strategy(self) -> Self:
        required = {"single": 1, "fallback": 2, "top3": 2, "vote": 3}
        if len(self.models) != required[self.strategy]:
            raise ValueError("Incorrect model count for strategy")
        if self.strategy == "vote" and len({(m.provider, m.version) for m in self.models}) != 3:
            raise ValueError("Voting needs three distinct models")
        if self.strategy == "top3" and self.models[1].provider == "f94":
            raise ValueError("Top-three adjudication needs a configurable label set")
        return self


class Platform(Workflow):
    models: tuple[Model, ...] = (Model(provider="f94", version=PLATFORM_BUNDLE),)
    thresholds: dict[str, Probability] = Field(default_factory=dict)
    review: tuple[str, ...] = ()
    sample_rate: Probability = 0.05
    fit_threshold: Probability = 0.70


class License(Workflow):
    models: tuple[Model, ...] = (Model(provider="f94", version=LICENSE_BUNDLE),)
    # LR decision values are unbounded. Never apply platform probability limits to them.
    thresholds: dict[Intent, float] = Field(default_factory=dict)
    probability_thresholds: dict[Intent, Probability] = Field(default_factory=dict)
    review: tuple[Intent, ...] = ()
    renewal_cut: Literal[-0.5] = -0.5
    specialist_cut: Literal[0] = 0


class Workflows(Config):
    platform: Platform = Platform()
    license: License = License()

    @classmethod
    def offline(cls) -> Self:
        """Two deterministic lines for the file demo without installed model bundles."""
        models = (Model(provider="llm", version=FakeLLM.model),)
        return cls(platform=Platform(models=models), license=License(models=models))
