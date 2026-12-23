import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import Category, Classification, PriorityRule
from app.models.enums import Priority, Signal
from app.pipeline.priority import (
    BoostRules,
    effective_priority,
    prioritize_threads,
    raise_one,
)
from tests.test_classify import (
    VALID,
    Recorder,
    all_threads,
    classification,
    prepare,
    quote,
    set_platform,
)
from tests.test_classify import run as classify
from tests.test_threads import at, msg

OFF = BoostRules()
VIP = BoostRules(enabled=True, domains=frozenset({"vip.example"}))


def set_default(session: Session, code: str, priority: Priority) -> None:
    rule = session.scalar(select(PriorityRule).join(Category).where(Category.code == code))
    assert rule is not None
    rule.priority = priority
    session.flush()


def prioritize(session: Session, rules: BoostRules = OFF):
    return prioritize_threads(session, all_threads(session), rules=rules)


class TestEffectivePriority:
    @pytest.mark.parametrize(
        ("level", "raised"),
        [
            (Priority.LOW, Priority.MEDIUM),
            (Priority.MEDIUM, Priority.HIGH),
            (Priority.HIGH, Priority.HIGH),
        ],
    )
    def test_raise_one(self, level: Priority, raised: Priority) -> None:
        assert raise_one(level) is raised

    def test_category_default(self) -> None:
        assert effective_priority(Priority.LOW, rules=OFF) is Priority.LOW
        assert effective_priority(None, rules=OFF) is Priority.MEDIUM

    def test_boost_rules_are_ignored_when_off(self) -> None:
        rules = BoostRules(
            enabled=False, domains=frozenset({"vip.example"}), signals=frozenset(Signal)
        )
        priority = effective_priority(
            Priority.LOW, rules=rules, signals=["follow_up"], sender_domains=["vip.example"]
        )
        assert priority is Priority.LOW

    @pytest.mark.parametrize("domain", ["vip.example", "eu.vip.example"])
    def test_customer_domain_boost(self, domain: str) -> None:
        assert effective_priority(Priority.LOW, rules=VIP, sender_domains=[domain]) is (
            Priority.MEDIUM
        )

    def test_other_domains_are_not_boosted(self) -> None:
        domains = ["notvip.example", None]
        assert effective_priority(Priority.LOW, rules=VIP, sender_domains=domains) is Priority.LOW

    def test_signal_boost(self) -> None:
        rules = BoostRules(enabled=True, signals=frozenset({Signal.FOLLOW_UP}))
        assert effective_priority(Priority.MEDIUM, rules=rules, signals=["follow_up"]) is (
            Priority.HIGH
        )
        assert effective_priority(Priority.MEDIUM, rules=rules, signals=["awaiting_reply"]) is (
            Priority.MEDIUM
        )

    def test_several_matches_raise_only_one_level(self) -> None:
        rules = BoostRules(
            enabled=True, domains=frozenset({"vip.example"}), signals=frozenset({Signal.FOLLOW_UP})
        )
        priority = effective_priority(
            Priority.LOW, rules=rules, signals=["follow_up"], sender_domains=["vip.example"]
        )
        assert priority is Priority.MEDIUM


class TestBoostRulesFromSettings:
    def test_off_by_default(self) -> None:
        assert BoostRules.from_settings(Settings(_env_file=None)) == OFF

    def test_values(self) -> None:
        settings = Settings(
            _env_file=None,
            priority_boost_enabled=True,
            priority_boost_domains="@VIP.example, vip.example",
            priority_boost_signals="Follow_Up,mentions_deadline",
        )
        assert BoostRules.from_settings(settings) == BoostRules(
            enabled=True,
            domains=frozenset({"vip.example"}),
            signals=frozenset({Signal.FOLLOW_UP, Signal.MENTIONS_DEADLINE}),
        )


