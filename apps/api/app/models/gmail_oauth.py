"""One encrypted refresh token per mailbox. The plaintext is never stored."""

from sqlalchemy import CheckConstraint, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class GmailOAuthToken(TimestampMixin, Base):
    __tablename__ = "gmail_oauth_token"
    __table_args__ = (
        CheckConstraint("purpose IN ('collector', 'sender')", name="purpose"),
        CheckConstraint("length(scope) > 0", name="scope_present"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    purpose: Mapped[str] = mapped_column(String(16), unique=True)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    scope: Mapped[str] = mapped_column(String(200))
