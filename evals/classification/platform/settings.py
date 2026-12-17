"""Selected first-contact, customer-reply and sampling settings."""

import json
from pathlib import Path

import numpy as np

CFG = json.loads(Path(__file__).with_name("config.json").read_text(encoding="utf8"))
ACTIVE = np.array([0, 1, 5, 6, 7, 9, 10, 11])
CODES = [
    "tech_support_others_desktop",
    "tech_support_others_enterprise",
    "tech_support_reset",
    "tech_support_activation",
    "tech_support_others_app",
    "invoice_extend",
    "invoice_new",
    "inquiry",
    "free_trial_new",
    "quote_extend",
    "quote_new",
    "demo",
    "unclassified",
]


def order(prob):
    # Backend breaks exact ties by category code, not by row index.
    idx = np.argsort(np.asarray(CODES[:12]))
    return idx[np.argsort(-prob[:, idx], axis=1, kind="stable")]


FLAGS = [
    "tiny",
    "short",
    "long",
    "preview",
    "qt",
    "it",
    "ext",
    "qask",
    "iask",
    "commit",
    "pay",
    "decline",
    "discount",
    "more",
    "price",
    "book",
    "askdemo",
    "demo",
    "trial",
    "qty",
    "purchase",
    "fault",
    "question",
    "qpaid",
    "icross",
    "rt",
    "mixed",
    "empty",
    "vague",
    "file",
    "qfile",
    "ifile",
]
