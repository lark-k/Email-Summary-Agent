"""The browser checklist, immutable manifest and actual JSONL must agree."""

import hashlib
import json

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.models import (
    Annotation,
    AnnotationConfirmation,
    AuditEvent,
    ContentRestriction,
    Exclusion,
    Message,
    ModelPrediction,
    TrainingExport,
    TrainingExportItem,
)
from app.models.enums import ExclusionKind, MessageSource, SenderKind, UserRole
from tests.api_utils import add_user, seed_threads, sign_in, thread_of
from tests.test_annotation_confirmations import confirm
from tests.test_annotations_api import annotate
from tests.test_datasets import URL, read
from tests.test_historical_import import add_mail, archive, item, load
from tests.test_independent_annotations import SECOND, label, login
from tests.test_threads import at

ROOT = f"{URL}/training-exports"
ROWS = "training-exports/rows"


def export(api, line="platform"):
    response = api.post(ROOT, json={"business_line": line})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert f"{line}-train-" in response.headers["content-disposition"]
    assert (
        hashlib.sha256(response.content).hexdigest() == response.headers["x-training-data-version"]
    )
    return int(response.headers["x-training-export-id"]), response.content


def lines(content):
    return [json.loads(row) for row in content.splitlines()]


def predict(
    db, thread, code, version="current", *, workflow="platform", source="live", original=None
):
    message = db.scalar(select(Message.id).where(Message.thread_id == thread).order_by(Message.id))
    confirmation = None
    if source == "eval":
        message = None
        confirmation = db.scalar(
            select(AnnotationConfirmation.id).join(Annotation).where(Annotation.thread_id == thread)
        )
    prediction = ModelPrediction(
        thread_id=original or thread,
        message_id=message,
        confirmation_id=confirmation,
        source=source,
        workflow=workflow,
        provider="local",
        model_version=version,
        predicted_category=code,
        scores={},
        automatic=False,
        needs_review=True,
        review_reasons=[],
        created_at=at(5, 8),
    )
    db.add(prediction)
    db.flush()
    return prediction.id


@pytest.fixture
def examples(api, db_session):
    sign_in(api, db_session)
    holdout = "This reserved input is shared with other similar requests."
    data = [
        (holdout, False, "inquiry"),
        (holdout, False, "demo"),
        (holdout, True, "renew"),
        ("  Please give us a demo.  ", False, "demo"),
        ("开具新购发票", False, "invoice_new"),
        ("New PC. Release my old device.", True, "reset"),
        ("Internal only", False, "inquiry"),
    ]
    archive_rows = []
    ids = []
    for n, (body, positive, code) in enumerate(data, 2):
        ids.append(add_mail(db_session, n, body, internal=n == 8))
        archive_rows.append(item(n, positive, code, held=2 if n == 2 else None))
    load(db_session, archive(*archive_rows))
    db_session.commit()
    return ids


def test_latest_per_version_before_comparison_handles_merges_and_eval(api, db_session, examples):
    held, _, _, demo, invoice, reset, _ = examples
    assert read(api, "disagreements")["compared"] == 0
    predict(db_session, demo, "inquiry", "older")
    predict(db_session, demo, "demo", source="reprocess")
    predict(db_session, invoice, "invoice_extend", "older")
    latest = predict(db_session, invoice, "demo", original=999999)
    predict(db_session, held, "demo", source="eval", original=999998)
    predict(db_session, reset, "quote_new")  # No platform target.
    predict(db_session, demo, "unclassified", workflow="license")
    predict(db_session, invoice, "renew", workflow="license")
    db_session.commit()
    page = read(api, "disagreements")
    assert page["compared"] == 3 and page["total"] == page["mismatches"] == 2
    assert set(page["versions"]) == {"current", "older"}
    assert {row["prediction_source"] for row in page["items"]} == {"live", "eval"}
    (row,) = read(api, "disagreements", category="invoice_new", predicted="demo")["items"]
    assert row["thread_id"] == invoice and row["prediction_id"] == latest
    assert not read(api, "disagreements", predicted="invoice_extend")["items"]
    assert read(api, "disagreements", model_version="older", q=f"#{demo}")["total"] == 1
    assert read(api, "disagreements", model_version="unknown")["total"] == 0
    (negative,) = read(api, "disagreements", "license")["items"]
    assert negative["category"] == "unclassified" and negative["predicted_category"] == "renew"
    assert negative["subtype"].startswith("Invoice")


