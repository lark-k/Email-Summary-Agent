"""Which domains and mailboxes are allowed to identify a customer.

Gmail, Outlook and QQ addresses are shared by unrelated people, so those domains are
never a customer rule. A sender there is recorded as a special email instead. A company
domain is internal mail and cannot be a customer either. Nothing here assigns a thread.
"""

from collections.abc import Collection

from app.pipeline.filters import matching_domain

# Consumer domains of the providers named for this rule. A subdomain matches too.
FREE_MAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "msn.com",
        "qq.com",
        "foxmail.com",
    }
)


def _lower(domains: Collection[str]) -> list[str]:
    return [domain.lower() for domain in domains]


def domain_problem(domain: str, company_domains: Collection[str]) -> str | None:
    """`free_mail_domain` or `company_domain` when `domain` must not be stored."""
    if matching_domain(domain, FREE_MAIL_DOMAINS):
        return "free_mail_domain"
    company = _lower(company_domains)
    covered = matching_domain(domain, company) or any(
        matching_domain(item, [domain]) for item in company
    )
    if covered:
        return "company_domain"
    return None


def email_problem(email: str, company_domains: Collection[str]) -> str | None:
    """`company_email` when the address is on a company domain.

    A free-mail address is allowed: it is the only way to name that sender.
    """
    domain = email.rpartition("@")[2].lower()
    if matching_domain(domain, _lower(company_domains)):
        return "company_email"
    return None
