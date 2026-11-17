from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.config import Settings
from app.llm import (
    CategoryInput,
    ClassificationRequest,
    FakeLLM,
    MessageInput,
    classify,
    create_llm_client,
)
from app.llm.fake import SUBJECT_CONFIDENCE, TEXT_CONFIDENCE, UNMATCHED_CONFIDENCE
from app.models.enums import CategoryCode, Signal
from tests.llm_samples import ALL_CATEGORIES, synthetic_threads


def message(text: str, *, attachments: tuple[str, ...] = (), **fields: Any) -> MessageInput:
    return MessageInput(
        sender_address=fields.pop("sender_address", "mark@contoso.example"),
        sent_at=datetime(2026, 11, 3, 9, tzinfo=UTC),
        text=text,
        attachments=attachments,
        **fields,
    )


def request(
    subject: str | None,
    *texts: str,
    categories: tuple[CategoryInput, ...] = ALL_CATEGORIES,
    **fields: Any,
) -> ClassificationRequest:
    return ClassificationRequest(
        subject=subject,
        messages=tuple(message(t, **fields) for t in texts or ("",)),
        categories=categories,
    )


def answer(req: ClassificationRequest) -> Any:
    result = classify(FakeLLM(), req)
    assert result.attempts == 1 and result.output is not None
    return result.output


SYNTHETIC = synthetic_threads()


@pytest.mark.parametrize(("key", "expected", "req"), SYNTHETIC, ids=[t[0] for t in SYNTHETIC])
def test_synthetic_thread_categories(
    key: str, expected: CategoryCode, req: ClassificationRequest
) -> None:
        assert answer(req).category == expected


def test_every_category_is_covered() -> None:
    assert {expected for _, expected, _ in SYNTHETIC} == set(CategoryCode)


class TestCategory:
    def test_subject_wins_over_text(self) -> None:
        output = answer(request("Quote for 25 seats", "Our desktop app crashed earlier."))
        assert (output.category, output.confidence) == (CategoryCode.QUOTE_NEW, SUBJECT_CONFIDENCE)

    def test_text_is_used_when_the_subject_has_no_match(self) -> None:
        output = answer(request("Hello", "我们想申请试用。"))
        assert (output.category, output.confidence) == (
            CategoryCode.FREE_TRIAL_NEW,
            TEXT_CONFIDENCE,
        )

    def test_no_match_is_unclassified(self) -> None:
        output = answer(request(None, "See you at the conference."))
        assert (output.category, output.confidence) == (
            CategoryCode.UNCLASSIFIED,
            UNMATCHED_CONFIDENCE,
        )

    @pytest.mark.parametrize(
        ("subject", "expected"),
        [
            ("Demo of the admin console", CategoryCode.DEMO),
            ("Trial license for QA", CategoryCode.FREE_TRIAL_NEW),
            ("Renewal invoice please", CategoryCode.INVOICE_EXTEND),
            ("续费发票", CategoryCode.INVOICE_EXTEND),
            ("Invoice for 10 licenses", CategoryCode.INVOICE_NEW),
            ("Renewal - 100 seats", CategoryCode.QUOTE_EXTEND),
            ("Desktop app crashes", CategoryCode.TECH_SUPPORT_OTHERS_DESKTOP),
            ("Runs on Apple Silicon? A question", CategoryCode.INQUIRY),
            ("新购报价咨询", CategoryCode.QUOTE_NEW),
            ("Invalid key", CategoryCode.UNCLASSIFIED),
        ],
    )
    def test_rule_order(self, subject: str, expected: CategoryCode) -> None:
        assert answer(request(subject)).category == expected

    def test_only_offered_categories(self) -> None:
        offered = (CategoryInput(code=CategoryCode.INQUIRY, name="Inquiry"),)
        req = request("Quote request, a question", categories=offered)
        assert answer(req).category == CategoryCode.INQUIRY
        assert answer(request("Quote", categories=offered)).category == CategoryCode.UNCLASSIFIED


class TestOtherFields:
    def test_summary_customer_and_ask(self) -> None:
        output = answer(
            request(
                "Quote request",
                "Hi team,\nWe need 25 seats.\nCan you send a quote?",
                sender_name="Mark Ellis",
            )
        )
        assert output.summary_en == "quote_new: Quote request"
        assert output.summary_zh == "quote_new：Quote request"
        assert output.customer == "Mark Ellis"
        assert output.ask == "Can you send a quote?"

    def test_fallbacks(self) -> None:
        output = answer(request(None, "Hello Emma,\nWe need 25 seats."))
        assert output.customer == "contoso.example"
        assert output.ask == "We need 25 seats."
        assert output.summary_zh == "unclassified：（无主题）"
        assert answer(request("x", "")).ask is None

    @pytest.mark.parametrize(
        ("text", "signals"),
        [
            ("Can you help?", [Signal.AWAITING_REPLY]),
            ("Following up on my last mail.", [Signal.FOLLOW_UP]),
            ("请尽快处理，再次催一下。", [Signal.FOLLOW_UP]),
            ("The total is $1,200.", [Signal.MENTIONS_AMOUNT]),
            ("预算 5000 元", [Signal.MENTIONS_AMOUNT]),
            ("We need it by Friday.", [Signal.MENTIONS_DEADLINE]),
            ("请在 15 日前回复", [Signal.MENTIONS_DEADLINE]),
            ("Thanks.", []),
        ],
    )
    def test_signals(self, text: str, signals: list[Signal]) -> None:
        assert list(answer(request("x", text)).signals) == signals

    def test_attachment_signal(self) -> None:
        output = answer(request("x", "See attached.", attachments=("po.pdf",)))
        assert output.signals == (Signal.HAS_ATTACHMENT,)

    def test_marketing(self) -> None:
        assert answer(request("Our newsletter", "Click to unsubscribe")).is_marketing
        assert not answer(request("Quote", "We need 25 seats.")).is_marketing

    def test_same_request_same_answer(self) -> None:
        req = request("Quote", "We need 25 seats by Friday?")
        first, second = FakeLLM().classify(req), FakeLLM().classify(req, errors=("x",))
        assert first == second
        assert first.model == "fake-keywords"
        assert first.usage.prompt_tokens > 0


class TestFactory:
    def test_fake(self) -> None:
        assert isinstance(create_llm_client(Settings(_env_file=None, llm_provider="fake")), FakeLLM)
