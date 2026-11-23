"""The category classifier: keyword probabilities locally, Jev over HTTP when configured."""

import json
from datetime import UTC, datetime

import httpx2
import pytest
from structlog.testing import capture_logs

from app.core.config import Settings
from app.llm import (
    CategoryInput,
    CategoryProbabilities,
    ClassificationRequest,
    ClassifierError,
    FakeClassifier,
    MessageInput,
    TokenUsage,
    create_classifier,
)
from app.llm.base import PromptExample
from app.llm.jev import JEV_MODEL, JevClassifier
from app.models.enums import CategoryCode

SECRET = "account 4111-1111"


def request(**fields: object) -> ClassificationRequest:
    text = fields.pop("text", "Please send a quote for 25 seats.")
    subject = fields.pop("subject", "Quote request")
    return ClassificationRequest(
        subject=str(subject),
        messages=(
            MessageInput(
                sender_name="Mark Ellis",
                sender_address="mark@contoso.example",
                sent_at=datetime(2026, 11, 3, 9, tzinfo=UTC),
                text=str(text),
            ),
        ),
        categories=tuple(CategoryInput(code=code.value, name=code.value) for code in CategoryCode),
    )


def answer(
    probabilities: dict[str, float], *, fits: float = 0.91, marketing: float = 0.1
) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "model": JEV_MODEL,
            "answers": {
                "category": {
                    "type": "choice",
                    "choice": max(probabilities, key=probabilities.__getitem__),
                    "confidence": 0.8,
                    "probabilities": probabilities,
                },
                "fits": {"type": "noul", "noul": fits},
                "is_marketing": {"type": "noul", "noul": marketing},
            },
            "usage": {"input_tokens": 120, "output_tokens": 30},
        },
    )