class TestPrioritizeThreads:
    def test_every_category_starts_at_medium(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote())
        classify(db_session, Recorder())

        report = prioritize(db_session)

        assert (report.checked, report.changed, report.overridden) == (1, 1, 0)
        assert report.by_priority == {"medium": 1}
        assert classification(db_session, thread_id).priority is Priority.MEDIUM
        assert prioritize(db_session).changed == 0

    def test_category_default(self, db_session: Session) -> None:
        quote_id, demo_id = prepare(
            db_session, quote(), msg("<d@x>", at(2, 11), subject="Demo please", body_text="Hi")
        )
        classify(db_session, Recorder())
        set_default(db_session, "quote_new", Priority.HIGH)
        set_default(db_session, "demo", Priority.LOW)

        report = prioritize(db_session)

        assert report.by_priority == {"high": 1, "low": 1}
        assert classification(db_session, quote_id).priority is Priority.HIGH
        assert classification(db_session, demo_id).priority is Priority.LOW

    def test_a_new_default_applies_on_the_next_run(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote())
        classify(db_session, Recorder())
        prioritize(db_session)
        set_default(db_session, "quote_new", Priority.LOW)

        assert prioritize(db_session).changed == 1
        assert classification(db_session, thread_id).priority is Priority.LOW

    def test_reclassification_moves_to_the_new_category_default(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (thread_id,) = prepare(db_session, quote())
        set_default(db_session, "demo", Priority.HIGH)
        classify(db_session, Recorder(VALID))
        prioritize(db_session)
        prepare(db_session, msg("<f@x>", at(2, 12), in_reply_to="<q@x>", body_text="Demo?"))

        set_platform(monkeypatch, {"demo": 0.9, "quote_new": 0.1})
        classify(db_session, Recorder(VALID))
        prioritize(db_session)

        assert classification(db_session, thread_id).priority is Priority.HIGH

    def test_manual_override_wins_until_unlocked(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote())
        classify(db_session, Recorder())
        row = classification(db_session, thread_id)
        row.priority = Priority.HIGH
        row.locked_fields = ["priority"]
        set_default(db_session, "quote_new", Priority.LOW)

        report = prioritize(db_session, VIP)

        assert (report.overridden, report.changed) == (1, 0)
        assert report.by_priority == {"high": 1}
        assert classification(db_session, thread_id).priority is Priority.HIGH

        row.locked_fields = []
        prioritize(db_session)
        assert classification(db_session, thread_id).priority is Priority.LOW

    def test_boost_by_customer_domain(self, db_session: Session) -> None:
        vip_id, other_id = prepare(
            db_session,
            quote(from_address="buyer@vip.example"),
            msg("<o@x>", at(2, 11), body_text="Please quote 5 seats."),
        )
        classify(db_session, Recorder())

        report = prioritize(db_session, VIP)

        assert report.boosted == 1
        assert classification(db_session, vip_id).priority is Priority.HIGH
        assert classification(db_session, other_id).priority is Priority.MEDIUM

    def test_boost_by_signal(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote())
        classify(db_session, Recorder(VALID | {"signals": ["follow_up"]}))
        rules = BoostRules(enabled=True, signals=frozenset({Signal.FOLLOW_UP}))

        prioritize(db_session, rules)

        assert classification(db_session, thread_id).priority is Priority.HIGH

    def test_threads_without_classification_are_skipped(self, db_session: Session) -> None:
        prepare(db_session, msg("<n@example.com>", at(2, 9), from_address="alice@example.com"))
        assert prioritize(db_session).checked == 0
        assert prioritize_threads(db_session, [], rules=OFF).checked == 0

    def test_only_known_levels_can_be_stored(self, db_session: Session) -> None:
        prepare(db_session, quote())
        classify(db_session, Recorder())
        db_session.flush()

        with pytest.raises(IntegrityError), db_session.begin_nested():
            db_session.execute(text("UPDATE classification SET priority = 'urgent'"))
        assert db_session.scalar(select(Classification.priority)) is None
