"""Device choice cannot change a workflow, bypass bundle checks or trigger network calls."""

import os
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from evals.classification import compose, runtime
from evals.classification.common.encoding import LocalE5


class RuntimeTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, F94_DEVICE="auto"))
        self.torch = Mock()
        self.enterContext(patch.dict(sys.modules, torch=self.torch))
        self.torch.cuda.is_available.return_value = True
        self.torch.cuda.get_device_name.return_value = "test-card"
        self.enterContext(patch.object(runtime, "FALLBACK", set()))
        runtime.preferred_device.cache_clear()
        self.addCleanup(runtime.preferred_device.cache_clear)

    def test_default_probes_once_and_uses_same_precision(self):
        for task in ("platform", "license", "gliner"):
            self.assertEqual(runtime.device_for(task), "cuda")
        self.torch.zeros.assert_called_once_with(1, device="cuda")
        self.assertEqual(os.environ["LAYA_CUDA_AMP"], "fp32")
        self.assertEqual(self.torch.backends.fp32_precision, "ieee")

    def test_no_cuda_driver(self):
        self.torch.cuda.is_available.return_value = False
        self.assertEqual(runtime.preferred_device(), "cpu")
        self.torch.zeros.assert_not_called()

    def test_driver_visible_but_incompatible(self):
        self.torch.zeros.side_effect = RuntimeError("no CUDA kernel")
        self.assertEqual(runtime.preferred_device(), "cpu")

    def test_cpu_override(self):
        os.environ["F94_DEVICE"] = "cpu"
        self.assertEqual(runtime.preferred_device(), "cpu")
        self.torch.cuda.is_available.assert_not_called()

    def test_one_model_can_fall_back_without_affecting_the_other(self):
        body = {"input": {"opening": "sample"}, "version": "b" * 64}
        with (
            patch.object(runtime, "parameters", return_value={}),
            patch.object(
                runtime,
                "platform",
                side_effect=[RuntimeError("CUDA out of memory"), {"code": "demo"}],
            ) as predict,
        ):
            self.assertEqual(runtime.predict("platform", body), {"code": "demo"})
            self.assertEqual(predict.call_count, 2)
            self.assertEqual(predict.call_args_list[0], predict.call_args_list[1])
            self.assertEqual(runtime.device_for("platform"), "cpu")
            self.assertEqual(runtime.device_for("license"), "cuda")

    def test_initial_scores_are_opt_in_for_independent_evaluations(self):
        body = {"version": "a" * 64, "input": {}, "registered": True}
        with (
            patch.object(runtime, "parameters", return_value={}),
            patch.object(
                runtime,
                "platform",
                side_effect=lambda *_: {"code": "demo", "first_scores": {"demo": 1}},
            ),
        ):
            self.assertEqual(runtime.predict("platform", body), {"code": "demo"})
            result = runtime.predict("platform", {**body, "include_first_scores": True})
            self.assertEqual(result["first_scores"], {"demo": 1})

    def test_bad_bundle_does_not_fall_back(self):
        with self.assertRaisesRegex(ValueError, "invalid version"):
            runtime.predict("license", {"input": {}, "version": "invalid"})
        self.assertEqual(runtime.device_for("license"), "cuda")

    def _sessions(self):
        ort = Mock()
        self.enterContext(patch.dict(sys.modules, onnxruntime=ort, tokenizers=Mock()))
        original = self.enterContext(patch("evals.classification.common.encoding.verify"))
        derived = self.enterContext(patch("evals.classification.common.encoding.verify_cuda"))
        cuda, cpu = "CUDAExecutionProvider", "CPUExecutionProvider"
        ort.get_available_providers.return_value = [cuda, cpu]
        reference, accelerated = Mock(), Mock()
        for session, provider in ((reference, cpu), (accelerated, cuda)):
            session.get_providers.return_value = [provider]
            session.get_inputs.return_value = []
            session.run.return_value = [[[1.0, 2.0]]]
        group = Mock(ep_name=cuda)
        group.get_nodes.return_value = [SimpleNamespace(op_type="MatMul")] * 96
        accelerated.get_provider_graph_assignment_info.return_value = [group]
        ort.InferenceSession.side_effect = [reference, accelerated]
        return ort, reference, accelerated, original, derived

    def test_cpu_runs_use_only_the_frozen_graph(self):
        for requested in ("cpu", "cuda"):
            with self.subTest(requested=requested):
                ort, cpu, _, original, derived = self._sessions()
                if requested == "cuda":
                    ort.get_available_providers.return_value = ["CPUExecutionProvider"]
                self.assertIs(LocalE5(runtime.MODELS, device=requested).session, cpu)
                original.assert_called_once()
                derived.assert_not_called()
                ort.InferenceSession.assert_called_once()
                call = ort.InferenceSession.call_args
                self.assertEqual(call.kwargs["providers"], ["CPUExecutionProvider"])
                self.assertTrue(call.args[0].endswith("model_qint8_avx512_vnni.onnx"))

    def test_cuda_requires_exact_products_and_matching_short_and_long_inputs(self):
        ort, cpu, gpu, original, derived = self._sessions()
        self.assertIs(LocalE5(runtime.MODELS, device="cuda").session, gpu)
        original.assert_called_once()
        derived.assert_called_once()
        setup = ort.InferenceSession.call_args
        self.assertTrue(setup.args[0].endswith("model_cuda.onnx"))
        self.assertEqual(setup.kwargs["providers"][0][1]["use_tf32"], "0")
        gpu.disable_fallback.assert_called_once()
        for session in (cpu, gpu):
            self.assertEqual(
                [call.args[1]["input_ids"].shape for call in session.run.call_args_list],
                [(1, 13), (1, 384)],
            )

    def test_cuda_refuses_a_bad_graph_partial_placement_or_numerical_drift(self):
        for reason in ("digest", "unsupported", "placement", "rounding"):
            with self.subTest(reason=reason):
                ort, cpu, gpu, _, derived = self._sessions()
                if reason == "digest":
                    derived.side_effect = ValueError("bad checksum")
                elif reason == "unsupported":
                    ort.InferenceSession.side_effect = [
                        cpu,
                        RuntimeError("CUDA unavailable"),
                    ]
                elif reason == "placement":
                    gpu.get_provider_graph_assignment_info.return_value[
                        0
                    ].ep_name = "CPUExecutionProvider"
                else:
                    gpu.run.side_effect = [cpu.run.return_value, [[[1.0, 2.0000001]]]]
                with self.assertLogs("evals.classification.common.encoding", level="WARNING"):
                    self.assertIs(LocalE5(runtime.MODELS, device="cuda").session, cpu)

    def test_compose_probes_docker_access_before_reserving_gpu(self):
        for code, output, result in [
            (0, b"GPU", "cuda"),
            (1, b"", "cpu"),
            (0, b"", "cpu"),
        ]:
            with patch.object(
                compose.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=code, stdout=output),
            ):
                self.assertEqual(compose.docker_device(), result)
