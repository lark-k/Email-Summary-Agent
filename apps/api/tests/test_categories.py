import re
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import UNCLASSIFIED_CODE, Category, Classification, PriorityRule, Thread
from app.models.enums import CategoryCode, Priority

# The business categories as listed in the README, in order, plus Unclassified.
EXPECTED_NAMES = [
    "Tech support(Others-Desktop)",
    "Tech support(Others-Enterprise)",
    "Tech support(reset)",
    "Tech support(Activation)",
    "Tech support(Others-App)",
    "Invoice( Extend)",
    "Invoice( New)",
    "Inquiry",
    "Free Trial( New)",
    "Quote( Extend)",
    "Quote( New)",
    "Demo",
    "Unclassified",
]

CJK = re.compile(r"[\u4e00-\u9fff]")


def categories(session: Session) -> list[Category]:
    return list(session.scalars(select(Category).order_by(Category.sort_order)))


class TestSeed:
    def test_business_categories_plus_unclassified(self, db_session: Session) -> None:
        assert [c.name for c in categories(db_session)] == EXPECTED_NAMES

    def test_unclassified_is_last(self, db_session: Session) -> None:
        assert categories(db_session)[-1].code == UNCLASSIFIED_CODE

    def test_codes_are_snake_case_identifiers(self, db_session: Session) -> None:
        codes = [c.code for c in categories(db_session)]

        assert all(re.fullmatch(r"[a-z][a-z0-9_]*", code) for code in codes)
        assert len(set(codes)) == len(codes)

    def test_codes_match_the_category_enum(self, db_session: Session) -> None:
        assert [c.code for c in categories(db_session)] == list(CategoryCode)

    def test_every_category_has_english_and_chinese_description(self, db_session: Session) -> None:
        for category in categories(db_session):
            assert category.description_en.strip(), category.name
            assert not CJK.search(category.description_en), category.name
            assert CJK.search(category.description_zh), category.name

    def test_seed_names_have_chinese_and_none_are_archived(self, db_session: Session) -> None:
        for category in categories(db_session):
            assert CJK.search(category.name_zh), category.code
            assert category.archived_at is None

    def test_every_category_defaults_to_medium(self, db_session: Session) -> None:
        rules = db_session.scalars(select(PriorityRule)).all()

        assert len(rules) == len(EXPECTED_NAMES)
        assert {rule.priority for rule in rules} == {Priority.MEDIUM}
        assert all(c.priority_rule is not None for c in categories(db_session))


class TestConstraints:
    def test_one_priority_rule_per_category(self, db_session: Session) -> None:
        demo = db_session.scalars(select(Category).where(Category.code == "demo")).one()

        with pytest.raises(IntegrityError):
            db_session.add(PriorityRule(category_id=demo.id, priority=Priority.HIGH))
            db_session.flush()

    def test_priority_rejects_unknown_code(self, db_session: Session) -> None:
        demo = db_session.scalars(select(Category).where(Category.code == "demo")).one()

        with pytest.raises(IntegrityError):
            db_session.execute(
                text("UPDATE priority_rule SET priority = 'urgent' WHERE category_id = :id"),
                {"id": demo.id},
            )

    def test_category_name_and_code_are_unique(self, db_session: Session) -> None:
        with pytest.raises(IntegrityError):
            db_session.add(Category(code="demo_copy", name="Demo", sort_order=99))
            db_session.flush()
        db_session.rollback()

        with pytest.raises(IntegrityError):
            db_session.add(Category(code="demo", name="Demo copy", sort_order=99))
            db_session.flush()

    def test_unclassified_cannot_be_archived(self, db_session: Session) -> None:
        row = db_session.scalars(select(Category).where(Category.code == UNCLASSIFIED_CODE)).one()
        row.archived_at = datetime.now(UTC)
        with pytest.raises(IntegrityError), db_session.begin_nested():
            db_session.flush()

    def test_classification_references_category(self, db_session: Session) -> None:
        quote = db_session.scalars(select(Category).where(Category.code == "quote_new")).one()
        thread = Thread()
        classification = Classification(thread=thread, category=quote, confidence=0.9)
        db_session.add(classification)
        db_session.flush()
        db_session.expire(classification)

        assert classification.category is quote
        assert classification.category.name == "Quote( New)"

    def test_classification_rejects_unknown_category(self, db_session: Session) -> None:
        missing = db_session.scalar(select(func.max(Category.id))) + 1000

        with pytest.raises(IntegrityError):
            db_session.add(Classification(thread=Thread(), category_id=missing))
            db_session.flush()

    def test_category_in_use_cannot_be_deleted(self, db_session: Session) -> None:
        demo = db_session.scalars(select(Category).where(Category.code == "demo")).one()
        db_session.add(Classification(thread=Thread(), category=demo))
        db_session.flush()

        with pytest.raises(IntegrityError):
            db_session.execute(text("DELETE FROM category WHERE id = :id"), {"id": demo.id})
