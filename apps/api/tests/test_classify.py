from collections.abc import Callable, Sequence
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from structlog.testing import capture_logs

from app.core.config import Settings
from app.learning.configs import active_config, ensure_active, save_snapshot, working_snapshot
from app.llm import (
    ClassificationRequest,
    ClassifierError,
    FakeLLM,
    LLMClient,
    LLMError,
    LLMResponse,
    TokenLimitExceeded,
    TokenUsage,
)
from app.models import Category, Classification, Exclusion, Message, Thread
from app.models.enums import CategoryCode, ExclusionKind, ResultSource, ThreadStatus
from app.pipeline.classify import ClassificationPolicy, classify_threads, threads_to_classify
from app.pipeline.cleaning import clean_messages, load_cleaning_rules
from app.pipeline.filters import FilterRules, apply_filters
from tests.test_threads import COMPANY_DOMAINS, at, internal, msg, reply
from tests.test_threads import run as thread

POLICY = ClassificationPolicy()
SECRET = "Our account number is 4111-1111"
VALID: dict[str, Any] = {
    "category": "quote_new",
    "confidence": 0.9,
    "summary_en": "Wants a quote.",
    "summary_zh": "询价。",
    "customer": "Contoso",
    "ask": "A quote",
    "signals": [],
    "is_marketing": False,
}

Answer = Callable[[ClassificationRequest], dict[str, Any]] | dict[str, Any] | Exception


