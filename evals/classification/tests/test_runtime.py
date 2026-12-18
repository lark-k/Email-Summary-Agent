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

    def test_bad_bundle_does_not_fall_back(self):
        with self.assertRaisesRegex(ValueError, "invalid version"):
            runtime.predict("license", {"input": {}, "version": "invalid"})
        self.assertEqual(runtime.device_for("license"), "cuda")

    def test_only_supported_providers_and_fixed_model(self):
        ort = Mock()
        cuda, cpu = "CUDAExecutionProvider", "CPUExecutionProvider"
        with (
            patch.dict(sys.modules, onnxruntime=ort, tokenizers=Mock()),
            patch("evals.classification.common.encoding.verify") as verify,
        ):
            for requested, available, selected in [
                ("cuda", [cuda, cpu], [(cuda, {"use_tf32": "0"})]),
                ("cuda", [cpu], [cpu]),
                ("cpu", [cuda, cpu], [cpu]),
            ]:
                ort.get_available_providers.return_value = available
                session = ort.InferenceSession.return_value
                session.get_providers.return_value = available
                session.get_inputs.return_value = []
                LocalE5(runtime.MODELS, device=requested)
                call = ort.InferenceSession.call_args
                self.assertEqual(call.kwargs["providers"], selected)
                self.assertTrue(call.args[0].endswith("model_qint8_avx512_vnni.onnx"))
            self.assertEqual(verify.call_count, 3)

    def test_split_quantized_graph_falls_back_without_changing_checkpoint(self):
        ort = Mock()
        ort.get_available_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        cpu = Mock()
        cpu.get_providers.return_value = ["CPUExecutionProvider"]
        cpu.get_inputs.return_value = []
        ort.InferenceSession.side_effect = [RuntimeError("unsupported integer nodes"), cpu]
        with (
            patch.dict(sys.modules, onnxruntime=ort, tokenizers=Mock()),
            patch("evals.classification.common.encoding.verify"),
        ):
            encoder = LocalE5(runtime.MODELS, device="cuda")
            self.assertEqual(encoder.provider, "CPUExecutionProvider")
            probe, retry = ort.InferenceSession.call_args_list
            self.assertEqual(probe.args, retry.args)
            probe.kwargs["sess_options"].add_session_config_entry.assert_called_once_with(
                "session.disable_cpu_ep_fallback", "1"
            )
            self.assertEqual(retry.kwargs["providers"], ["CPUExecutionProvider"])

    def test_compose_probes_docker_access_before_reserving_gpu(self):
        for code, output, result in [(0, b"GPU", "cuda"), (1, b"", "cpu"), (0, b"", "cpu")]:
            with patch.object(
                compose.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=code, stdout=output),
            ):
                self.assertEqual(compose.docker_device(), result)