def test_both_files_follow_their_own_labels_never_export_eval_or_internal_mail(
    api, db_session, examples
):
    held, peer, protected, demo, invoice, reset, missing = examples
    for line in ("platform", "license"):
        predict(db_session, held, "demo", workflow=line, source="eval")
    predict(db_session, invoice, "demo")
    predict(db_session, reset, "activation", workflow="license")
    db_session.commit()
    for line in ("platform", "license"):
        page = read(api, ROWS, line)
        batch_id, content = export(api, line)
        second, repeated = export(api, line)
        assert repeated == content and batch_id != second
        result = lines(content)
        ordered = [invoice, demo] if line == "platform" else [reset, demo, invoice]
        assert [row["key"] for row in result] == list(map(str, ordered))
        assert page["priority"] == 1 and page["included"] == len(result)
        assert all(
            bad not in content.decode()
            for bad in ("reserved input", "Internal only", "predicted_category")
        )
        assert all(isinstance(row["group"], int) for row in result)
        if line == "platform":
            assert [row["label"] for row in result] == ["invoice_new", "demo"]
            assert result[1]["messages"] == [{"opening": "Please give us a demo."}]
            assert page["reasons"] == {"eval": 1, "isolated": 1, "missing": 1}
        else:
            assert [row["label"] for row in result] == ["reset", "unclassified", "unclassified"]
            assert result[0]["subtype"] == "" and result[2]["subtype"].startswith("Invoice")
            assert result[2]["opening"] == "开具新购发票" and result[2]["replies"] == []
            assert all(0 <= row["fold"] < 5 for row in result)
            assert page["reasons"] == {"eval": 3, "missing": 1}

        args = {"business_line": line}
        past = read(api, ROWS, line, batch_id=batch_id)
        assert past["batch"]["data_version"] == hashlib.sha256(content).hexdigest()
        assert past["items"] == [
            {**row, "position": i if not row["reason"] else None}
            for i, row in enumerate(page["items"], 1)
        ]
        assert read(api, ROWS, line, batch_id=batch_id, outcome="priority")["total"] == 1
        assert read(api, ROWS, line, reason="missing")["items"][0]["thread_id"] == missing
        assert (
            read(api, ROWS, line, outcome="included", page=2, page_size=1)["items"][0]["thread_id"]
            == ordered[1]
        )
        assert (
            read(api, "training-exports", line, page_size=1, page=2)["items"][0]["id"] == batch_id
        )
        manifest = api.get(f"{ROOT}/{batch_id}/manifest", params=args)
        assert manifest.status_code == 200 and b"Request " not in manifest.content
        for entry, detail in zip(lines(manifest.content), past["items"], strict=True):
            assert all(
                entry[k] == detail[k]
                for k in (
                    "thread_id",
                    "reason",
                    "category",
                    "group_id",
                    "position",
                    "prediction_id",
                )
            )
            if entry["position"]:
                assert entry["thread_id"] == int(result[entry["position"] - 1]["key"])
        assert api.get(f"{ROOT}/{batch_id}/file", params=args).content == content
        assert (
            api.get(
                f"{ROOT}/{batch_id}/file",
                params={"business_line": "license" if line == "platform" else "platform"},
            ).status_code
            == 404
        )
        assert {row["thread_id"] for row in read(api, ROWS, line, outcome="excluded")["items"]} == (
            {held, peer, missing} if line == "platform" else {held, peer, protected, missing}
        )
    for row in lines(api.get("/api/annotations/export").content):
        assert row["thread_id"] not in (held, peer, protected)
    event = db_session.scalar(select(AuditEvent).where(AuditEvent.action == "training_exported"))
    assert event.after["priority"] == 1 and "demo" not in json.dumps(event.after)
    assert "subject" not in TrainingExportItem.__table__.c


def test_opening_and_recent_cleaned_customer_turns_only(api, db_session):
    sign_in(api, db_session)
    thread = add_mail(db_session, 2, "Opening")
    ref = db_session.scalar(select(Message.source_ref).where(Message.thread_id == thread))
    for n, body in enumerate(["middle", "recent", "last", "  ", "advertisement", "staff"], 3):
        mail = Message(
            thread_id=thread,
            source=MessageSource.FILE,
            dedup_key=f"post-{n}",
            source_ref=f"{ref[:-1]}{n}",
            internal_date=at(4, n),
            cleaned_body=body,
            body_text="unprocessed text",
            sender_kind=SenderKind.INTERNAL if n == 8 else SenderKind.CUSTOMER,
        )
        if n == 7:
            mail.exclusion = Exclusion(kind=ExclusionKind.MARKETING, rule="sample")
        db_session.add(mail)
    db_session.flush()
    load(db_session, archive(item(2, False, "demo")))
    db_session.commit()
    (example,) = lines(export(api)[1])
    assert example["messages"] == [{"opening": s} for s in ("Opening", "recent", "last")]
    (license_row,) = lines(export(api, "license")[1])
    assert license_row["opening"] == "Opening" and license_row["replies"] == ["recent", "last"]
    legacy = api.get("/api/annotations/export").text
    assert "advertisement" not in legacy and "staff" not in legacy


