from typing import TYPE_CHECKING, Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import EMPTY_ARRAY, EMPTY_JSON_ARRAY, Base, TimestampMixin
from app.models.enums import Priority, ResultSource, enum_type

if TYPE_CHECKING:
    from app.models.category import Category
    from app.models.thread import Thread


class Classification(TimestampMixin, Base):
    """Current classification and summary of a thread."""

    __tablename__ = "classification"
    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("thread.id", ondelete="CASCADE"), unique=True)
    # Latest customer message included; a newer one triggers reclassification.
    classified_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("message.id", ondelete="SET NULL")
    )

    category_id: Mapped[int | None] = mapped_column(ForeignKey("category.id"), index=True)
    confidence: Mapped[float | None]
    # Every business-category probability from the classifier, highest first.
    category_scores: Mapped[list[dict[str, Any]]] = mapped_column(
        default=list, server_default=EMPTY_JSON_ARRAY
    )
    platform_result: Mapped[dict[str, Any] | None]
    is_marketing: Mapped[bool | None]
    summary_en: Mapped[str | None] = mapped_column(Text)
    summary_zh: Mapped[str | None] = mapped_column(Text)
    customer: Mapped[str | None] = mapped_column(Text)
    ask: Mapped[str | None] = mapped_column(Text)
    signals: Mapped[list[str]] = mapped_column(default=list, server_default=EMPTY_ARRAY)
    # Computed from the category default and boost rules; a manual override locks it.
    priority: Mapped[Priority | None] = mapped_column(enum_type(Priority, "priority"), index=True)

    needs_review: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    # `ReviewReason` codes such as `low_confidence` or `invalid_output`.
    review_reasons: Mapped[list[str]] = mapped_column(default=list, server_default=EMPTY_ARRAY)

    source: Mapped[ResultSource] = mapped_column(
        enum_type(ResultSource, "result_source"),
        default=ResultSource.LIVE,
        server_default=ResultSource.LIVE.value,
    )
    # Fields corrected by annotation; reprocessing must not overwrite them.
    locked_fields: Mapped[list[str]] = mapped_column(default=list, server_default=EMPTY_ARRAY)
    # Immutable processing configuration; legacy results remain unattributed.
    effective_config_hash: Mapped[str | None] = mapped_column(String(64))
    effective_config_id: Mapped[int | None] = mapped_column(ForeignKey("effective_config.id"))
    # Example ids, example set version, retrieval method and scores used in the prompt.
    examples_used: Mapped[list[dict[str, Any]]] = mapped_column(
        default=list, server_default=EMPTY_JSON_ARRAY
    )

    thread: Mapped["Thread"] = relationship(back_populates="classification")
    category: Mapped["Category | None"] = relationship()
