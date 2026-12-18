"""Private local inference. No mail is logged or written to disk."""

import hashlib
import json
import os
import re
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

from .common import bundle
from .common.data import dataset

MODELS = Path("/opt/models")
TRAINED = Path("/trained")
LOCKS = {name: Lock() for name in ("license", "platform", "gliner")}
FALLBACK = set()


@lru_cache(maxsize=1)
def preferred_device():
    """Only the live runtime selects hardware. Offline reference runs stay reproducible."""
    import torch

    if os.environ.get("F94_DEVICE", "auto") == "cpu":
        print("inference device=cpu reason=explicit", flush=True)
        return "cpu"
    try:
        if torch.cuda.is_available():
            # An enumerated GPU may still lack a usable driver or a compatible kernel.
            torch.zeros(1, device="cuda").add_(1).item()
            torch.backends.fp32_precision = "ieee"
            os.environ["LAYA_CUDA_AMP"] = "fp32"
            print("inference device=cuda", torch.cuda.get_device_name(), flush=True)
            return "cuda"
    except (OSError, RuntimeError) as error:
        print("CUDA probe failed", type(error).__name__, flush=True)
    print("inference device=cpu reason=cuda_unavailable", flush=True)
    return "cpu"


def device_for(task):
    return "cpu" if task in FALLBACK else preferred_device()


@lru_cache(maxsize=2)
def parameters(task, digest):
    if not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("invalid version")
    path = TRAINED / f"{digest}.npz"
    if not path.exists():
        path = TRAINED / f"{task}.npz"
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("bundle mismatch")
    return bundle.load(path, task)


@lru_cache(maxsize=1)
def platform_encoder():
    from .platform.encoding import Encoder

    encoder = Encoder(MODELS, device=device_for("platform"))
    print("platform", "laya", encoder.model.device, "e5", encoder.e5.provider, flush=True)
    return encoder


@lru_cache(maxsize=1)
def license_encoder():
    from .checkpoints import E5
    from .common.encoding import LocalE5

    encoder = LocalE5(MODELS / E5, device=device_for("license"))
    print("license", "e5", encoder.provider, flush=True)
    return encoder


def platform(doc, fitted):
    from .platform.admission import audit_hash
    from .platform.run import score_prefixes
    from .platform.settings import CODES

    rows, (keys, _) = dataset([doc], "platform", training=False)
    seq, result = score_prefixes(fitted, rows, keys, platform_encoder())
    prefix = "b_" if len(seq["row"]) else "a_"
    return {
        "code": CODES[result["code"][0]],
        "scores": dict(zip(CODES[:12], seq[prefix + "p"][-1].tolist(), strict=True)),
        "fit": float(seq[prefix + "f"][-1]),
        "automatic": bool(result["auto"][0]),
        "low_match": bool(seq[prefix + "low"][-1]),
        "sample": audit_hash(keys[0]),
        "first": CODES[seq["a_code"][0]],
        "updates": result["events"]["reason"].tolist(),
    }


def license_request(doc, fitted):
    from .license import encoding, features, routing, train
    from .license.settings import CFG

    rows, _ = dataset([doc], "license", training=False)
    vectors = encoding.encode(rows, license_encoder())
    data = features.build(rows, vectors, reference=fitted["reference"])
    result = train.predict(data, fitted["params"])
    labels = CFG["labels"]
    return {
        "code": labels[result["pred"][0]],
        "initial": labels[result["initial"][0]],
        "scores": dict(zip(labels, result["scores"][0].tolist(), strict=True)),
        "pairs": dict(zip(("renew", "trial"), result["pairs"][0].tolist(), strict=True)),
        "specialists": dict(zip(routing.HEADS, result["heads"][0].tolist(), strict=True)),
    }


@lru_cache(maxsize=1)
def extractor(version):
    from gliner2 import AutoExtractor

    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", version):
        raise ValueError("invalid checkpoint")
    return AutoExtractor.from_pretrained(str(TRAINED / version), local_files_only=True).to(
        device_for("gliner")
    )


def gliner(body):
    model = extractor(body["version"])
    schema = model.create_schema().classification(
        "email_category", body["labels"], multi_label=True, cls_threshold=0.0
    )
    result = model.extract(body["text"], schema, include_confidence=True)
    return {"scores": {v["label"]: float(v["confidence"]) for v in result["email_category"]}}


def predict(task, body):
    """Retry a device failure once on the same model. Never switch labels or checkpoints."""

    def run():
        if task == "gliner":
            return gliner(body)
        inference = platform if task == "platform" else license_request
        return inference(body["input"], parameters(task, body["version"]))

    try:
        return run()
    except Exception as error:
        is_device_error = any(
            name in str(error).lower() for name in ("cuda", "cudnn", "cublas", "cufft")
        )
        if device_for(task) != "cuda" or not is_device_error:
            raise
        print("inference fallback", task, "cpu", type(error).__name__, flush=True)
        FALLBACK.add(task)
        {"platform": platform_encoder, "license": license_encoder, "gliner": extractor}[
            task
        ].cache_clear()
    return run()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        task = self.path.removeprefix("/")
        if task not in LOCKS:
            self.send_error(404)
            return
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 8 * 1024 * 1024:
                self.send_error(413)
                return
            body = json.loads(self.rfile.read(length))
            # Bound peak memory, while allowing both independent models to work at once.
            with LOCKS[task]:
                result = predict(task, body)
            payload = json.dumps(dict(**result, version=body["version"]), allow_nan=False).encode()
        except Exception as error:
            print("inference failed", task, type(error).__name__, flush=True)
            self.send_error(503)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    preferred_device()
    ThreadingHTTPServer(("0.0.0.0", 8090), Handler).serve_forever()
