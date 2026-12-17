"""Small, synthetic regression tests. No customer material or external checkpoints."""

import unittest
from unittest.mock import patch

import numpy as np
from evals.classification import demo
from evals.classification.common.data import dataset
from evals.classification.common.results import license_metrics
from evals.classification.license import encoding, routing, run, train
from evals.classification.license.settings import CFG
from evals.classification.license.specialists import PAIRS, routes


class LicenseTests(unittest.TestCase):
    def test_frozen_review(self):
        self.assertEqual(demo.license_policy(), ["unclassified", "renew", "unclassified", "renew"])
        self.assertEqual(CFG["renewal_cut"], -0.50)
        initial = np.array([4, 4, 4, 0])
        avg = np.tile([0.0, 0.0, 0.0, 2.0, 1.0], (4, 1))
        scores = np.array([-0.501, -0.5, -0.499, 2.0])
        actual = routes(initial, avg, scores, PAIRS[0], -CFG["renewal_cut"], top2=True)
        np.testing.assert_array_equal(actual, [4, 4, 3, 0])

    def test_expert_requires_strictly_positive_score(self):
        flags = {k: np.zeros(3, bool) for k in routing.FEATURES}
        flags["title_order"][:] = True
        flags["start_order"][:] = True
        scores = {k: np.zeros(3) for k in routing.HEADS}
        scores["invoices"][:] = [-0.1, 0, 0.1]
        pred = routing.apply(np.full(3, 4), flags, np.zeros(3, bool), scores)
        np.testing.assert_array_equal(pred, [4, 4, 3])

    def test_transfer_and_decline(self):
        flags = {k: np.zeros(3, bool) for k in routing.FEATURES}
        for k in ("active_move", "reply_done"):
            flags[k][:2] = True
        flags["after_grant_finance"][1] = True
        flags["last_decline"][2] = True
        scores = {k: np.zeros(3) for k in routing.HEADS}
        pred = routing.apply(np.array([3, 0, 3]), flags, np.ones(3, bool), scores)
        np.testing.assert_array_equal(pred, [1, 1, 4])

    def test_context_limits(self):
        row = dict(subject="S", opening="x" * 1500, replies=["A", "b" * 2000])
        self.assertEqual(
            encoding.views(row),
            [("S", "x" * 1500), ("S", "b" * 1200 + "\n" + "x" * 1400), ("", "b" * 1850)],
        )
        self.assertEqual(encoding.views(dict(row, replies=[]))[2], ("", ""))

    def test_labels_do_not_enter_features(self):
        train_rows, _ = demo.license_cases()
        rows, (labels, subtypes, folds) = dataset(train_rows, "license", training=True)
        self.assertEqual(set(rows[0]), {"subject", "opening", "replies"})
        self.assertEqual(set(labels), set(range(5)))
        self.assertEqual(len(subtypes), len(rows))
        self.assertEqual(set(folds), set(range(5)))
        with self.assertRaisesRegex(ValueError, "disjoint"):
            train.predict_fold({}, np.arange(3), np.array([0]), labels[:3], subtypes[:3], folds[:3])

    def test_counts_are_disjoint(self):
        m = license_metrics(np.array([0, 1, 2, 4, 4]), np.array([0, 4, 3, 1, 4]))
        for name in ["correct_dispatch", "missed", "wrong_class", "false_dispatch"]:
            self.assertEqual(m[name], 1)
        self.assertEqual(m["license"], 3)

    def test_real_five_fold_solver_on_small_synthetic_features(self):
        rows, _ = demo.license_cases()

        def fake_vectors(docs, checkpoint):
            # Fixtures depend on text only. No training labels are visible to the encoder.
            from sklearn.feature_extraction.text import HashingVectorizer

            hasher = HashingVectorizer(n_features=96, alternate_sign=False, dtype=np.float32)
            body = hasher.transform([d["opening"] for d in docs]).toarray()
            return dict(body=body, thread=body, replies=np.zeros_like(body))

        from pathlib import Path

        with patch.object(encoding, "embeddings", fake_vectors):
            summary = run.run(rows, None, Path("."), 1)
        self.assertEqual(summary["count"], len(rows))
        self.assertEqual(summary["license"], 20)
        self.assertTrue(0 <= summary["macro_f1"] <= 1)