def test_prior_file_rechecks_restrictions_and_expiry_without_rewriting_manifest(
    api, db_session, examples
):
    _, _, _, demo, invoice, *_ = examples
    batch, body = export(api)
    snapshot = read(api, ROWS, batch_id=batch)
    predict(db_session, invoice, "inquiry")
    db_session.commit()
    assert read(api, ROWS, batch_id=batch) == snapshot
    path = f"{ROOT}/{batch}/file?business_line=platform"
    assert api.get(path).content == body
    assert export(api)[1] != body  # New priority order.
    mail = db_session.scalar(select(Message).where(Message.thread_id == demo))
    mail.cleaned_body = "Changed after export"
    db_session.commit()
    assert api.get(path).status_code == 409
    mail.bodies_expired_at = at(6, 8)
    db_session.add(ContentRestriction(target="thread", value=str(invoice)))
    db_session.commit()
    assert api.get(path).json()["error"]["details"][0]["code"] == "training_data_changed"
    assert api.post(ROOT, json={"business_line": "platform"}).status_code == 409
    assert read(api, "training-exports")["total"] == 2
    assert read(api, ROWS)["reasons"]["expired"] == read(api, ROWS)["reasons"]["restricted"] == 1
    assert read(api, ROWS, batch_id=batch) == snapshot
    assert all(
        row["thread_id"] != invoice and "Changed after export" not in row["text"]
        for row in lines(api.get("/api/annotations/export").content)
    )


def test_only_final_confirmed_targets_and_no_stale_redownload(api, db_session):
    seed_threads(db_session)
    sign_in(api, db_session)
    add_user(db_session, SECOND, UserRole.ADMIN)
    thread = thread_of(db_session, "<i@x>")
    data = {"thread": thread, "path": f"/api/threads/{thread}/annotations"}
    predict(db_session, thread, "demo")
    db_session.commit()
    assert not read(api, "disagreements")["total"]
    correction = annotate(api, data, "category", "inquiry")
    confirm(api, correction, "train")
    batch, content = export(api)
    assert lines(content)[0]["label"] == "inquiry"
    assert not read(api, ROWS, "license")["total"]
    vote = label(api, data, False, "quote_new")
    assert read(api, ROWS)["reasons"] == {"pending": 1}
    assert api.get(f"{ROOT}/{batch}/file?business_line=platform").status_code == 409
    confirm(api, vote, "train")
    latest, _ = export(api)
    assert read(api, ROWS, batch_id=batch)["items"][0]["category"] == "inquiry"
    api.post(f"/api/annotations/{vote['id']}/unconfirm").raise_for_status()
    assert api.get(f"{ROOT}/{latest}/file?business_line=platform").status_code == 409
    login(api, SECOND)
    label(api, data, True, "renew")
    assert not read(api, "disagreements")["items"] and not read(api, ROWS, "license")["items"]


@pytest.mark.parametrize("role", [None, UserRole.VIEWER, UserRole.ANNOTATOR])
def test_protected_endpoints_require_admin(api, db_session, role):
    if role:
        sign_in(api, db_session, role)
    expected = 403 if role else 401
    for path in (
        "disagreements",
        "training-exports",
        ROWS,
        "training-exports/1/file",
        "training-exports/1/manifest",
    ):
        assert api.get(f"{URL}/{path}?business_line=platform").status_code == expected
    assert api.post(ROOT, json={"business_line": "platform"}).status_code == expected


def test_invalid_requests_do_not_create_batches_and_records_are_append_only(
    api, db_session, examples
):
    for payload in ({"business_line": "invalid"}, {"business_line": "platform", "dataset": "eval"}):
        assert api.post(ROOT, json=payload).status_code == 422
    assert not db_session.scalar(select(TrainingExport.id))
    batch, _ = export(api)
    for statement in (
        "UPDATE training_export SET priority=0 WHERE id=:id",
        "DELETE FROM training_export_item WHERE batch_id=:id",
    ):
        with pytest.raises(IntegrityError), db_session.begin_nested():
            db_session.execute(text(statement), {"id": batch})
