"""Versioned, private fitted parameters for the two offline classifiers.

Arrays and simple metadata only. No estimator objects, import hooks or pickle.
Even without raw messages the sparse reference vectors are private.
"""

import json
from hashlib import sha256
from pathlib import Path
from zipfile import BadZipFile

import numpy as np
from scipy import sparse

SCHEMA = 1


def _signature(task):
    root = Path(__file__).resolve().parents[1]
    files = [root / "checkpoints.json", root / task / "config.json"]
    if task == "platform":
        files.append(root / task / "synthetic.jsonl")
    h = sha256()
    for path in files:
        h.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return dict(task=task, schema=SCHEMA, settings=h.hexdigest())


def save(path, task, params):
    arrays = {}

    def encode(x):
        if isinstance(x, np.ndarray):
            if x.dtype.kind not in "fiub":
                raise TypeError("Expected numeric model arrays")
            key = f"a{len(arrays)}"
            arrays[key] = x
            return {"array": key}
        if sparse.issparse(x):
            v = x.tocsr()
            return {"csr": encode((v.data, v.indices, v.indptr, v.shape))}
        if isinstance(x, dict):
            return {"mapping": [[k, encode(v)] for k, v in x.items()]}
        if isinstance(x, tuple):
            return {"tuple": [encode(v) for v in x]}
        if isinstance(x, list):
            return [encode(v) for v in x]
        if isinstance(x, np.generic):
            return x.item()
        return x

    meta = dict(signature=_signature(task), params=encode(params))
    arrays["meta"] = np.frombuffer(json.dumps(meta, allow_nan=False).encode(), dtype=np.uint8)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        try:
            np.savez_compressed(stream, **arrays)
        except BaseException:
            stream.close()
            path.unlink(missing_ok=True)
            raise
    return dict(task=task, exported=True, schema=SCHEMA)


def load(path, task):
    def decode(x):
        if isinstance(x, list):
            return [decode(v) for v in x]
        if not isinstance(x, dict):
            return x
        if "array" in x:
            return arrays[x["array"]]
        if "csr" in x:
            data, indices, indptr, shape = decode(x["csr"])
            mat = sparse.csr_matrix((data, indices, indptr), shape=shape)
            mat.check_format(full_check=True)
            return mat
        if "tuple" in x:
            return tuple(decode(v) for v in x["tuple"])
        return {k: decode(v) for k, v in x["mapping"]}

    try:
        with np.load(path, allow_pickle=False) as arrays:
            meta = json.loads(arrays["meta"].tobytes())
            if meta["signature"] != _signature(task):
                raise ValueError("Bundle is for a different classifier, format or settings")
            return decode(meta["params"])
    except (KeyError, BadZipFile, TypeError, UnicodeError) as exc:
        raise ValueError("Invalid fitted model bundle") from exc
