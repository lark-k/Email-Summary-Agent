"""Capture model decisions before coordination, summary generation or human edits."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.llm import ClassificationResult
from app.models import Annotation, AnnotationConfirmation, Message, ModelPrediction
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import ReviewReason
from app.pipeline.coordination import category_confidence

if TYPE_CHECKING:
    from app.pipeline.classify import ClassificationPolicy


@dataclass(kw_only=True)
class PredictionLog:
    """One input's transient rows. Only the caller's thread adds them to its session."""

    thread_id: int
    effective_config_id: int | None
    source: Literal["live", "reprocess", "eval"]
    message_id: int | None = None
    confirmation_id: int | None = None
    batch_job_id: int | None = None
    rows: list[ModelPrediction] = field(default_factory=list, init=False)

    def record(self, workflow: Literal["platform", "license"], prediction: dict[str, Any]) -> None:
        # These flags describe this line's decision, even for a preview that cannot
        # dispatch or a platform suggestion later resolved by License coordination.
        reasons = list(prediction["reasons"])
        code = prediction["code"]
        scores = dict(prediction["scores"])
        if workflow == "platform":
            automatic = prediction["automatic"]
            confidence = category_confidence(prediction)
        else:
            automatic = not reasons and code != UNCLASSIFIED_CODE
            # F94 License decision values are unbounded, not probabilities.
            confidence = None if prediction["provider"] == "f94" else scores.get(code)
        self.rows.append(
            ModelPrediction(
                thread_id=self.thread_id,
                message_id=self.message_id,
                confirmation_id=self.confirmation_id,
                batch_job_id=self.batch_job_id,
                effective_config_id=self.effective_config_id,
                source=self.source,
                workflow=workflow,
                provider=prediction["provider"],
                model_version=prediction["model"],
                predicted_category=code,
                scores=scores,
                confidence=confidence,
                automatic=automatic,
                needs_review=bool(reasons),
                review_reasons=reasons,
                created_at=datetime.now(UTC),
            )
        )

    def summary(
        self, provider: str, result: ClassificationResult, policy: "ClassificationPolicy"
    ) -> None:
        output = result.output
        if output is not None:
            self.single(
                provider,
                result.model,
                (output.category, output.confidence, output.is_marketing),
                review_low=output.confidence < policy.threshold(output.category),
            )

    def single(
        self,
        provider: str,
        model: str,
        decision: tuple[str, float, bool],
        *,
        review_low: bool,
        scores: dict[str, float] | None = None,
    ) -> None:
        """Older snapshots use a category classifier or the summary model alone."""
        code, confidence, marketing = decision
        reasons = []
        if review_low:
            reasons.append(ReviewReason.LOW_CONFIDENCE.value)
        if marketing:
            reasons.append(ReviewReason.POSSIBLE_MARKETING.value)
        self.record(
            "platform",
            {
                "provider": provider,
                "model": model,
                "code": code,
                "scores": scores if scores else {code: confidence},
                "automatic": not reasons and code != UNCLASSIFIED_CODE,
                "reasons": reasons,
            },
        )


def prediction_history(session: Session, thread_id: int) -> list[ModelPrediction]:
    """Include prior threads merged into this one without rewriting the evidence."""
    messages = select(Message.id).where(Message.thread_id == thread_id)
    confirmations = (
        select(AnnotationConfirmation.id)
        .join(Annotation, Annotation.id == AnnotationConfirmation.annotation_id)
        .where(Annotation.thread_id == thread_id)
    )
    return list(
        session.scalars(
            select(ModelPrediction)
            .where(
                or_(
                    ModelPrediction.thread_id == thread_id,
                    ModelPrediction.message_id.in_(messages),
                    ModelPrediction.confirmation_id.in_(confirmations),
                )
            )
            .order_by(ModelPrediction.created_at, ModelPrediction.id)
        )
    )
