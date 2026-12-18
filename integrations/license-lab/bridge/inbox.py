"""Durable intake and approval. Use the same SQLite file as the Agent poller."""

import json
import sqlite3
from contextlib import ExitStack, contextmanager
from datetime import date
from pathlib import Path

from license_agent.config import Settings
from license_agent.dedupe import DedupeStore
from license_agent.executor import execute_proposal, reconcile_pending_executions
from license_agent.proposals import ProposalAlreadyOpenError, ProposalStore
from license_agent.tools import find
from license_agent.v1_client import V1Client

from .routing import Request, rows, stage


class Conflict(Exception):
    pass


class Inbox:
    def __init__(self, db, store, seen, settings, client):
        self.db = db
        self.store = store
        self.seen = seen
        self.settings = settings
        self.client = client
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS intake(
                request_id TEXT PRIMARY KEY, ticket TEXT NOT NULL UNIQUE,
                thread_id TEXT NOT NULL, conversation INTEGER NOT NULL,
                message_id TEXT NOT NULL, intent TEXT NOT NULL,
                test INTEGER NOT NULL, result TEXT NOT NULL,
                created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS origins(
                origin TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES intake
            );
        """)

    def receipt(self, request_id):
        item = self.db.execute("SELECT * FROM intake WHERE request_id=?", (request_id,)).fetchone()
        if item is None:
            raise KeyError
        result = json.loads(item["result"])
        receipt = dict(
            request_id=request_id,
            ticket=item["ticket"],
            intent=item["intent"],
            conversation=item["conversation"],
            test=bool(item["test"]),
            created=item["created"],
            **result,
        )
        if receipt["test"] and receipt["matched"] in {"customer", "license"}:
            receipt["customer"] = "lab-customer"
        if proposal_id := result.get("proposal_id"):
            p = self.store.get(proposal_id)
            if not p or p.thread_id != item["thread_id"]:
                raise Conflict
            receipt.update(
                state={
                    "STAGED": "staged",
                    "AMENDED": "staged",
                    "CONFIRMED": "confirmed",
                    "CANCELLED": "rejected",
                    "EXPIRED": "expired",
                    "EXECUTED": "executed",
                }[p.state],
                action=p.action,
                expires=p.payload.get("expires"),
                seats=p.payload.get("seats"),
                audit_id=p.executed_audit_row_id,
            )
            if result.get("reason") == "execution_failed" and p.state == "CANCELLED":
                receipt["state"] = "failed"
            if receipt["test"]:
                receipt.update(
                    target=p.payload.get("licenseId"),
                    product=p.payload.get("productName"),
                    serial=p.payload.get("serialNumber"),
                )
        return receipt

    def submit(self, req: Request):
        self.store.expire_old()
        existing = self.db.execute(
            "SELECT * FROM intake WHERE request_id=?", (req.request_id,)
        ).fetchone()
        if existing is not None:
            if (
                existing["thread_id"],
                existing["intent"],
                existing["test"],
                existing["conversation"],
            ) != (req.thread_id, req.intent, req.testable, req.conversation):
                raise Conflict
            receipt = self.receipt(req.request_id)
            if existing["message_id"] == req.message_id or receipt["state"] != "review":
                return receipt
        origins = {value for value in (req.rfc_id, req.message_id) if value}
        for origin in origins:
            owner = self.db.execute(
                "SELECT request_id FROM origins WHERE origin=?", (origin,)
            ).fetchone()
            if owner:
                if owner[0] != req.request_id:
                    raise Conflict
                return self.receipt(owner[0])
        result = self._stage_once(req, origins)
        # Intake, origin ownership and both native poller keys must commit together.
        # The Agent exposes the same SQLite connection through its transaction API.
        with self.seen.transaction() as connection:
            connection.execute(
                """
                INSERT INTO intake(
                  request_id,ticket,thread_id,conversation,message_id,intent,test,result
                )
                VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(request_id) DO UPDATE SET
                  message_id=excluded.message_id, result=excluded.result
            """,
                (
                    req.request_id,
                    "LA-" + req.request_id[:12].upper(),
                    req.thread_id,
                    req.conversation,
                    req.message_id,
                    req.intent,
                    req.testable,
                    json.dumps(result),
                ),
            )
            connection.executemany(
                "INSERT INTO origins VALUES (?,?)", [(k, req.request_id) for k in origins]
            )
            for origin in origins:
                self.seen.record_processed(origin, req.thread_id, triggered=True)
        return self.receipt(req.request_id)

    def _stage_once(self, req, origins):
        # Recover a proposal if the previous process stopped before recording its receipt.
        prior = self.db.execute(
            "SELECT id, thread_id FROM agent_proposal WHERE triggering_message_id IN (?,?) "
            "ORDER BY created_at DESC LIMIT 1",
            (req.message_id, req.rfc_id or req.message_id),
        ).fetchone()
        if prior or any(self.seen.has_processed(k) for k in origins):
            if prior and prior["thread_id"] == req.thread_id and req.testable:
                return dict(state="staged", matched="none", proposal_id=prior["id"])
            return dict(state="duplicate", matched="none", reason="already_handled")
        if self.store.find_open_by_thread(req.thread_id):
            return dict(state="review", matched="none", reason="open_proposal")
        try:
            return stage(req, self.settings, self.client, self.store)
        except ProposalAlreadyOpenError:
            return dict(state="review", matched="none", reason="open_proposal")

    def decide(self, request_id, proposal_id, decision):
        self.store.expire_old()
        current = self.receipt(request_id)
        if (
            not current["test"]
            or not proposal_id
            or current.get("proposal_id") != proposal_id
            or decision not in {"reject", "confirm"}
        ):
            raise Conflict
        if current["state"] != "staged":
            if (decision, current["state"]) in {("reject", "rejected"), ("confirm", "executed")}:
                return current
            raise Conflict
        actor = "reviewer@fixture.test"
        if decision == "reject":
            self.store.mark_cancelled(proposal_id, by_email=actor)
        else:
            self._check_target(self.store.get(proposal_id), current["intent"])
            approved = self.store.mark_confirmed(proposal_id, by_email=actor)
            outcome = execute_proposal(approved, proposal_store=self.store, v1_client=self.client)
            if not outcome.success:
                with self.db:
                    self.db.execute(
                        "UPDATE intake SET result=json_set(result,'$.reason','execution_failed') "
                        "WHERE request_id=?",
                        (request_id,),
                    )
        return self.receipt(request_id)

    def _check_target(self, proposal, intent):
        # Even a valid lab token must never grant a mutation against a non-fixture object.
        allowed = {"trial": "create_trial", "renew": "renew", "reset": "reset_all_serials"}
        if (
            proposal.requested_by != "ada@northwind.test"
            or proposal.state != "STAGED"
            or allowed.get(intent) != proposal.action
        ):
            raise Conflict
        customer = rows(find.find_customer_by_email_domain(self.client, proposal.requested_by))
        if (
            len(customer) != 1
            or customer[0]["customerId"] != "lab-customer"
            or (customer[0].get("matchedContact") or {}).get("email") != proposal.requested_by
        ):
            raise Conflict
        if proposal.action == "create_trial":
            if (proposal.payload["customerId"], proposal.payload["productId"]) != (
                "lab-customer",
                "lab-product",
            ):
                raise Conflict
            return
        target = proposal.payload["licenseId"]
        active = rows(find.find_licenses_by_customer(self.client, "lab-customer"))
        valid = [item for item in active if item["id"] == target and not item.get("superseded")]
        if target != "lab-license" or len(valid) != 1:
            raise Conflict
        if proposal.action == "renew" and date.fromisoformat(proposal.payload["expires"]) <= max(
            date.today(), date.fromisoformat(valid[0]["expirationDate"])
        ):
            raise Conflict
        if proposal.action == "reset_all_serials":
            serials = rows(find.list_serials_for_license(self.client, target))
            if (
                len(serials) != 1
                or serials[0].get("superseded")
                or serials[0].get("status") != 1
                or serials[0]["serialNumber"] != proposal.payload["serialNumber"]
            ):
                raise Conflict

    def report(self):
        self.store.expire_old()
        ids = self.db.execute("SELECT request_id FROM intake ORDER BY test DESC, rowid DESC")
        return [self.receipt(row[0]) for row in ids]


@contextmanager
def open_inbox(path: Path | None = None, *, reconcile=False):
    settings = Settings()
    if settings.license_server_origin() != "http://server:8180":
        raise RuntimeError("Expected the private License Server")
    path = path or settings.resolved_dedupe_db_path()
    with ExitStack() as stack:
        client = stack.enter_context(V1Client(settings=settings))
        store = stack.enter_context(ProposalStore(path))
        seen = stack.enter_context(DedupeStore(path))
        db = sqlite3.connect(path)
        stack.callback(db.close)
        if reconcile:
            # The Agent checks the audit log; it never replays an uncertain business operation.
            reconcile_pending_executions(proposal_store=store, v1_client=client)
        yield Inbox(db, store, seen, settings, client)
