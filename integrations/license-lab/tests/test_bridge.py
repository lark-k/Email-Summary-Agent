"""Adapter contract with the real Agent stores, isolated from mail and business writes."""

from base64 import urlsafe_b64encode
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from bridge.inbox import Conflict, open_inbox
from bridge.routing import Request, Review, field, rows
from license_agent.poll import PENDING_LABEL, poll_once
from license_agent.tools import find

CONTACT = {"email": "ada@northwind.test"}
CUSTOMER = {"customerId": "lab-customer", "matchedContact": CONTACT}
LICENSE = {
    "id": "lab-license",
    "customerId": "lab-customer",
    "expirationDate": "2030-05-31",
    "licenseKey": "LAB-KEY-001",
}
KEY = "License key: LAB-KEY-001"
RENEWAL = KEY + "\nRenew until: 2031-05-31"


def request(key="a", **changes):
    data = dict(
        request_id=key * 64,
        conversation=1,
        thread_id="thread1",
        message_id=f"message-{key}",
        rfc_id=f"<{key}@fixture.test>",
        intent="renew",
        sender=CONTACT["email"],
        subject="Renewal",
        posts=[RENEWAL],
        source="fixture",
    )
    return Request(**{**data, **changes})


class BridgeTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.inbox = self.enterContext(open_inbox(Path(directory) / "test.db"))
        self.execute = self.enterContext(patch("bridge.inbox.execute_proposal"))
        self.reads = {}
        for name, data in {
            "find_customer_by_email_domain": [CUSTOMER],
            "find_licenses_by_customer": [LICENSE],
            "find_license_by_key": [LICENSE],
            "list_serials_for_license": [{"serialNumber": "LAB-SERIAL-001", "status": 1}],
        }.items():
            self.reads[name] = self.enterContext(
                patch.object(find, name, return_value={"data": data})
            )

    def decide(self, item, mode="confirm"):
        return self.inbox.decide(item["request_id"], item["proposal_id"], mode)

    def test_cross_intake_and_duplicate_retry(self):
        msg = request()
        item = self.inbox.submit(msg)
        self.assertEqual(item, self.inbox.submit(msg))
        self.assertTrue(self.inbox.seen.has_processed(msg.message_id))
        self.assertTrue(self.inbox.seen.has_processed(msg.rfc_id))
        self.assertEqual(len(list(self.inbox.store.iter_by_state("STAGED"))), 1)
        with self.assertRaises(Conflict):
            self.inbox.submit(request("b", rfc_id=msg.rfc_id))
        with self.assertRaises(Conflict):
            self.inbox.submit(request(source="archive"))
        self.execute.assert_not_called()

    def test_agent_received_first(self):
        msg = request()
        self.inbox.seen.record_processed(msg.message_id, msg.thread_id, triggered=True)
        self.assertEqual(self.inbox.submit(msg)["state"], "duplicate")
        self.assertEqual(list(self.inbox.store.iter_by_state("STAGED")), [])

    def poll_fake_mailbox(self, msg):
        mailbox = Mock(spec=["list_unread_message_ids", "get_message", "mark_read"])
        mailbox.list_unread_message_ids.return_value = [msg.message_id]
        mailbox.get_message.return_value = {
            "id": msg.message_id,
            "threadId": msg.thread_id,
            "payload": {
                "mimeType": "text/plain",
                "headers": [
                    {"name": "From", "value": msg.sender},
                    {"name": "Message-ID", "value": msg.rfc_id},
                    {"name": "Subject", "value": "Renewal"},
                ],
                "body": {"data": urlsafe_b64encode(b"#renew\n" + RENEWAL.encode()).decode()},
            },
        }
        # Real parsing, routing and dedupe, with no outbound mail or cloud call.
        with patch("license_agent.poll._handle_triggered") as triggered:
            stats = poll_once(
                client=mailbox,
                store=self.inbox.seen,
                settings=self.inbox.settings,
                proposal_store=self.inbox.store,
                pending_label_id_cache={PENDING_LABEL: "local-label"},
            )
        return stats, mailbox, triggered

    def test_native_poll_skips_a_request_received_from_platform(self):
        msg = request()
        item = self.inbox.submit(msg)
        stats, mailbox, triggered = self.poll_fake_mailbox(msg)
        self.assertEqual((stats.listed, stats.skipped_dedupe), (1, 1))
        mailbox.get_message.assert_not_called()
        mailbox.mark_read.assert_not_called()
        triggered.assert_not_called()
        self.assertEqual(self.inbox.report(), [item])
        self.assertEqual(len(list(self.inbox.store.iter_by_state("STAGED"))), 1)

    def test_native_poll_before_platform_prevents_second_proposal(self):
        msg = request()
        stats, mailbox, triggered = self.poll_fake_mailbox(msg)
        self.assertEqual((stats.listed, stats.triggered), (1, 1))
        triggered.assert_called_once()
        mailbox.mark_read.assert_called_once_with(msg.message_id)
        self.assertEqual(self.inbox.submit(msg)["state"], "duplicate")
        self.assertEqual(list(self.inbox.store.iter_by_state("STAGED")), [])
        self.execute.assert_not_called()

    def test_poll_and_intake_identifiers_are_committed_together(self):
        msg = request()
        original = self.inbox.seen.record_processed
        calls = []

        def fail_second(key, *args, **kwargs):
            calls.append(key)
            if len(calls) == 2:
                raise OSError("interrupted")
            return original(key, *args, **kwargs)

        with (
            patch.object(self.inbox.seen, "record_processed", side_effect=fail_second),
            self.assertRaises(OSError),
        ):
            self.inbox.submit(msg)
        self.assertEqual(self.inbox.report(), [])
        self.assertFalse(self.inbox.seen.has_processed(msg.message_id))
        self.assertFalse(self.inbox.seen.has_processed(msg.rfc_id))
        staged = list(self.inbox.store.iter_by_state("STAGED"))
        self.assertEqual(len(staged), 1)
        self.assertEqual(self.inbox.submit(msg)["proposal_id"], staged[0].id)
        self.assertTrue(self.inbox.seen.has_processed(msg.message_id))
        self.assertTrue(self.inbox.seen.has_processed(msg.rfc_id))
        self.assertEqual(len(self.inbox.report()), 1)
        self.execute.assert_not_called()

    def test_recover_after_staging_before_receipt(self):
        msg = request()
        existing = self.inbox.store.create(
            action="renew",
            payload={"licenseId": "lab-license", "expires": "2031-05-31"},
            thread_id=msg.thread_id,
            triggering_message_id=msg.rfc_id,
            requested_by=msg.sender,
        )
        self.assertEqual(self.inbox.submit(msg)["proposal_id"], existing.id)
        self.assertEqual(len(list(self.inbox.store.iter_by_state("STAGED"))), 1)
        self.execute.assert_not_called()

    def test_retry_transient_read_failure_and_clarify_same_ticket(self):
        lookup = self.reads["find_customer_by_email_domain"]
        lookup.side_effect = TimeoutError
        msg = request(posts=[KEY])
        with self.assertRaises(TimeoutError):
            self.inbox.submit(msg)
        self.assertFalse(self.inbox.seen.has_processed(msg.message_id))
        lookup.side_effect = None
        original = self.inbox.submit(msg)
        self.assertEqual(original["reason"], "expiry_missing")
        followup = request(message_id="m2", rfc_id="<2@fixture.test>", posts=[RENEWAL])
        updated = self.inbox.submit(followup)
        self.assertEqual(original["ticket"], updated["ticket"])
        self.assertEqual(updated["state"], "staged")
        self.assertEqual(self.inbox.submit(msg), updated)
        self.assertEqual(len(self.inbox.report()), 1)
        self.execute.assert_not_called()

    def test_new_request_while_proposal_is_open(self):
        first = self.inbox.submit(request())
        second = self.inbox.submit(request("b", intent="trial"))
        self.assertNotEqual(first["ticket"], second["ticket"])
        self.assertEqual(second["reason"], "open_proposal")
        self.execute.assert_not_called()

    def test_archive_never_approvable_even_with_exact_synthetic_match(self):
        item = self.inbox.submit(request(source="archive"))
        self.assertFalse(item["test"])
        self.assertEqual(item["reason"], "archive_read_only")
        self.assertNotIn("proposal_id", item)
        with self.assertRaises(Conflict):
            self.inbox.decide(item["request_id"], "ANYONE", "confirm")
        self.execute.assert_not_called()

    def test_activation_read_only_and_unsafe_reset(self):
        item = self.inbox.submit(request(intent="activation", posts=[KEY]))
        self.assertEqual(item["state"], "diagnosed")
        self.assertNotIn("proposal_id", item)
        self.reads["list_serials_for_license"].return_value = {"data": [{"id": 1}, {"id": 2}]}
        unsafe = self.inbox.submit(request("b", intent="reset", posts=[KEY]))
        self.assertEqual(unsafe["reason"], "ambiguous_match")
        self.assertNotIn("proposal_id", unsafe)
        self.execute.assert_not_called()

    def test_missing_customer_and_ambiguous_targets(self):
        for key, matches, reason in [
            ("a", [], "customer_missing"),
            ("b", [CUSTOMER, CUSTOMER], "ambiguous_match"),
            ("c", [{"matchedContact": {}}], "customer_unclear"),
        ]:
            self.reads["find_customer_by_email_domain"].return_value = {"data": matches}
            self.assertEqual(self.inbox.submit(request(key))["reason"], reason)
        with self.assertRaises(Review):
            rows({"data": [LICENSE], "meta": {"page": {"total": 2}}})
        with self.assertRaises(Review):
            field("Seats: 1\nSeats: 9", "seats")
        self.execute.assert_not_called()

    def test_expired_or_rejected_never_executed(self):
        item = self.inbox.submit(request())
        self.assertEqual(self.decide(item, "reject")["state"], "rejected")
        self.assertEqual(self.decide(item, "reject")["state"], "rejected")
        with self.assertRaises(Conflict):
            self.decide(item)
        other = self.inbox.submit(request("b"))
        self.inbox.store.expire_old(now=datetime.now(UTC) + timedelta(days=8))
        with self.assertRaises(Conflict):
            self.decide(other)
        self.assertEqual(self.inbox.receipt(other["request_id"])["state"], "expired")
        self.execute.assert_not_called()

    def test_recheck_target_before_execution(self):
        item = self.inbox.submit(request())
        with self.assertRaises(Conflict):
            self.inbox.decide(item["request_id"], "OTHER", "confirm")
        self.reads["find_licenses_by_customer"].return_value = {"data": []}
        with self.assertRaises(Conflict):
            self.decide(item)
        self.execute.assert_not_called()

    def test_confirmed_write_only_once(self):
        def write(proposal, *, proposal_store, v1_client):
            self.assertEqual(proposal.state, "CONFIRMED")
            proposal_store.mark_executed(proposal.id, executed_audit_row_id="audit1")
            return SimpleNamespace(success=True)

        self.execute.side_effect = write
        item = self.inbox.submit(request())
        self.execute.assert_not_called()
        self.assertEqual(self.decide(item)["audit_id"], "audit1")
        self.assertEqual(self.decide(item)["state"], "executed")
        self.execute.assert_called_once()

    def test_execution_failure_does_not_replay(self):
        def fail(proposal, *, proposal_store, v1_client):
            proposal_store.mark_cancelled(proposal.id, by_email=proposal.confirmed_by)
            return SimpleNamespace(success=False)

        self.execute.side_effect = fail
        item = self.inbox.submit(request())
        self.assertEqual(self.decide(item)["state"], "failed")
        with self.assertRaises(Conflict):
            self.decide(item)
        self.execute.assert_called_once()
