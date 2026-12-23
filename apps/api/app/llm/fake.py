"""`FakeLLM`: keyword rules that give fixed answers, for local runs and tests."""

import re
from collections.abc import Sequence
from typing import Any

from app.llm.base import ClassificationRequest, LLMClient, LLMResponse, TokenUsage
from app.llm.output import TEXT_MAX_CHARS
from app.models.enums import CategoryCode, Signal


def _pattern(*alternatives: str) -> re.Pattern[str]:
    return re.compile("|".join(alternatives), re.IGNORECASE)


def _all_of(*patterns: str) -> re.Pattern[str]:
    return re.compile("".join(f"(?=.*(?:{p}))" for p in patterns), re.IGNORECASE | re.DOTALL)


_INVOICE = r"\binvoic|发票"
_RENEWAL = r"\brenew|\bextend|续费|续期|续订"

# The first rule that matches the subject wins; without a match, the first that matches the
# mail text. The order settles overlaps, e.g. "Trial license" or "Demo of the admin console".
CATEGORY_RULES: tuple[tuple[CategoryCode, re.Pattern[str]], ...] = (
    (CategoryCode.DEMO, _pattern(r"\bdemo", "演示")),
    (CategoryCode.FREE_TRIAL_NEW, _pattern(r"\btrial\b", "试用")),
    (CategoryCode.INVOICE_EXTEND, _all_of(_INVOICE, _RENEWAL)),
    (CategoryCode.INVOICE_NEW, _pattern(_INVOICE)),
    (CategoryCode.QUOTE_EXTEND, _pattern(_RENEWAL)),
    (CategoryCode.QUOTE_NEW, _pattern(r"\bquot", r"\bpric", "报价", "价格")),
    (CategoryCode.TECH_SUPPORT_ACTIVATION, _pattern(r"\bactivat", "激活")),
    (
        CategoryCode.TECH_SUPPORT_RESET,
        _pattern(r"\breset", r"\blocked\b", r"\bpassword", "重置", "密码", "解绑"),
    ),
    (CategoryCode.TECH_SUPPORT_OTHERS_DESKTOP, _pattern(r"\bdesktop", "桌面")),
    (
        CategoryCode.TECH_SUPPORT_OTHERS_APP,
        _pattern(r"\bios\b", r"\bandroid", r"\bmobile", "安卓", "手机", "移动端"),
    ),
    (
        CategoryCode.TECH_SUPPORT_OTHERS_ENTERPRISE,
        _pattern(r"\bsso\b", r"\bsaml\b", r"\benterprise", r"\bon-prem", r"\bserver\b", "企业版"),
    ),
    (
        CategoryCode.INQUIRY,
        _pattern(r"\bquestion", r"\bdoes (the|your) product", r"\bdiscount", "咨询", "优惠"),
    ),
)
SUBJECT_CONFIDENCE = 0.9
TEXT_CONFIDENCE = 0.75
UNMATCHED_CONFIDENCE = 0.5

SIGNAL_RULES: tuple[tuple[Signal, re.Pattern[str]], ...] = (
    (Signal.AWAITING_REPLY, _pattern(r"\?", "？")),
    (
        Signal.FOLLOW_UP,
        _pattern(r"\bfollow(ing)?[- ]up\b", r"\breminder\b", r"\bstill waiting", "催", "再次"),
    ),
    (
        Signal.MENTIONS_AMOUNT,
        _pattern(r"[$€£¥]\s?\d", r"\d\s?(usd|eur|gbp|cny|rmb)\b", r"\d\s?元"),
    ),
    (
        Signal.MENTIONS_DEADLINE,
        _pattern(
            r"\bdeadline\b",
            r"\bby (mon|tues|wednes|thurs|fri|satur|sun)day\b",
            "截止",
            r"\d\s?[日号]前",
        ),
    ),
)
MARKETING = _pattern(r"\bunsubscribe\b", r"\bnewsletter\b", r"\bwebinar\b", "限时特惠", "退订")
GREETING = re.compile(
    r"^(hi|hello|hey|dear|good (morning|afternoon)|您好|你好|各位)\b.{0,40}$", re.I
)


class FakeLLM(LLMClient):
    """Always answers with a valid output; same request, same answer."""

    provider = "fake"
    model = "fake-keywords"

    def classify(
        self,
        request: ClassificationRequest,
        *,
        errors: Sequence[str] = (),
        decision: str | None = None,
    ) -> LLMResponse:
        subject = request.subject or ""
        text = "\n".join(m.text for m in request.messages)
        allowed = {c.code for c in request.categories}
        category, confidence = self._category(subject, text, allowed)
        label_en = label_zh = decision or category.value
        config = request.processing_config or {}
        if decision and config.get("pipeline"):
            catalog = config["pipeline"]["categories"]
            entry = next((c for c in catalog if c["code"] == decision), {})
            label_en = entry.get("name") or decision
            label_zh = entry.get("name_zh") or label_en
        first = request.messages[0]
        content: dict[str, Any] = {
            "category": decision or category.value,
            "confidence": confidence,
            "summary_en": f"{label_en}: {subject or '(no subject)'}",
            "summary_zh": f"{label_zh}：{subject or '（无主题）'}",
            "customer": first.sender_name or first.sender_address.rpartition("@")[2],
            "ask": _ask(text),
            "signals": [s.value for s, p in SIGNAL_RULES if p.search(f"{subject}\n{text}")],
            "is_marketing": bool(MARKETING.search(f"{subject}\n{text}")),
        }
        return LLMResponse(
            content=content,
            model=self.model,
            usage=TokenUsage(prompt_tokens=_tokens(subject, text), completion_tokens=50),
        )

    @classmethod
    def distribution(
        cls, request: ClassificationRequest, labels: dict[str, str], *, license_line: bool
    ) -> dict[str, float]:
        """Score a file demo locally. Synthetic mail must never trigger a dispatch."""
        text = "\n".join(m.text for m in request.messages)
        if license_line:
            code, peak = CategoryCode.UNCLASSIFIED, 1.0
        else:
            code, peak = cls._category(request.subject or "", text, set(labels))
        if code not in labels:
            raise ValueError("offline model requires the unclassified label")
        if len(labels) == 1:
            return {code.value: 1.0}
        other = (1.0 - peak) / (len(labels) - 1)
        return {label: peak if label == code else other for label in labels}

    @staticmethod
    def _category(subject: str, text: str, allowed: set[str]) -> tuple[CategoryCode, float]:
        for source, confidence in ((subject, SUBJECT_CONFIDENCE), (text, TEXT_CONFIDENCE)):
            for code, pattern in CATEGORY_RULES:
                if code in allowed and pattern.search(source):
                    return code, confidence
        return CategoryCode.UNCLASSIFIED, UNMATCHED_CONFIDENCE


def _ask(text: str) -> str | None:
    """The first line with a question mark, else the first line after a greeting."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    questions = [line for line in lines if "?" in line or "？" in line]
    body = [line for line in lines if not GREETING.match(line)]
    line = next(iter(questions or body or lines), "")
    return line[:TEXT_MAX_CHARS] or None


def _tokens(*parts: str) -> int:
    """A rough count, about four characters per token."""
    return sum(len(part) for part in parts) // 4 + 1
