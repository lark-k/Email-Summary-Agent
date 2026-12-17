"""Quantized E5. One local CPU session per batch, shared across document views."""

import logging

import numpy as np
from sklearn.preprocessing import normalize

from ..checkpoints import E5, verify


class LocalE5:
    def __init__(self, checkpoint):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        verify(checkpoint, E5)
        ort.disable_telemetry_events()
        self.tokenizer = Tokenizer.from_file(str(checkpoint / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=384)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        self.session = ort.InferenceSession(
            str(checkpoint / "model_qint8_avx512_vnni.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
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
