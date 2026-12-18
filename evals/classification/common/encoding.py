"""Quantized E5. Share one local session across document views."""

import logging
from threading import Lock

import numpy as np
from sklearn.preprocessing import normalize

from ..checkpoints import E5, verify

_SESSION_LOCK = Lock()


def _open_session(ort, path, device):
    # The frozen INT8 graph must run on one provider. Splitting it across CPU
    # and CUDA changes quantization results and adds hundreds of device copies.
    if device == "cuda" and "CUDAExecutionProvider" in ort.get_available_providers():
        probe = ort.SessionOptions()
        probe.intra_op_num_threads = 3
        probe.add_session_config_entry("session.disable_cpu_ep_fallback", "1")
        probe.log_severity_level = 4  # An unsupported graph is an expected probe result.
        try:
            return ort.InferenceSession(
                path, sess_options=probe, providers=[("CUDAExecutionProvider", {"use_tf32": "0"})]
            )
        except Exception as error:
            logging.getLogger(__name__).warning(
                "E5 full CUDA graph unavailable (%s), using CPU", type(error).__name__
            )
    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    return ort.InferenceSession(path, sess_options=options, providers=["CPUExecutionProvider"])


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
            self.session = _open_session(
                ort, str(checkpoint / "model_qint8_avx512_vnni.onnx"), device
            )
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
