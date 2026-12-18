"""Local-only E5 and Laya feature extraction. Neither checkpoint is embedded in the source."""

import logging
import os

import numpy as np

from ..checkpoints import E5, LAYA, verify
from ..common.encoding import LocalE5
from . import prompts


class Encoder:
    def __init__(self, models, *, device="cpu"):
        self.e5 = LocalE5(models / E5, device=device)
        model_dir = models / LAYA
        verify(model_dir, LAYA)
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        import laya
        import torch

        torch.set_num_threads(4)
        self.model = laya.load(str(model_dir.resolve()), device=device, vegaml=False)

    def embed(self, pairs):
        return self.e5.embed(pairs)

    def semantic(self, texts, *, follow=False):
        # Preserve the two original batch boundaries and stable order among equal-length inputs.
        unique = list(dict.fromkeys(texts))
        order = sorted(unique, key=len)

        def run(questions, limit):
            lookup = {}
            for j in range(0, len(order), limit):
                batch = order[j : j + limit]
                if j % 300 == 0 or j + limit >= len(order):
                    phase = "language" if questions is prompts.PROMPT else "questions"
                    logging.getLogger(__name__).info("Laya %s: %d/%d", phase, j, len(order))
                values = prompts.encode(batch, self.model, questions)
                lookup.update(zip(batch, values, strict=True))
            return np.stack([lookup[v] for v in texts])

        return run(prompts.PROMPT, 60 if follow else 30), run(prompts.QUESTIONS, 60)
