"""Redact identifiers before turning corrections into reusable rules."""

import re
import unicodedata

from pydantic import BaseModel, ConfigDict

EMAIL = re.compile(r"(?<![\w.+-])[\w.!#$%&'*+/=?^`{|}~-]+@[\w.-]+\.[\w-]+", re.UNICODE)
# Labelled identifiers can be alphabetic after an explicit delimiter. Without one,
# require a digit so ordinary phrases such as 'order more licenses' remain intact.
ACCOUNT = re.compile(
    r"(?P<label>\b(?:account|acct)\b(?:[ _-]*(?:id|number|no)\b\.?)?|账号|帐号|账户|卡号)"
    r"(?P<gap>[ \t]*(?:(?:[:：=#]|\bis\b)[ \t]*)?)"
    r"(?P<value>[A-Za-z0-9_@.+-]{3,})",
    re.IGNORECASE,
)
ORDER = re.compile(
    r"(?P<label>\b(?:order|po)\b(?:[ _-]*(?:id|number|no)\b\.?)?"
    r"|订单(?:编号|号)?|采购单号)"
    r"(?P<gap>[ \t]*(?:(?:[:：=#]|\bis\b)[ \t]*)?)"
    r"(?P<value>[A-Za-z0-9_.-]{3,})",
    re.IGNORECASE,
)
PHONE = re.compile(r"(?<![A-Za-z0-9_])\+?\d(?:[\d ()-]*\d)?(?![A-Za-z0-9_])")


def readable(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    return "".join(c for c in value if c in "\n\t" or not unicodedata.category(c).startswith("C"))


class RedactionPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    email: bool = True
    phone: bool = True
    account: bool = True
    order: bool = True
    version: str = "redaction-v1"

    def redact(self, value: str) -> str:
        text = readable(value)
        if self.email:
            text = EMAIL.sub("[EMAIL]", text)
        for enabled, pattern, token in (
            (self.account, ACCOUNT, "[ACCOUNT]"),
            (self.order, ORDER, "[ORDER]"),
        ):
            if enabled:

                def replace(match: re.Match[str], mask: str = token) -> str:
                    value = match["value"]
                    if (
                        not any(c.isdigit() for c in value)
                        and not any(c in match["gap"] for c in ":：=#")
                        and match["label"].isascii()
                    ):
                        return match[0]
                    return match["label"] + match["gap"] + mask

                text = pattern.sub(replace, text)
        if self.phone:
            text = PHONE.sub(
                lambda m: (
                    "[PHONE]"
                    if sum(c.isdigit() for c in m[0]) >= 7
                    and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", m[0])
                    else m[0]
                ),
                text,
            )
        return text.strip()
