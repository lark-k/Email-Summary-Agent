"""Domain and mailbox rules for a customer, before any thread is assigned."""

import pytest

from app.customers.rules import domain_problem, email_problem

COMPANY = ["doublebridge.example", "mail.acme.example"]


@pytest.mark.parametrize(
    ("domain", "code"),
    [
        ("gmail.com", "free_mail_domain"),
        ("GoogleMail.com", "free_mail_domain"),
        ("mail.gmail.com", "free_mail_domain"),
        ("outlook.com", "free_mail_domain"),
        ("hotmail.com", "free_mail_domain"),
        ("live.com", "free_mail_domain"),
        ("msn.com", "free_mail_domain"),
        ("qq.com", "free_mail_domain"),
        ("vip.qq.com", "free_mail_domain"),
        ("foxmail.com", "free_mail_domain"),
        ("doublebridge.example", "company_domain"),
        ("MAIL.doublebridge.example", "company_domain"),
        ("acme.example", "company_domain"),
        ("contoso.example", None),
        ("notgmail.com", None),
        ("gmail.com.example", None),
    ],
)
def test_which_domains_can_identify_a_customer(domain: str, code: str | None) -> None:
    assert domain_problem(domain.lower(), COMPANY) == code


def test_a_free_mail_domain_is_refused_even_when_it_is_also_listed_as_internal() -> None:
    assert domain_problem("gmail.com", ["gmail.com"]) == "free_mail_domain"


@pytest.mark.parametrize(
    ("email", "code"),
    [
        ("a@doublebridge.example", "company_email"),
        ("a@mail.acme.example", "company_email"),
        ("a@sub.doublebridge.example", "company_email"),
        ("a@gmail.com", None),
        ("a@qq.com", None),
        ("a@contoso.example", None),
    ],
)
def test_which_mailboxes_can_identify_a_customer(email: str, code: str | None) -> None:
    assert email_problem(email, COMPANY) == code
