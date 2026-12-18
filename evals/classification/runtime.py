"""Private, CPU-only inference. No mail is logged or written to disk."""

import hashlib
import json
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

    return Encoder(MODELS)


@lru_cache(maxsize=1)
def license_encoder():
    from .checkpoints import E5
    from .common.encoding import LocalE5

    return LocalE5(MODELS / E5)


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
    return AutoExtractor.from_pretrained(str(TRAINED / version), local_files_only=True)


def gliner(body):
    model = extractor(body["version"])
    schema = model.create_schema().classification(
        "email_category", body["labels"], multi_label=True, cls_threshold=0.0
    )
    result = model.extract(body["text"], schema, include_confidence=True)
    return {"scores": {v["label"]: float(v["confidence"]) for v in result["email_category"]}}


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
                if task == "gliner":
                    result = gliner(body)
                else:
                    predict = platform if task == "platform" else license_request
                    result = predict(body["input"], parameters(task, body["version"]))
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
    ThreadingHTTPServer(("0.0.0.0", 8090), Handler).serve_forever()