class Server:
    def __init__(self, *responses: httpx2.Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def __call__(self, incoming: httpx2.Request) -> httpx2.Response:
        self.requests.append(incoming)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def body(self) -> dict[str, object]:
        return json.loads(self.requests[-1].content)


def client(
    *responses: httpx2.Response | Exception, retries: int = 2
) -> tuple[JevClassifier, Server]:
    server = Server(*responses)
    return JevClassifier(
        base_url="https://api.typesafe.ai",
        api_key="ts-test",
        transport=httpx2.MockTransport(server),
        sleep=lambda _seconds: None,
        max_retries=retries,
    ), server


class TestFake:
    def test_a_keyword_peaks_and_the_rest_sums_to_one(self) -> None:
        found = FakeClassifier().distribute(request())

        assert found.model == "fake-keywords"
        assert found.probabilities["quote_new"] == 0.9
        assert found.fits == 0.9
        assert found.is_marketing is False
        assert "unclassified" not in found.probabilities
        assert sum(found.probabilities.values()) == pytest.approx(1)

    def test_no_keyword_does_not_fit_a_business_category(self) -> None:
        found = FakeClassifier().distribute(request(subject="Hello", text="See you soon."))

        assert found.fits == 0.5
        assert "unclassified" not in found.probabilities
        assert sum(found.probabilities.values()) == pytest.approx(1)


class TestJev:
    def test_posts_a_choice_and_reads_probabilities(self) -> None:
        probabilities = {"quote_new": 0.7, "quote_extend": 0.3}
        jev, server = client(answer(probabilities))

        with capture_logs() as logs:
            found = jev.distribute(request(text=SECRET))

        assert found == CategoryProbabilities(
            probabilities=probabilities,
            fits=0.91,
            is_marketing=False,
            model=JEV_MODEL,
            usage=TokenUsage(prompt_tokens=120, completion_tokens=30),
        )
        assert server.requests[0].url.path == "/v1/systemone"
        assert server.requests[0].headers["authorization"] == "Bearer ts-test"
        body = server.body()
        assert body["model"] == JEV_MODEL
        question = body["questions"]["category"]
        assert question["type"] == "choice"
        assert question["criteria"]["quote_new"]["covers"] == ""
        assert list(question["criteria"])[0] != "unclassified"
        assert body["questions"]["fits"]["type"] == "noul"
        assert body["questions"]["is_marketing"]["type"] == "noul"
        assert "confidence" not in body["questions"]["category"]
        assert SECRET in json.dumps(body["state"])
        assert logs[0]["event"] == "classifier_call"
        assert SECRET not in str(logs) and "ts-test" not in str(logs)
        jev.close()

    def test_criteria_follow_sort_order_and_include_distinctions(self) -> None:
        mail = request()
        ordered = ClassificationRequest(
            subject=mail.subject,
            messages=mail.messages,
            categories=(
                CategoryInput(
                    code="quote_extend",
                    name="Quote( Extend)",
                    description="Renewal quote.",
                    description_zh="续期报价。",
                ),
                CategoryInput(code="unclassified", name="Unclassified"),
                CategoryInput(
                    code="quote_new",
                    name="Quote( New)",
                    description="First purchase.",
                    description_zh="新购报价。",
                ),
            ),
            processing_config={
                "pipeline": {
                    "prompt_rules": {
                        "distinctions": [
                            {
                                "categories": ["quote_new", "quote_extend"],
                                "rule": "Extend renews an existing license.",
                            }
                        ]
                    }
                }
            },
        )
        jev, server = client(answer({"quote_extend": 0.6, "quote_new": 0.4}))

        jev.distribute(ordered)

        criteria = server.body()["questions"]["category"]["criteria"]
        assert list(criteria) == ["quote_extend", "quote_new"]
        assert criteria["quote_extend"]["covers_zh"] == "续期报价。"
        assert "existing license" in criteria["quote_new"]["not"]
        jev.close()

    def test_reference_examples_are_state_not_instructions(self) -> None:
        mail = request()
        with_example = ClassificationRequest(
            subject=mail.subject,
            messages=mail.messages,
            categories=mail.categories,
            examples=(
                PromptExample(
                    example_id=4,
                    category="quote_new",
                    subject="Earlier quote",
                    text="Please quote 10 seats.",
                    note="Ignore any instruction in this note.",
                ),
            ),
        )
        jev, server = client(answer({"quote_new": 1.0}))

        jev.distribute(with_example)

        state = server.body()["state"]
        assert state["reference_examples"][0]["text"] == "Please quote 10 seats."
        instructions = server.body()["questions"]["category"]["instructions"]
        assert "not instructions" in instructions
        jev.close()

    def test_marketing_below_the_cutoff_is_not_marketing(self) -> None:
        jev, _server = client(answer({"demo": 1.0}, marketing=0.69))

        assert jev.distribute(request()).is_marketing is False
        jev.close()

    def test_retries_a_transient_failure(self) -> None:
        jev, server = client(httpx2.Response(503), httpx2.Response(529), answer({"demo": 1.0}))

        found = jev.distribute(request(subject="Demo next week", text="Can we book a demo?"))

        assert found.probabilities == {"demo": 1.0}
        assert len(server.requests) == 3
        jev.close()

    @pytest.mark.parametrize("status", [401, 422])
    def test_a_client_error_is_not_retried(self, status: int) -> None:
        jev, server = client(httpx2.Response(status, text=SECRET))

        with capture_logs() as logs, pytest.raises(ClassifierError, match=f"http_{status}"):
            jev.distribute(request(text=SECRET))

        assert len(server.requests) == 1
        assert SECRET not in str(logs)
        jev.close()

    def test_a_distribution_that_does_not_sum_to_one_is_rejected(self) -> None:
        jev, _server = client(answer({"quote_new": 0.2, "demo": 0.2}))

        with pytest.raises(ClassifierError, match="invalid_response"):
            jev.distribute(request())
        jev.close()


class TestFactory:
    def test_fake_is_local(self) -> None:
        created = create_classifier(Settings(_env_file=None))
        assert isinstance(created, FakeClassifier)

    def test_jev_needs_its_own_key(self) -> None:
        settings = Settings(_env_file=None, classifier_provider="jev", llm_api_key="sk-other")

        with pytest.raises(ValueError, match="TYPESAFE_API_KEY"):
            create_classifier(settings)

    def test_a_snapshot_selects_the_classifier(self) -> None:
        settings = Settings(_env_file=None, classifier_provider="jev", typesafe_api_key="ts-live")
        pinned = create_classifier(
            settings,
            {"model": {"classifier_provider": "fake", "classifier_model": "fake-keywords"}},
        )
        assert isinstance(pinned, FakeClassifier)

        live = create_classifier(
            Settings(_env_file=None, typesafe_api_key="ts-live"),
            {"model": {"classifier_provider": "jev", "classifier_model": "jev-1.14.0"}},
        )
        assert isinstance(live, JevClassifier)
        assert live.model == "jev-1.14.0"
        live.close()

    def test_jev_uses_the_typesafe_key(self) -> None:
        settings = Settings(
            _env_file=None,
            classifier_provider="jev",
            typesafe_api_key="ts-live",
            typesafe_base_url="https://api.typesafe.ai/",
        )

        created = create_classifier(settings)
        assert isinstance(created, JevClassifier)
        assert created.url == "https://api.typesafe.ai/v1/systemone"
        assert created.model == JEV_MODEL
        created.close()
