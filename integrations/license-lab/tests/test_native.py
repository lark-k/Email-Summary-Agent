"""Exercise the original Agent against the isolated Java API using only read methods."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless

from license_agent.config import Settings
from license_agent.llm.prompts import IdentifierHints
from license_agent.message import ParsedMessage
from license_agent.proposals import ProposalStore
from license_agent.reset_pipeline import ResetExtraction, stage_reset_from_extraction
from license_agent.tools.extract import TrialExtraction
from license_agent.trial_pipeline import stage_trial_from_extraction
from license_agent.v1_client import V1Client


@skipUnless(os.environ.get("LICENSE_LAB_LIVE_READS") == "1", "requires the private test server")
class NativeLookupTests(TestCase):
    def setUp(self):
        self.settings = Settings()
        self.assertEqual(self.settings.license_server_origin(), "http://server:8180")
        directory = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(ProposalStore(Path(directory) / "lookup.sqlite"))
        client = self.enterContext(V1Client(settings=self.settings))
        self.reads = SimpleNamespace(
            get_envelope=client.get_envelope, get_paginated=client.get_paginated
        )

    def args(self, email):
        return dict(
            settings=self.settings,
            proposal_store=self.store,
            v1_client=self.reads,
            requested_by=email,
            triggering_message=ParsedMessage(
                message_id="local-native",
                thread_id="local-lookup",
                rfc822_message_id="<local-native@fixture.test>",
                references=None,
                from_address=email,
                subject="Local test request",
                body_text=f"Contact: {email}",
            ),
        )

    def reset(self, **fields):
        result = stage_reset_from_extraction(
            extraction=ResetExtraction(**fields),
            **self.args("unregistered@other.test"),
        )
        self.assertIsNotNone(result.proposal)
        self.assertEqual(result.proposal.state, "STAGED")
        self.assertEqual(result.proposal.action, "reset_all_serials")
        self.assertEqual(result.proposal.payload["licenseId"], "lab-license")

    def test_only_license_key(self):
        self.reset(license_keys=("LAB-KEY-001",))

    def test_only_serial(self):
        self.reset(serial_numbers=("LAB-SERIAL-001",))

    def test_only_customer_address(self):
        self.reset(customer_emails=("ada@northwind.test",))

    def test_unknown_customer_without_identifier(self):
        result = stage_reset_from_extraction(
            extraction=ResetExtraction(customer_emails=("person@outside.test",)),
            **self.args("person@outside.test"),
        )
        self.assertIsNone(result.proposal)
        self.assertEqual(result.kind, "needs_llm_fallback")

    def trial(self, email, name):
        result = stage_trial_from_extraction(
            extraction=TrialExtraction(
                is_trial_request=True,
                company_name=name,
                company_address="Test street",
                company_phone="",
                country="US",
                contact_first_name="Ada",
                contact_last_name="Ng",
                contact_email=email,
                product_name_hint="Lab Desktop",
                requested_seats=3,
                rationale="Synthetic request to test existing and new customer resolution.",
            ),
            hints=IdentifierHints(emails=(email,)),
            thread_messages=None,
            **self.args(email),
        )
        self.assertIsNotNone(result.proposal)
        self.assertEqual(result.proposal.state, "STAGED")
        return result.proposal

    def test_trial_for_existing_customer(self):
        proposal = self.trial("ada@northwind.test", "Northwind Lab")
        self.assertEqual(proposal.action, "create_trial")
        self.assertEqual(proposal.payload["customerId"], "lab-customer")

    def test_trial_for_new_customer(self):
        proposal = self.trial("ada@outside.test", "Outside Fixture")
        self.assertEqual(proposal.action, "provision_trial")
        self.assertEqual(proposal.payload["customer"]["companyName"], "Outside Fixture")
        self.assertEqual(proposal.payload["license"]["seats"], 3)
