import unittest

import numpy as np
from evals.classification import demo
from evals.classification.common.data import dataset
from evals.classification.common.results import platform_metrics
from evals.classification.platform import admission, features, followup, models, run
from evals.classification.platform.settings import CFG


class PlatformTests(unittest.TestCase):
    def test_support_set_is_training_only(self):
        cases, y = run.supplement()
        self.assertEqual(len(cases), 260)
        self.assertTrue(all("label" not in d for d in cases))
        np.testing.assert_array_equal(np.bincount(y), np.full(13, 20))
        labels = np.tile([0, 1, 5, 6, 7, 9, 10, 11, 12], 20)
        groups = np.arange(len(labels)) // 2
        ds = run.training_set(labels, groups, y, dict(matrices={}, signals={}, cues={}))
        self.assertFalse(set(groups) & set(ds.groups[len(labels) :]))
        for a, b in ds.parts(np.arange(ds.size), 17):
            self.assertFalse(set(groups[a]) & set(groups[b]))
            self.assertLess(max(b), len(labels))

    def test_customer_prefix_has_no_future_or_internal_posts(self):
        row = {
            "subject": "Report",
            "key": "k",
            "messages": [{"opening": "first"}, {"opening": "second"}],
        }
        a = features.windows([row])
        row["messages"].append({"opening": "future"})
        b = features.windows([row])
        self.assertEqual(a[0], b[0])
        self.assertEqual(a[1][0], b[1][0])
        self.assertEqual(a[2][0]["opening"], "second")
        self.assertNotIn("future", b[1][0]["opening"])
        np.testing.assert_array_equal(b[4], [2, 3])
        row["messages"][0]["role"] = "agent"
        with self.assertRaisesRegex(ValueError, "customer"):
            dataset([row], "platform", training=False)

    def test_clipping_signoff_and_attachment_features(self):
        from evals.classification.platform.window import project

        result = project("title", ["a" * 700, "b" * 1700])
        self.assertEqual(result["opening"], "a" * 400 + "\n\n" + "b" * 1500)
        items = ["old"] + ["middle"] * 9 + ["Please send an invoice.\nInvoice.pdf\nRegards,\nTeam"]
        result = project("title", items)
        self.assertNotIn("old", result["opening"])
        self.assertNotIn("Regards", result["opening"])
        self.assertIn("pdf", result["attachments"])
        self.assertIn("ifile", result["attachments"])
        self.assertIn("quoted", project("s", ["From: sales", "Previous question"]))

    def test_policy_and_inactive_categories(self):
        self.assertEqual(
            demo.platform_policy(), dict(first="unclassified", latest="demo", automatic=True)
        )
        self.assertEqual(set(map(int, CFG["first"]["config"])), {0, 1, 5, 6, 7, 9, 10, 11})
        self.assertEqual(CFG["audit"]["rate"], 0.05)
        self.assertEqual(admission.audit_hash("s"), admission.audit_hash("s"))

    def test_invalid_order_or_model_output_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "contiguous"):
            admission.sequence({"top": [0]}, {"top": [0]}, np.array([0]), np.array([3]), {})
        with self.assertRaisesRegex(ValueError, "probabilities"):
            admission.score({"fit": np.full((20, 1), np.nan)}, {}, {}, {}, ["k"])

    def test_first_only_and_manual_lock(self):
        seq = dict(
            idx=np.arange(2),
            row=np.array([], int),
            turn=np.array([], int),
            a_code=np.array([0, 0]),
            a_auto=np.array([True, False]),
            a_keep=np.array([False, False]),
        )
        r = followup.replay(seq, CFG["settings"])
        m = platform_metrics(np.array([0, 0]), seq, r)
        self.assertEqual(m["first"]["business_coverage"], 0.5)
        self.assertEqual(m["latest"], m["first"])
        code = "tech_support_others_desktop"
        self.assertEqual(m["first"]["automatic_per_class"][code]["f1"], 1.0)
        self.assertAlmostEqual(m["first"]["full_per_class"][code]["f1"], 2 / 3)
        locked = np.array([True, False])
        result = followup.replay(seq, CFG["settings"], locked=locked)
        self.assertFalse(result["auto"].any())
        self.assertFalse(result["ever_pilot"][0])
        self.assertEqual(
            run._predict_output(seq, result, locked)["predictions"][0],
            {"row": 0, "locked": True, "automatic": False},
        )

    def test_unsupported_strata_are_grouped(self):
        # A rare class can be merged for split balancing without changing the original labels.
        labels = np.array([0] * 10 + [12] * 10 + [8])
        split = models.folds(labels, np.arange(len(labels)), 722)
        self.assertEqual(set(split), set(range(5)))
        self.assertEqual(labels[-1], 8)
