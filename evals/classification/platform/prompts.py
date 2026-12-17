"""Local multilingual semantic heads and their pinned checkpoint."""

import numpy as np

from .text import messages


def options(title, *answers):
    return dict(
        type="choice",
        instructions=title,
        criteria={chr(65 + i): x for i, x in enumerate(answers)},
    )


PROMPT = {
    "intent": options(
        (
            "Classify the sender's immediate request. Distinguish the new message from "
            "older quoted text and boilerplate."
        ),
        "Help solve a software, system, account or deployment problem.",
        "Discuss a price proposal, purchase, renewal, invoice, payment or order.",
        "Learn about product options, policy, licensing terms, features, trial or demonstration.",
        (
            "Notice, unsolicited outreach, unrelated content, courtesy without a request "
            "or insufficient evidence."
        ),
    ),
    "stage": options(
        (
            "Which stage of a software sale is reflected by the current action? Read both "
            "subject and body."
        ),
        (
            "Ask for a specific quote, cost estimate, volume pricing, negotiated price or "
            "proposed terms before commitment."
        ),
        (
            "Confirm an order, send a purchase order, obtain or correct an invoice or "
            "receipt, arrange or confirm payment."
        ),
        (
            "Ask about policy, software, capabilities, process or general pricing without "
            "a concrete order or quote."
        ),
        "No commercial intent, irrelevant text or cannot tell.",
    ),
    "term": options(
        "If the customer is discussing payment or pricing, which agreement is concerned?",
        "Renew, maintain or extend a previous term on an existing subscription.",
        "New purchase, extra seats, new users, additional licenses or a first order.",
        "Not stated, neither or not applicable.",
    ),
    "question": options(
        "What action does the customer seek from the software provider?",
        "Schedule, attend or request a live product demonstration or guided walkthrough.",
        "Start a free trial or obtain temporary evaluation access.",
        (
            "Receive general information, licensing details, compatibility, security or "
            "product policy answers."
        ),
        "Correct a fault, resolve an access issue or get technical assistance.",
        "Other action or unclear.",
    ),
    "tech": options(
        "What kind of technical assistance does the customer seek?",
        "Fix or install an application or file viewer on a desktop or laptop computer.",
        "Fix a web site, company service, deployment, server, database or shared account.",
        "Neither area or no evidence for a specific technical problem.",
    ),
}
QUESTIONS = {
    "response": options(
        (
            "For this incoming customer message choose the best next response by software "
            "staff. Consider the current request first. Ignore the wording of older "
            "quoted mail."
        ),
        "Troubleshoot or provide technical instructions to get a product working.",
        "Prepare pricing or a formal quotation before a purchase decision.",
        "Complete an order, bill the customer or resolve a payment or invoice question.",
        "Give information about the product, terms or policy, without a transaction or incident.",
        "Arrange a demonstration or product walkthrough.",
        "No actionable customer request or another request.",
    ),
    "document": options(
        (
            "Which commercial document is the customer asking the vendor to produce or "
            "act on? The subject may be stale."
        ),
        "A quote, estimate, pricing breakdown, updated offer or bid.",
        "An invoice, payment link, receipt, purchase order or remittance.",
        "The message mentions sales, but is asking for clarification or something else.",
        "Not about a sales transaction.",
    ),
    "lifecycle": options(
        "Identify the kind of software agreement the sender is concerned with, if any.",
        "Extension, renewal, ongoing maintenance or an existing subscription.",
        "First purchase, extra copies, new individual or additional seats.",
        "No clear distinction.",
    ),
    "milestone": options(
        (
            "What stage of procurement does this request indicate? Choose by the current "
            "message, including purchase documents."
        ),
        "Learning options or asking about the product.",
        "Obtaining prices, comparing offers, preparing a budget or negotiating before a decision.",
        "Ready to purchase, confirming, executing or paying for an order.",
        "Already using the software and needs help.",
        "Unrelated or unclear.",
    ),
    "info": options(
        "What type of answer would resolve the immediate issue?",
        (
            "General explanation about licensing, features, requirements, versions, "
            "agreements or cancellation."
        ),
        "Individual technical help fixing a concrete problem.",
        "An actual product demonstration or live presentation.",
        "Money, a concrete price, an order, billing or a commercial change.",
        "None of these.",
    ),
    "request": options(
        "Read the sender's intent. What concrete action are they asking for?",
        "A specific price or quotation for the requested quantity or period.",
        "A firm order or payment, including a question about billing documents.",
        "Advice or a question without a definite purchase action.",
        "Help with installed software or deployment.",
        "Show how the product works in a meeting.",
        "Another action or no customer request.",
    ),
}


def encode(texts, model, prompts=QUESTIONS):
    replies = model.predict_batch(
        texts, prompts, batch_size=6, max_len=320, head_max_len=220, sort_by_length=True
    )
    values = []
    for r in replies:
        a = r["answers"]
        one = []
        for k, d in prompts.items():
            scores = [float(a[k]["probabilities"][v]) for v in d["criteria"]]
            assert min(scores) >= 0 and abs(sum(scores) - 1) < 1.0e-3
            one += scores
        values.append(one)
    assert len(values) == len(texts)
    return np.asarray(values)


def message(v):
    title, rows = messages(v)
    assert len(rows) == 1 and rows[0][0] == "C"
    _, s, ft, _ = rows[0]
    return (
        "Subject: "
        + title[:200]
        + "\nCustomer: "
        + s[:1400]
        + "\nAttachment types: "
        + " ".join(sorted(ft))
    )
