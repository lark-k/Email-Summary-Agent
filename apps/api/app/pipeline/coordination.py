"""Choose a business category from two decisions for the same customer messages.

Keep the platform's original reasons and probabilities for audit. Derive the
review flag separately for the category actually used in the summary and filters.
"""

import re
from typing import Any

from app.llm import ClassificationRequest
from app.models.category import UNCLASSIFIED_CODE
from app.models.enums import CategoryCode, ReviewReason
from app.pipeline.workflow_config import Platform

# Only intents with an exact counterpart in the platform catalog can set the
# displayed category. Renewal can refer to several different business requests.
LICENSE_CATEGORIES = {
    "activation": CategoryCode.TECH_SUPPORT_ACTIVATION.value,
    "reset": CategoryCode.TECH_SUPPORT_RESET.value,
    "trial": CategoryCode.FREE_TRIAL_NEW.value,
}
_PRODUCT_SUPPORT = {
    CategoryCode.TECH_SUPPORT_OTHERS_DESKTOP.value,
    CategoryCode.TECH_SUPPORT_OTHERS_ENTERPRISE.value,
    CategoryCode.TECH_SUPPORT_OTHERS_APP.value,
}

# A tentative document or demo prediction can be spurious on a License thread.
# Keep it when the customer also mentions that business request. An accepted
# document/demo category always survives, including in languages outside these cues.
_INVOICE = re.compile(r"\b(?:invoic(?:e[ds]?|ing)|billing|receipts?)\b|发票|开票|账单|收据", re.I)
_QUOTE = re.compile(
    r"\b(?:quot(?:e[ds]?|ations?|ing)|pric(?:e[sd]?|ing)|costs?|estimates?)\b|报价|询价|价格|费用",
    re.I,
)
_INDEPENDENT = {
    "invoice_new": _INVOICE,
    "invoice_extend": _INVOICE,
    "quote_new": _QUOTE,
    "quote_extend": _QUOTE,
    "demo": re.compile(r"\bdemo(?:s|nstrations?)?\b|演示", re.I),
}
_LICENSE_ACTION = re.compile(
    r"\b(?:(?:de|re)?activat\w*|reset\w*|register\w*|migrat\w*|transfer\w*|reinstall\w*|"
    r"releas\w*|trial\w*|evaluat\w*|invalid|expir\w*|locked)\b|"
    r"激活|重置|注册|迁移|转移|重装|解绑|试用|过期|失效",
    re.I,
)
_PROBLEM = re.compile(
    r"\b(?:unable|fail\w*|issues?|problems?|errors?|cannot|can['’]t|not)\b|"
    r"无法|不能|未能|失败|出错|报错|故障|问题",
    re.I,
)
_PRODUCT_ACTION = re.compile(
    r"\b(?:(?:open|download|install|print|updat|upgrad|connect|load|crash|launch|"
    r"display|access)\w*|view(?:ing|ed)?|files?)\b|"
    r"打开|下载|安装|打印|升级|连接|加载|启动|显示|访问|查看",
    re.I,
)


def _separate_request(platform: dict[str, Any], request: ClassificationRequest) -> bool:
    original = platform["code"]
    other = _INDEPENDENT.get(original)
    if other:
        return bool(
            platform["automatic"]
            or other.search(request.subject or "")
            or any(other.search(message.text) for message in request.messages)
        )
    # An older License discussion must not hide a subsequent product support request.
    if (
        original in _PRODUCT_SUPPORT
        and platform["automatic"]
        and len(request.messages) > 1
        and platform.get("first", original) != original
    ):
        latest = request.messages[-1].text
        return bool(
            _PROBLEM.search(latest)
            and _PRODUCT_ACTION.search(latest)
            and not _LICENSE_ACTION.search(latest)
        )
    return False


def coordinate(
    platform: dict[str, Any],
    license_result: dict[str, Any] | None,
    request: ClassificationRequest,
    policy: Platform,
) -> dict[str, Any]:
    """Never compare License decision values with platform probabilities or enqueue work."""
    if "coordinated_code" in platform:
        platform = dict(platform)
        del platform["coordinated_code"]
    if not license_result or license_result.get("reasons") or license_result.get("reviewed"):
        return platform
    intent = license_result["code"]
    target = LICENSE_CATEGORIES.get(intent)
    original = platform["code"]
    if (
        not target
        or target == original
        or original not in CategoryCode
        or request.incomplete_history
        or target not in {c.code for c in request.categories}
        or target in policy.review
        or platform["scores"].get(target, 0) < policy.thresholds.get(target, 0)
        or set(platform["reasons"]) - {"insufficient_evidence", "low_match_sample"}
    ):
        return platform
    # Specialist checks may support dispatch despite a stronger "unclassified"
    # score. In that case keep a competing business category. The two numbers
    # compared here come from the same License model.
    scores = license_result["scores"]
    if (
        original != UNCLASSIFIED_CODE
        and UNCLASSIFIED_CODE in scores
        and scores[intent] <= scores[UNCLASSIFIED_CODE]
    ):
        return platform
    if _separate_request(platform, request):
        return platform
    return {**platform, "coordinated_code": target}


def category_code(platform: dict[str, Any]) -> str:
    return platform.get("coordinated_code", platform["code"])


def platform_review_flags(
    platform: dict[str, Any], category: str | None, existing: list[str]
) -> list[str]:
    """Replace only the category flag, keeping the original prediction intact.

    coordinate() sets coordinated_code after checking both predictions for the
    same request. A dispatch or a matching label alone is insufficient.
    """
    reasons = platform["reasons"]
    resolved = (
        reasons == ["insufficient_evidence"]
        and category in LICENSE_CATEGORIES.values()
        and category == platform.get("coordinated_code")
        and category != platform["code"]
    )
    low = ReviewReason.LOW_CONFIDENCE.value
    if reasons and not resolved:
        return existing if low in existing else [*existing, low]
    return [reason for reason in existing if reason != low]


def category_confidence(platform: dict[str, Any]) -> float | None:
    # There is no calibrated probability for a cross-model decision.
    if "coordinated_code" in platform:
        return None
    # Preserve the platform's top score when its model abstains and supplies
    # a distribution over business categories only.
    scores = platform["scores"]
    return scores.get(platform["code"], max(scores.values()))