class Recorder(LLMClient):
    """Answers with FakeLLM unless told otherwise and keeps every request."""

    provider = "fake"

    def __init__(self, *answers: Answer) -> None:
        self.answers = list(answers)
        self.requests: list[ClassificationRequest] = []
        self.decisions: list[str] = []

    def classify(
        self,
        request: ClassificationRequest,
        *,
        errors: Sequence[str] = (),
        decision: str | None = None,
    ) -> LLMResponse:
        self.requests.append(request)
        if decision is not None:
            self.decisions.append(decision)
        if not self.answers:
            return FakeLLM().classify(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        content = answer(request) if callable(answer) else answer
        return LLMResponse(content=content, model="recorder-1", usage=TokenUsage(prompt_tokens=10))


def prepare(session: Session, *items: Any) -> list[int]:
    """Store, thread, filter and clean mail as the pipeline does; returns the thread ids."""
    report = thread(session, *items)
    ids = session.scalars(select(Message.id).where(Message.thread_id.in_(report.thread_ids)))
    ids = list(ids)
    apply_filters(session, ids, rules=FilterRules(), company_domains=COMPANY_DOMAINS)
    clean_messages(session, ids, rules=load_cleaning_rules())
    return report.thread_ids


def all_threads(session: Session) -> list[int]:
    return list(session.scalars(select(Thread.id).order_by(Thread.id)))


def classification(session: Session, thread_id: int) -> Classification:
    row = session.scalar(select(Classification).where(Classification.thread_id == thread_id))
    assert row is not None
    return row


def category_code(session: Session, row: Classification) -> str:
    return session.get_one(Category, row.category_id).code


def classify_local(
    session: Session, ids: list[int], *, client: LLMClient, policy: ClassificationPolicy = POLICY
) -> Any:
    # A stand-alone classification should not activate other working-copy settings.
    effective = active_config(session) or save_snapshot(
        session, working_snapshot(session, Settings(_env_file=None))
    )
    return classify_threads(session, ids, client=client, policy=policy, effective=effective)


def run(session: Session, client: LLMClient, policy: ClassificationPolicy = POLICY) -> Any:
    return classify_local(session, all_threads(session), client=client, policy=policy)


def quote(**overrides: Any) -> Any:
    return msg(
        "<q@x>", at(2, 10), **({"body_text": "Please send a quote for 25 seats."} | overrides)
    )


def set_platform(
    monkeypatch: pytest.MonkeyPatch,
    scores: dict[str, float] | None,
    fit: float = 1.0,
    *,
    marketing: bool = False,
) -> None:
    """Stub only the platform adapter. Keep the actual workflow, policy and summary."""
    from app.pipeline import workflows

    infer = workflows.infer

    def predict(task, model, client, request, shortlist):
        if task != "platform":
            return infer(task, model, client, request, shortlist)
        if scores is None:
            raise ClassifierError("unavailable")
        return {
            "provider": "llm",
            "model": "fixture",
            "code": max(scores, key=scores.get),
            "fit": fit,
            "scores": scores,
            "is_marketing": marketing,
        }, TokenUsage()

    monkeypatch.setattr(workflows, "infer", predict)


class TestClassifierDecision:
    def test_close_categories_keep_the_leader_and_need_review(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (thread_id,) = prepare(db_session, quote())
        client = Recorder(VALID)

        set_platform(monkeypatch, {"quote_new": 0.46, "quote_extend": 0.41, "demo": 0.13}, 0.9)
        report = classify_local(
            db_session,
            [thread_id],
            client=client,
            policy=POLICY,
        )

        row = classification(db_session, thread_id)
        assert category_code(db_session, row) == "quote_new"
        assert row.confidence == 0.46
        assert row.category_scores[0] == {"code": "quote_new", "probability": 0.46}
        assert row.category_scores[1]["code"] == "quote_extend"
        assert (row.needs_review, row.review_reasons) == (True, ["low_confidence"])
        assert report.needs_review == 1
        assert client.decisions == ["quote_new"]
        assert row.summary_en == "Wants a quote."

    def test_a_poor_fit_is_unclassified(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        set_platform(monkeypatch, {"quote_new": 0.8, "demo": 0.2}, 0.4)
        (thread_id,) = prepare(db_session, quote())

        classify_local(
            db_session,
            [thread_id],
            client=Recorder(VALID),
            policy=POLICY,
        )

        row = classification(db_session, thread_id)
        assert category_code(db_session, row) == "unclassified"
        assert row.confidence == 0.8
        assert row.review_reasons == ["low_confidence"]

    def test_a_clear_winner_is_accepted(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        set_platform(monkeypatch, {"demo": 0.08, "quote_new": 0.92}, 0.95)
        (thread_id,) = prepare(db_session, quote())

        classify_local(
            db_session,
            [thread_id],
            client=Recorder(VALID),
            policy=POLICY,
        )

        row = classification(db_session, thread_id)
        assert category_code(db_session, row) == "quote_new"
        assert row.confidence == 0.92
        assert row.needs_review is False
        assert [item["code"] for item in row.category_scores] == ["quote_new", "demo"]

    def test_a_locked_category_keeps_its_scores(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        set_platform(monkeypatch, {"quote_new": 0.9, "demo": 0.1}, 0.9)
        (thread_id,) = prepare(db_session, quote())
        classify_local(
            db_session,
            [thread_id],
            client=Recorder(VALID),
            policy=POLICY,
        )
        row = classification(db_session, thread_id)
        kept = list(row.category_scores)
        demo_id = db_session.scalar(select(Category.id).where(Category.code == "demo"))
        row.category_id, row.confidence = demo_id, None
        row.locked_fields = ["category"]
        db_session.flush()
        prepare(db_session, reply("<f@x>", at(2, 11), "<q@x>", body_text="Any update?"))

        classify_local(
            db_session,
            [thread_id],
            client=Recorder(VALID | {"summary_zh": "新的摘要。"}),
            policy=POLICY,
        )

        row = classification(db_session, thread_id)
        assert row.category_id == demo_id
        assert row.confidence is None
        assert row.category_scores == kept
        assert row.summary_zh == "新的摘要。"


class TestClassifierFailure:
    def test_a_failed_classifier_does_not_ask_the_language_model(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        set_platform(monkeypatch, None)
        (thread_id,) = prepare(db_session, quote())
        client = Recorder()

        report = classify_local(
            db_session,
            [thread_id],
            client=client,
            policy=POLICY,
        )

        assert report.failed == 1
        assert report.classified == 0
        assert client.requests == []
        assert db_session.scalar(select(Classification.id)) is None
        assert threads_to_classify(db_session) == [thread_id]


class TestFirstClassification:
    def test_stores_the_result(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote())
        client = Recorder()

        report = run(db_session, client)

        assert (report.checked, report.classified, report.needs_review) == (1, 1, 0)
        assert report.thread_ids == [thread_id]
        assert report.usage.total_tokens > 0
        row = classification(db_session, thread_id)
        assert category_code(db_session, row) == "quote_new"
        assert row.confidence == 0.9
        assert row.summary_en == "quote_new: Quote request"
        assert row.summary_zh == "quote_new：Quote request"
        assert row.customer == "customer.example"
        assert row.is_marketing is False
        assert (row.needs_review, row.review_reasons, row.source) == (
            False,
            [],
            ResultSource.LIVE,
        )
        latest = db_session.scalar(select(Message.id).where(Message.rfc_message_id == "<q@x>"))
        assert row.classified_message_id == latest

    def test_request_has_cleaned_customer_mail_and_seeded_categories(
        self, db_session: Session
    ) -> None:
        body = "Please quote 25 seats.\n\nBest regards,\nMark Ellis\n\nOn Mon Alice wrote:\n> old"
        prepare(db_session, quote(body_text=body, attachment_names=["po.pdf"], from_name="Mark"))
        client = Recorder()

        run(db_session, client)

        (req,) = client.requests
        assert req.subject == "Quote request"
        (message,) = req.messages
        assert message.text == "Please quote 25 seats."
        assert message.signature == "Mark Ellis"
        assert (message.sender_name, message.sender_address) == ("Mark", "buyer@customer.example")
        assert message.attachments == ("po.pdf",)
        assert message.sent_at == at(2, 10)
        assert len(req.categories) == len(CategoryCode)
        quote_new = next(c for c in req.categories if c.code == "quote_new")
        assert quote_new.name == "Quote( New)"
        assert quote_new.description == "Quote requests for a new purchase."

    def test_log_has_no_mail_content(self, db_session: Session) -> None:
        prepare(db_session, quote(subject=SECRET, body_text=SECRET))
        with capture_logs() as logs:
            run(db_session, Recorder())
        assert [log["event"] for log in logs] == ["thread_classified"]
        assert SECRET not in str(logs)


class TestCache:
    def test_no_call_without_new_customer_mail(self, db_session: Session) -> None:
        prepare(db_session, quote())
        run(db_session, Recorder())
        client = Recorder()

        report = run(db_session, client)

        assert (report.cached, report.classified) == (1, 0)
        assert client.requests == []

    def test_internal_reply_only_updates_the_status(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote())
        run(db_session, Recorder())
        prepare(db_session, internal("<r@example.com>", at(2, 11), "<q@x>"))
        client = Recorder()

        report = run(db_session, client)

        assert report.cached == 1 and client.requests == []
        assert db_session.get_one(Thread, thread_id).status == ThreadStatus.REPLIED

    def test_new_customer_mail_reclassifies_the_whole_thread(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote())
        run(db_session, Recorder())
        prepare(
            db_session,
            internal("<r@example.com>", at(2, 11), "<q@x>", body_text="Here is the quote."),
            reply("<f@x>", at(2, 12), "<q@x>", "<r@example.com>", body_text="Any update?"),
        )
        client = Recorder()

        report = run(db_session, client)

        assert report.classified == 1
        (req,) = client.requests
        assert [m.text for m in req.messages] == [
            "Please send a quote for 25 seats.",
            "Any update?",
        ]
        latest = db_session.scalar(select(Message.id).where(Message.rfc_message_id == "<f@x>"))
        assert classification(db_session, thread_id).classified_message_id == latest

    def test_only_the_most_recent_messages_are_sent(self, db_session: Session) -> None:
        items = [quote()]
        parents = ["<q@x>"]
        for i in range(1, 4):
            items.append(reply(f"<f{i}@x>", at(2, 10 + i), *parents, body_text=f"Update {i}?"))
            parents.append(f"<f{i}@x>")
        prepare(db_session, *items)
        client = Recorder()

        run(db_session, client, ClassificationPolicy(max_messages=2))

        assert [m.text for m in client.requests[0].messages] == ["Update 2?", "Update 3?"]

    def test_excluded_mail_never_triggers_a_call(self, db_session: Session) -> None:
        prepare(db_session, quote())
        run(db_session, Recorder())
        prepare(db_session, reply("<ooo@x>", at(2, 11), "<q@x>", subject="Out of Office: Quote"))
        client = Recorder()

        assert run(db_session, client).cached == 1
        assert client.requests == []

    def test_excluding_a_covered_message_later_triggers_no_call(self, db_session: Session) -> None:
        prepare(db_session, quote(), reply("<f@x>", at(2, 11), "<q@x>", body_text="Hello?"))
        run(db_session, Recorder())
        latest = db_session.scalar(select(Message.id).where(Message.rfc_message_id == "<f@x>"))
        assert latest is not None
        db_session.add(Exclusion(message_id=latest, kind=ExclusionKind.MARKETING, rule="manual"))
        db_session.flush()
        client = Recorder()

        assert run(db_session, client).cached == 1
        assert client.requests == []

    def test_threads_without_kept_customer_mail_are_skipped(self, db_session: Session) -> None:
        prepare(
            db_session,
            msg("<n@example.com>", at(2, 9), from_address="alice@example.com"),
            msg("<ooo@x>", at(2, 10), subject="Automatic reply: hello"),
        )
        client = Recorder()

        report = run(db_session, client)

        assert (report.checked, report.no_customer_mail) == (2, 2)
        assert client.requests == []
        assert db_session.scalar(select(func.count()).select_from(Classification)) == 0

    def test_uncleaned_mail_waits(self, db_session: Session) -> None:
        thread(db_session, quote())
        client = Recorder()

        report = run(db_session, client)

        assert report.uncleaned == 1 and client.requests == []


class TestThreadsToClassify:
    def test_new_customer_mail(self, db_session: Session) -> None:
        prepare(db_session, quote(), msg("<d@x>", at(2, 9), subject="Demo please", body_text="Hi"))
        subjects = [
            db_session.get_one(Thread, thread_id).subject
            for thread_id in threads_to_classify(db_session)
        ]
        assert subjects == ["Demo please", "Quote request"]

    def test_classified_threads_wait_for_newer_customer_mail(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote())
        run(db_session, Recorder())
        prepare(db_session, internal("<r@example.com>", at(2, 11), "<q@x>"))
        assert threads_to_classify(db_session) == []

        prepare(db_session, reply("<f@x>", at(2, 12), "<q@x>", body_text="Any news?"))
        assert threads_to_classify(db_session) == [thread_id]

    def test_threads_without_kept_customer_mail(self, db_session: Session) -> None:
        prepare(
            db_session,
            msg("<n@example.com>", at(2, 9), from_address="alice@example.com"),
            msg("<a@x>", at(2, 10), subject="Automatic reply: away"),
        )
        assert threads_to_classify(db_session) == []

    def test_failed_threads_are_tried_again(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote())
        run(db_session, Recorder(LLMError("timeout")))
        assert threads_to_classify(db_session) == [thread_id]


class TestReview:
    def test_low_confidence(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote(subject="Hello", body_text="See you soon."))

        report = run(db_session, Recorder())

        row = classification(db_session, thread_id)
        assert category_code(db_session, row) == "unclassified"
        assert (row.needs_review, row.review_reasons) == (True, ["low_confidence"])
        assert report.needs_review == 1
        assert report.by_review_reason == {"low_confidence": 1}

    @pytest.mark.parametrize(("threshold", "review"), [(0.95, True), (0.9, False)])
    def test_threshold_per_category(
        self, db_session: Session, threshold: float, review: bool
    ) -> None:
        (thread_id,) = prepare(db_session, quote())
        ensure_active(
            db_session, Settings(_env_file=None, low_confidence_overrides={"quote_new": threshold})
        )

        run(db_session, Recorder(VALID))

        assert classification(db_session, thread_id).needs_review is review

    def test_model_marketing_is_reviewed_not_excluded(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote(body_text="Join our webinar about prices."))
        run(db_session, Recorder(VALID))

        row = classification(db_session, thread_id)
        assert row.is_marketing is True
        assert category_code(db_session, row) == "quote_new"
        assert (row.needs_review, row.review_reasons) == (True, ["possible_marketing"])
        assert db_session.scalar(select(func.count()).select_from(Exclusion)) == 0

    def test_reasons_add_up(self, db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
        (thread_id,) = prepare(db_session, quote())
        set_platform(monkeypatch, {"quote_new": 0.3}, marketing=True)
        run(db_session, Recorder(VALID))
        assert classification(db_session, thread_id).review_reasons == [
            "low_confidence",
            "possible_marketing",
        ]

    def test_invalid_summary_keeps_platform_result_and_is_not_retried_later(
        self, db_session: Session
    ) -> None:
        (thread_id,) = prepare(db_session, quote())
        bad = VALID | {"summary_en": None}

        report = run(db_session, Recorder(bad, bad))

        row = classification(db_session, thread_id)
        assert category_code(db_session, row) == "quote_new"
        assert (row.confidence, row.summary_en, row.signals) == (0.9, None, [])
        assert (row.needs_review, row.review_reasons) == (True, ["invalid_output"])
        assert report.by_review_reason == {"invalid_output": 1}
        client = Recorder()
        assert run(db_session, client).cached == 1 and client.requests == []

    def test_review_is_cleared_by_a_good_reclassification(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (thread_id,) = prepare(db_session, quote())
        set_platform(monkeypatch, {"quote_new": 0.3})
        run(db_session, Recorder(VALID))
        assert classification(db_session, thread_id).needs_review
        set_platform(monkeypatch, {"quote_new": 0.9})
        prepare(db_session, reply("<f@x>", at(2, 11), "<q@x>", body_text="Any update?"))

        run(db_session, Recorder(VALID))

        row = classification(db_session, thread_id)
        assert (row.needs_review, row.review_reasons) == (False, [])


class TestLockedFields:
    def test_annotated_fields_are_kept(self, db_session: Session) -> None:
        (thread_id,) = prepare(db_session, quote())
        run(db_session, Recorder(VALID))
        row = classification(db_session, thread_id)
        demo_id = db_session.scalar(select(Category.id).where(Category.code == "demo"))
        row.category_id, row.confidence, row.summary_en = demo_id, 1.0, "Edited by an admin."
        row.locked_fields = ["category", "summary_en"]
        row.source = ResultSource.ANNOTATION_OVERRIDE
        db_session.flush()
        prepare(db_session, reply("<f@x>", at(2, 11), "<q@x>", body_text="Any update?"))

        run(db_session, Recorder(VALID | {"confidence": 0.2, "summary_zh": "新的摘要。"}))

        row = classification(db_session, thread_id)
        assert (row.category_id, row.confidence, row.summary_en) == (
            demo_id,
            1.0,
            "Edited by an admin.",
        )
        assert row.summary_zh == "新的摘要。"
        assert row.review_reasons == []
        assert row.source == ResultSource.ANNOTATION_OVERRIDE


class TestServiceErrors:
    def test_a_failed_thread_does_not_stop_the_others(self, db_session: Session) -> None:
        first, second = prepare(
            db_session, quote(), msg("<d@x>", at(2, 11), subject="Demo please", body_text="Hi")
        )

        with capture_logs() as logs:
            report = run(db_session, Recorder(LLMError("timeout")))

        assert (report.failed, report.classified) == (1, 1)
        assert report.thread_ids == [second]
        assert any(log["event"] == "platform_failed" and log["thread_id"] == first for log in logs)
        client = Recorder()
        assert run(db_session, client).classified == 1
        assert len(client.requests) == 1

    def test_token_limit_does_not_block_independent_predictions(self, db_session: Session) -> None:
        prepare(db_session, quote(), msg("<d@x>", at(2, 11), subject="Demo please", body_text="Hi"))
        client = Recorder(TokenLimitExceeded("limit"))

        report = run(db_session, client)

        assert report.budget_exhausted
        assert (report.classified, report.failed, len(client.requests)) == (1, 1, 2)
        assert report.license_classified == 2
        assert len(threads_to_classify(db_session)) == 1


class TestPolicy:
    def test_from_settings(self) -> None:
        settings = Settings(
            _env_file=None,
            low_confidence_threshold=0.6,
            low_confidence_overrides="quote_new:0.8",
            classification_max_messages=4,
        )
        policy = ClassificationPolicy.from_settings(settings)
        assert policy.threshold(CategoryCode.QUOTE_NEW) == 0.8
        assert policy.threshold(CategoryCode.DEMO) == 0.6
        assert policy.max_messages == 4

    def test_no_threads(self, db_session: Session) -> None:
        assert classify_local(db_session, [], client=Recorder(), policy=POLICY).checked == 0
