from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.enums import DigestLanguage, DigestPeriod, enum_type

if TYPE_CHECKING:
    from app.models.category import Category
    from app.models.mail_group import MailGroup


class RecipientRule(TimestampMixin, Base):
    """Who receives which digest.

    Scope is the intersection of the group and the category; a null side means all.
    Each rule produces its own digest, even when recipients overlap with another rule.
    """

    __tablename__ = "recipient_rule"
    __table_args__ = (CheckConstraint("cardinality(recipients) > 0", name="has_recipients"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    period: Mapped[DigestPeriod] = mapped_column(enum_type(DigestPeriod, "digest_period"))
    mail_group_id: Mapped[int | None] = mapped_column(ForeignKey("mail_group.id"), index=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("category.id"), index=True)
    # Stored lowercase.
    recipients: Mapped[list[str]]
    language: Mapped[DigestLanguage] = mapped_column(
        enum_type(DigestLanguage, "digest_language"),
        default=DigestLanguage.EN,
        server_default=DigestLanguage.EN.value,
    )
    skip_if_empty: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    enabled: Mapped[bool] = mapped_column(default=True, server_default=text("true"))

    mail_group: Mapped["MailGroup | None"] = relationship()
    category: Mapped["Category | None"] = relationship()
