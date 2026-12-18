"""Exercise the real file-mode pipeline with isolated, non-customer requests."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.engine import make_url

from app.connectors.base import NormalizedMessage
from app.core.config import get_settings
from app.core.db import create_db_engine, create_session_factory, session_scope
from app.learning.configs import ensure_active
from app.llm import create_llm_client
from app.models import LicenseDecision, MailGroup, Message
from app.pipeline.classify import classify_threads
from app.pipeline.dispatch import dispatch, enabled
from app.pipeline.run import PipelineConfig, prepare_messages

CASES = [
    [
        "activate",
        "License activation failed",
        "I cannot activate my license. It shows an activation error on my existing computer. "
        "Please help diagnose the activation failure.\nLicense key: LAB-KEY-001",
    ],
    [
        "reset",
        "Reset my license",
        "Please reset my license and release its activation from the old computer. "
        "I need to install it on my new laptop.\nSerial number: LAB-SERIAL-001",
    ],
    [
        "trial",
        "Free trial request",
        "I would like to request a free trial license to evaluate your product for 30 days."
        "\nProduct: Lab Desktop\nSeats: 1",
    ],
    [
        "renew",
        "License renewal",
        "Please renew our current license for another year. Please extend our existing "
        "license until May 31, 2031.\nLicense key: LAB-KEY-001\nRenew until: 2031-05-31",
    ],
    [
        "invoice",
        "Invoice for renewal",
        "Please renew our current license for another year and send me the renewal invoice."
        "\nLicense key: LAB-KEY-001",
    ],
    [
        "unknown",
        "Renew my current license",
        "Please renew our existing license for another year. Can you update the current "
        "subscription?\nLicense key: LAB-KEY-001",
    ],
    [
        "unrelated",
        "Product demonstration",
        "Could you schedule a product demonstration with your sales team?",
    ],
    [
        "decline",
        "Trial license application",
        "Please send me a 30-day free trial license so our team can evaluate this software."
        "\nProduct: Lab Desktop\nSeats: 3",
    ],
    [
        "execute",
        "Reset license on a replacement PC",
        "Please reset my license so I can activate it on the replacement laptop. "
        "The old laptop was lost.\nLicense key: LAB-KEY-001",
    ],
    [
        "trylater",
        "License activation error",
        "The activation of my license fails. Could you help with the activation error?"
        "\nLicense key: LAB-KEY-001",
    ],
]


def exercise():
    settings = get_settings()
    if (
        not enabled(settings)
        or settings.llm_provider != "fake"
        or make_url(settings.database_url).database != "license_lab"
    ):
        raise RuntimeError("Run only in the isolated lab")
    factory = create_session_factory(create_db_engine(settings.database_url))
    config = PipelineConfig.from_settings(settings)
    with session_scope(factory) as session:
        for group in ("lab", "rosetta-group", "support-group"):
            address = f"{group}@groups.test"
            if not session.scalar(select(MailGroup).where(MailGroup.address == address)):
                session.add(MailGroup(name=group, address=address))
        session.flush()
        current = ensure_active(session, settings)
    start = datetime.now(UTC) - timedelta(minutes=len(CASES))
    messages = [
        NormalizedMessage(
            source="file",
            source_ref=f"/fixtures/{case}.eml",
            rfc_message_id=f"<{case}@fixture.test>",
            internal_date=start + timedelta(minutes=i),
            from_address="ada@northwind.test",
            from_name="Ada Ng",
            to_addresses=("lab@groups.test",),
            body_text=body,
            subject=subject,
        )
        for i, (case, subject, body) in enumerate(CASES)
    ]
    prepare_messages(factory, messages, config=config)
    client = create_llm_client(settings, factory, effective_config=current.snapshot)
    try:
        for item in messages:
            with session_scope(factory) as session:
                tid = session.scalar(
                    select(Message.thread_id).where(Message.source_ref == item.source_ref)
                )
                assert tid
                classify_threads(
                    session, [tid], client=client, policy=config.classification, effective=current
                )
                row = session.get_one(LicenseDecision, tid)
                print(item.source_ref, tid, row.intent, row.status, flush=True)
    finally:
        client.close()
    print(dispatch(factory, settings, limit=200))


if __name__ == "__main__":
    exercise()
