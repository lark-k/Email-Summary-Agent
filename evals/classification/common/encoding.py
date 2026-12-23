"""Quantized E5. Share one local session across document views."""

import logging
from threading import Lock

import numpy as np
from sklearn.preprocessing import normalize

from ..checkpoints import E5, E5_CUDA, verify, verify_cuda

_SESSION_LOCK = Lock()
_CPU = "CPUExecutionProvider"
_CUDA = "CUDAExecutionProvider"


def _cuda_session(ort, checkpoint, reference):
    verify_cuda(checkpoint)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    # Only replace the integer products. In particular, moving LayerNorm, GELU
    # or Softmax across devices can change the next dynamic quantization bin.
    options.add_session_config_entry("session.name_based_layer_assignment", "cpu(/);gpu(e5_cuda_)")
    options.add_session_config_entry("session.record_ep_graph_assignment_info", "1")
    options.log_severity_level = 3
    session = ort.InferenceSession(
        str(checkpoint / E5_CUDA),
        sess_options=options,
        providers=[
            (_CUDA, {"use_tf32": "0", "arena_extend_strategy": "kSameAsRequested"}),
            _CPU,
        ],
    )
    session.disable_fallback()
    assigned = session.get_provider_graph_assignment_info()
    products = [
        group.ep_name
        for group in assigned
        for node in group.get_nodes()
        if node.op_type == "MatMul"
    ]
    if products != [_CUDA] * 96:
        raise RuntimeError("E5 CUDA matrix placement failed")
    # Validate the actual provider and driver before serving either workflow.
    # Synthetic token IDs only, in the same unpadded format as real requests.
    for length in (13, 384):
        ids = np.arange(length, dtype=np.int64)[None, :] * 137 + 4
        feed = {
            "input_ids": ids,
            "attention_mask": np.ones_like(ids),
            "token_type_ids": np.zeros_like(ids),
        }
        if not np.array_equal(reference.run(None, feed)[0], session.run(None, feed)[0]):
            raise ArithmeticError("E5 CUDA parity check failed")
    return session


def _open_session(ort, checkpoint, device):
    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    original = ort.InferenceSession(
        str(checkpoint / "model_qint8_avx512_vnni.onnx"),
        sess_options=options,
        providers=[_CPU],
    )
    if device == "cuda" and _CUDA in ort.get_available_providers():
        try:
            return _cuda_session(ort, checkpoint, original)
        except Exception as error:
            logging.getLogger(__name__).warning(
                "E5 CUDA unavailable or failed verification (%s), using original CPU graph",
                type(error).__name__,
            )
    return original


class LocalE5:
    def __init__(self, checkpoint, *, device="cpu"):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        verify(checkpoint, E5)
        ort.disable_telemetry_events()
        self.tokenizer = Tokenizer.from_file(str(checkpoint / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=384)
        # Both workflows can start concurrently and load the same provider library.
        with _SESSION_LOCK:
            self.session = _open_session(ort, checkpoint, device)
        self.provider = self.session.get_providers()[0]
        self.names = {entry.name for entry in self.session.get_inputs()}

    def _encode(self, pairs):
        vectors = []
        for i, (subject, text) in enumerate(pairs):
            if i % 250 == 0:
                logging.getLogger(__name__).info("E5: %d/%d distinct documents", i, len(pairs))
            tokens = self.tokenizer.encode(f"query: {subject}\n{text}")
            fields = {
                "input_ids": tokens.ids,
                "attention_mask": tokens.attention_mask,
                "token_type_ids": tokens.type_ids,
            }
            feed = {k: np.array([fields[k]], dtype=np.int64) for k in self.names}
            # Each document is unpadded and runs independently of other split members.
            vectors.append(self.session.run(None, feed)[0][0].mean(axis=0))
        return normalize(np.asarray(vectors))

    def embed(self, pairs):

        unique = sorted({p for p in pairs if any(p)})
        if not unique:
            return np.zeros((len(pairs), 384), dtype="f")
        values = self._encode(unique)
        lookup = dict(zip(unique, values, strict=True))
        empty = np.zeros(values.shape[1], dtype="f")
        return np.stack([lookup.get(k, empty) for k in pairs])
