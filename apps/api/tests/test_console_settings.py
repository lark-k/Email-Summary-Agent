from datetime import time
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.console_settings import (
    ConsoleSettings,
    load_company_domains,
    load_console_settings,
    load_send_time,
)
from app.models import AppSetting, Message
from app.models.enums import SenderKind
from app.pipeline.run import PipelineConfig, prepare_messages
from tests.test_threads import at, msg

SETTINGS = Settings(
    _env_file=None,
    company_domains=["example.com"],
    digest_send_time=time(8, 0),
    body_retention_days=60,
)


def save(session: Session, **values: Any) -> AppSetting:
    row = AppSetting(id=1, **values)
    session.add(row)
    session.flush()
    return row


class TestLoad:
    def test_environment_while_nothing_is_saved(self, db_session: Session) -> None:
        loaded = load_console_settings(db_session, SETTINGS)

        assert loaded == ConsoleSettings.from_settings(SETTINGS)
        assert loaded.company_domains == ("example.com",)
        assert loaded.digest_send_time == time(8, 0)
        assert (loaded.body_retention_days, loaded.audit_retention_days) == (60, 730)
        assert loaded.saved == frozenset()

    def test_saved_values_win(self, db_session: Session) -> None:
        save(
            db_session,
            company_domains=["corp.example"],
            digest_send_time=time(7, 15),
            log_retention_days=30,
        )

        loaded = load_console_settings(db_session, SETTINGS)

        assert loaded.company_domains == ("corp.example",)
        assert loaded.digest_send_time == time(7, 15)
        assert (loaded.log_retention_days, loaded.body_retention_days) == (30, 60)
        assert loaded.saved == {"company_domains", "digest_send_time", "log_retention_days"}

    def test_a_reset_value_comes_from_the_environment(self, db_session: Session) -> None:
        row = save(db_session, digest_send_time=time(7, 15))
        row.digest_send_time = None
        db_session.flush()

        loaded = load_console_settings(db_session, SETTINGS)

        assert loaded.digest_send_time == time(8, 0)
        assert loaded.saved == frozenset()

    def test_single_values(self, db_session: Session) -> None:
        assert load_company_domains(db_session, ["example.com"]) == ("example.com",)
        assert load_send_time(db_session, time(8, 0)) == time(8, 0)

        save(db_session, digest_send_time=time(9, 30))

        assert load_company_domains(db_session, ["example.com"]) == ("example.com",)
        assert load_send_time(db_session, time(8, 0)) == time(9, 30)

    def test_saved_empty_domains_mean_none(self, db_session: Session) -> None:
        save(db_session, company_domains=[])

        assert load_company_domains(db_session, ["example.com"]) == ()

    @pytest.mark.parametrize("values", [{"id": 2}, {"id": 1, "body_retention_days": 0}])
    def test_one_row_with_positive_retention(
        self, db_session: Session, values: dict[str, Any]
    ) -> None:
        db_session.add(AppSetting(**values))

        with pytest.raises(IntegrityError):
            db_session.flush()
        db_session.rollback()


def test_the_pipeline_uses_saved_company_domains(db_session: Session) -> None:
    save(db_session, company_domains=["corp.example"])
    factory = sessionmaker(bind=db_session.connection(), join_transaction_mode="create_savepoint")

    prepare_messages(
        factory,
        [
            msg("<c@x>", at(2, 9), from_address="bob@corp.example"),
            msg("<e@x>", at(2, 10), from_address="ann@example.com"),
        ],
        config=PipelineConfig.from_settings(SETTINGS),
    )

    kinds = dict(db_session.execute(select(Message.from_address, Message.sender_kind)).all())
    assert kinds == {
        "bob@corp.example": SenderKind.INTERNAL,
        "ann@example.com": SenderKind.CUSTOMER,
    }
