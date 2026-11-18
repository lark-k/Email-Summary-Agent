"""A department scope: which groups, categories and customers a person may see.

An empty side means that side is not limited. A thread is inside a scope when every
limited side matches; several chosen values on one side match if any of them does.
"""

from sqlalchemy import CheckConstraint, Column, ForeignKey, String, Table
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.category import Category
from app.models.customer import Customer
from app.models.mail_group import MailGroup
from app.models.user import AppUser

scope_group = Table(
    "scope_group",
    Base.metadata,
    Column("scope_id", ForeignKey("department_scope.id", ondelete="CASCADE"), primary_key=True),
    Column("mail_group_id", ForeignKey("mail_group.id", ondelete="CASCADE"), primary_key=True),
)

scope_category = Table(
    "scope_category",
    Base.metadata,
    Column("scope_id", ForeignKey("department_scope.id", ondelete="CASCADE"), primary_key=True),
    Column("category_id", ForeignKey("category.id", ondelete="CASCADE"), primary_key=True),
)

scope_customer = Table(
    "scope_customer",
    Base.metadata,
    Column("scope_id", ForeignKey("department_scope.id", ondelete="CASCADE"), primary_key=True),
    Column("customer_id", ForeignKey("customer.id", ondelete="CASCADE"), primary_key=True),
)

scope_member = Table(
    "scope_member",
    Base.metadata,
    Column("scope_id", ForeignKey("department_scope.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True),
)


class DepartmentScope(TimestampMixin, Base):
    """One named view of the mailbox. Membership is many users to many scopes."""

    __tablename__ = "department_scope"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="name_not_empty"),
        CheckConstraint("name_key = lower(name_key)", name="name_key_lowercase"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    name_key: Mapped[str] = mapped_column(String(200), unique=True)

    groups: Mapped[list[MailGroup]] = relationship(secondary=scope_group)
    categories: Mapped[list[Category]] = relationship(secondary=scope_category)
    customers: Mapped[list[Customer]] = relationship(secondary=scope_customer)
    members: Mapped[list[AppUser]] = relationship(secondary=scope_member)
