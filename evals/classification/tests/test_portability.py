"""Check portable model bundles and strict JSONL boundaries using fictional input only."""

import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from evals.classification import checkpoints, demo, runtime
from evals.classification.common import bundle
from evals.classification.common.data import dataset
from evals.classification.common.results import digest
from evals.classification.license import encoding, features, run, train
from evals.classification.platform import encoding as platform_encoding
from scipy import sparse
from sklearn.feature_extraction.text import HashingVectorizer


def fixture_vectors(docs, checkpoint=None):
    h = HashingVectorizer(n_features=96, alternate_sign=False, dtype=np.float32)
    text = h.transform([row["opening"] for row in docs]).toarray()
    return dict(body=text, thread=text, replies=np.zeros_like(text))


class PortableTests(TestCase):
    def test_numeric_bundle_refuses_wrong_task_and_overwrites(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "params.npz"
            data = dict(dense=np.array([8, 9]), nested=(1, ["a", "b"]), mat=sparse.eye(3))
            bundle.save(path, "license", data)
            restored = bundle.load(path, "license")
            self.assertEqual(restored["nested"], data["nested"])
            np.testing.assert_array_equal(restored["dense"], data["dense"])
            np.testing.assert_array_equal(restored["mat"].toarray(), np.eye(3))
            with self.assertRaisesRegex(ValueError, "different"):
                bundle.load(path, "platform")
            with self.assertRaises(FileExistsError):
                bundle.save(path, "license", data)
            with self.assertRaises(TypeError):
                bundle.save(path.with_suffix(".other"), "license", dict(model=np.array([object()])))

    def test_damaged_model_is_not_silently_replaced(self):
        with TemporaryDirectory() as root:
            target = Path(root) / checkpoints.E5
            target.mkdir()
            file = target / next(iter(checkpoints.SPEC[checkpoints.E5]["files"]))
            file.write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                checkpoints.prepare(Path(root), "license")
            self.assertEqual(file.read_bytes(), b"wrong")

    def test_load_predict_never_trains(self):
        tr, te = demo.license_cases()
        with TemporaryDirectory() as root, patch.object(encoding, "embeddings", fixture_vectors):
            path = Path(root) / "trained.npz"
            run.run(tr, None, Path(root), 1, export=path)
            self.assertIsNone(bundle.inspect_upload(path, "license")["training_sha256"])
            with patch.object(train, "fit", side_effect=AssertionError("unexpected fit")):
                loaded = run.run(None, te, Path(root), 1, bundle=path)
            self.assertEqual([item["code"] for item in loaded["predictions"]], ["trial", "reset"])
            self.assertNotIn(te[0]["opening"], json.dumps(loaded))

    def test_registry_checks_exact_training_bytes_task_version_and_settings(self):
        training, _ = demo.license_cases()
        self.addCleanup(runtime.parameters.cache_clear)
        with TemporaryDirectory() as root, patch.object(encoding, "embeddings", fixture_vectors):
            directory = Path(root)
            self.enterContext(patch.object(runtime, "REGISTRY", directory))
            self.enterContext(patch.object(runtime, "TRAINED", directory / "live"))
            raw = ("\r\n".join(map(json.dumps, training)) + "\r\n").encode("utf-8-sig")
            source = directory / "train.jsonl"
            source.write_bytes(raw)
            upload = directory / ("a" * 32 + ".upload")
            run.run(source, None, directory, 1, export=upload)
            version = sha256(upload.read_bytes()).hexdigest()
            data = dict(task="license", upload=upload.stem, version=version)
            signature = runtime.inspect_upload(data)
            self.assertEqual(signature["training_sha256"], sha256(raw).hexdigest())
            self.assertEqual(signature["task"], "license")
            for change in (dict(task="platform"), dict(version="b" * 64), dict(upload="invalid")):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    runtime.inspect_upload({**data, **change})
            with patch.object(bundle, "SCHEMA", bundle.SCHEMA + 1), self.assertRaises(ValueError):
                runtime.inspect_upload(data)
            target = upload.rename(directory / f"{version}.npz")
            self.assertIn("params", runtime.parameters("license", version, registered=True))
            # Even an identical digest in the evaluation cache cannot repair a
            # missing live deployment. Registered bundles require explicit selection.
            with self.assertRaises(FileNotFoundError):
                runtime.parameters("license", version)
            with self.assertRaises(ValueError):
                runtime.parameters("platform", version, registered=True)
            runtime.TRAINED.mkdir()
            (runtime.TRAINED / "license.npz").write_bytes(target.read_bytes())
            self.assertIn("params", runtime.parameters("license", version))
            target.write_bytes(b"changed")
            runtime.parameters.cache_clear()
            with self.assertRaisesRegex(ValueError, "bundle mismatch"):
                runtime.parameters("license", version, registered=True)
            target.unlink()
            with self.assertRaises(FileNotFoundError):
                runtime.parameters("license", version, registered=True)

    def test_registration_requires_a_complete_numeric_bundle(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "bad.npz"
            for invalid in (dict(meta=np.array([object()])), dict(a0=np.zeros(1)), dict(extra=0)):
                np.savez(path, **invalid)
                with self.assertRaises(ValueError):
                    bundle.inspect_upload(path, "license")
            path.write_bytes(b"not an archive")
            with self.assertRaises(ValueError):
                bundle.inspect_upload(path, "license")
            path.unlink()
            bundle.save(path, "license", dict(params=dict(labels=np.arange(5))))
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                bundle.inspect_upload(path, "license")

    def test_query_projection_matches_held_out_fit(self):
        tr, te = demo.license_cases()
        rows, (labels, subtypes, folds) = dataset(tr, "license", training=True)
        queries, _ = dataset(te, "license", training=False)
        both = rows + queries
        all_data = features.build(both, fixture_vectors(both))
        train_ids = np.arange(len(rows))
        test_ids = np.arange(len(rows), len(both))
        predicted = train.predict_fold(all_data, train_ids, test_ids, labels, subtypes, folds)
        data = features.build(rows, fixture_vectors(rows), export=True)
        params = train.fit(data, labels, subtypes, folds)
        cross = features.build(queries, fixture_vectors(queries), reference=data["reference"])
        actual = train.predict(cross, params)
        for name in ("initial", "pred"):
            np.testing.assert_array_equal(actual[name], predicted[name])
        for name in ("scores", "pairs", "heads"):
            np.testing.assert_allclose(actual[name], predicted[name], atol=1e-5)

    def test_strict_jsonl_and_private_output(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "source.jsonl"
            path.write_text(
                '{"subject":"private-content","opening":"ok","replies":"bad"}\n', encoding="utf8"
            )
            with self.assertRaisesRegex(ValueError, "line 1") as raised:
                dataset(path, "license", training=False)
            self.assertNotIn("private-content", str(raised.exception))
            example = dict(subject="x", key="unique", messages=[dict(opening="a")])
            with self.assertRaisesRegex(ValueError, "duplicate"):
                dataset([example, example], "platform", training=False)

    def test_reference_is_order_sensitive_and_platform_independent(self):
        self.assertEqual(
            digest(np.array([5, 6], dtype=">i4")), digest(np.array([5, 6], dtype="<i8"))
        )
        self.assertNotEqual(digest([1, 2]), digest([2, 1]))
        self.assertNotEqual(digest([1, 2]), digest([1], [2]))

    def test_semantic_batch_boundaries_and_order(self):
        encoder = object.__new__(platform_encoding.Encoder)
        encoder.model = None
        texts = [str(i) for i in range(68)] + ["1", "4"]

        def echo(batch, model, questions):
            return np.array([[int(t)] for t in batch])

        with patch.object(platform_encoding.prompts, "encode", side_effect=echo) as mock:
            languages, questions = encoder.semantic(texts)
            self.assertEqual([len(v.args[0]) for v in mock.call_args_list], [30, 30, 8, 60, 8])
            np.testing.assert_array_equal(languages[:, 0], np.array(texts, int))
            np.testing.assert_array_equal(languages, questions)
