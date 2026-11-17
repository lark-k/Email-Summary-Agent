"""A customer an admin maintains: display name, domains, special emails and a key flag.

One domain or one special email belongs to one customer. Which thread that points at
is decided later; this table only stores the rules.
"""

from sqlalchemy import CheckConstraint, ForeignKey, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class Customer(TimestampMixin, Base):
    """The display name and the rules that may identify the customer."""

    __tablename__ = "customer"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="name_not_empty"),
        CheckConstraint("name_key = lower(name_key)", name="name_key_lowercase"),
        CheckConstraint("length(name_key) > 0", name="name_key_not_empty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Shown as entered. `name_key` is the lowercase form used to reject a second copy.
    name: Mapped[str] = mapped_column(String(200))
    name_key: Mapped[str] = mapped_column(String(200), unique=True)
    key_customer: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )

    domains: Mapped[list["CustomerDomain"]] = relationship(
        back_populates="customer",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CustomerDomain.domain",
    )
    emails: Mapped[list["CustomerEmail"]] = relationship(
        back_populates="customer",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CustomerEmail.email",
    )


class CustomerDomain(TimestampMixin, Base):
    """A domain that belongs to one customer. The address is stored lowercase."""

    __tablename__ = "customer_domain"
    __table_args__ = (
        CheckConstraint("domain = lower(domain)", name="domain_lowercase"),
        CheckConstraint("length(domain) > 0", name="domain_not_empty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customer.id", ondelete="CASCADE"), index=True
    )
    domain: Mapped[str] = mapped_column(String(253), unique=True)

    customer: Mapped[Customer] = relationship(back_populates="domains")


class CustomerEmail(TimestampMixin, Base):
    """One sender address that identifies a customer when the domain must not.

    Free-mail senders are stored here. The address is lowercase.
    """

    __tablename__ = "customer_email"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint("length(email) > 0", name="email_not_empty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customer.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(String(320), unique=True)

    customer: Mapped[Customer] = relationship(back_populates="emails")
