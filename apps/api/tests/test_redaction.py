import pytest

from app.learning.redaction import RedactionPolicy


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("Contact jane.doe+sales@example.org now", "Contact [EMAIL] now"),
        ("Call +1 (202) 555-0199", "Call [PHONE]"),
        ("13812345678 13912345678", "[PHONE]"),
        ("电话13812345678，请联系", "电话[PHONE],请联系"),
        ("账号abc123", "账号[ACCOUNT]"),
        ("账户alice", "账户[ACCOUNT]"),
        ("Account no. AB-123", "Account no. [ACCOUNT]"),
        ("Account number is 4111-1111", "Account number is [ACCOUNT]"),
        ("acct: alice", "acct: [ACCOUNT]"),
        ("订单号SO123，请核对", "订单号[ORDER],请核对"),
        ("order number: SO-123", "order number: [ORDER]"),
        ("PO #998877", "PO #[ORDER]"),
        ("ｊａｎｅ＠ｅｘａｍｐｌｅ．ｃｏｍ", "[EMAIL]"),
        ("jo\u200bn@example.com", "[EMAIL]"),
        ("order more licenses for 25 seats", "order more licenses for 25 seats"),
        ("account management on 2026-11-13", "account management on 2026-11-13"),
    ],
)
def test_redaction(source: str, expected: str) -> None:
    assert RedactionPolicy().redact(source) == expected


@pytest.mark.parametrize(
    ("flag", "source"),
    [
        ("email", "a@example.com"),
        ("phone", "+1 202 555 0199"),
        ("account", "账号abc123"),
        ("order", "订单号SO123"),
    ],
)
def test_each_mask_is_configurable(flag: str, source: str) -> None:
    assert RedactionPolicy(**{flag: False}).redact(source) == source
    assert RedactionPolicy().redact(source) != source
