"""Versioned, private fitted parameters for the two offline classifiers.

Arrays and simple metadata only. No estimator objects, import hooks or pickle.
Even without raw messages the sparse reference vectors are private.
"""

import json
import math
import re
from hashlib import sha256
from pathlib import Path
from zipfile import BadZipFile, ZipFile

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


def save(path, task, params, *, training_digest=None):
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
    if training_digest is not None:
        meta["training_sha256"] = training_digest.hexdigest()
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


def _check_archive(path):
    """Bound expansion and verify numeric NPY shapes before allocating uploaded arrays."""
    with ZipFile(path) as archive:
        files = archive.infolist()
        if (
            len(files) > 512
            or len({item.filename for item in files}) != len(files)
            or sum(item.file_size for item in files) > 1024**3
            or archive.getinfo("meta.npy").file_size > 4 * 1024**2
        ):
            raise ValueError("Invalid bundle size")
        for item in files:
            if not re.fullmatch(r"(meta|a[0-9]+)\.npy", item.filename):
                raise ValueError("Unexpected bundle entry")
            with archive.open(item) as stream:
                if np.lib.format.read_magic(stream) != (1, 0):
                    raise ValueError("Unexpected array version")
                shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
                if (
                    dtype.kind not in "fiub"
                    or any(n < 0 for n in shape)
                    or math.prod(shape) * dtype.itemsize != item.file_size - stream.tell()
                    or (item.filename == "meta.npy" and dtype != np.dtype("uint8"))
                ):
                    raise ValueError("Invalid bundle array")


def inspect_upload(path, task):
    """Validate the native format, including CSR offsets and the pinned settings."""
    try:
        _check_archive(path)
        return load(path, task, inspect=True)
    except (BadZipFile, KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError("Invalid model upload") from exc


def _validate_fitted(fitted, task):
    if not isinstance(fitted, dict) or not isinstance(fitted.get("params"), dict):
        raise ValueError("Missing fitted parameters")
    params = fitted["params"]
    labels = params.get("labels")
    if not isinstance(labels, np.ndarray) or labels.ndim != 1 or labels.dtype.kind not in "iu":
        raise ValueError("Invalid fitted labels")
    reference = fitted.get("reference")
    if task == "platform":
        from ..platform.settings import ACTIVE, CFG

        prototypes = fitted.get("prototypes")
        valid = (
            isinstance(reference, tuple)
            and len(reference) == 3
            and isinstance(prototypes, np.ndarray)
            and prototypes.ndim == 2
            and prototypes.size > 0
            and np.array_equal(np.unique(labels), ACTIVE)
            and isinstance(params.get("calibrated"), list)
            and len(params["calibrated"]) == len(CFG["ensemble_seeds"])
        )
        mappings = ("base", "rival", "anchor", "requests")
    else:
        scale = params.get("scale")
        valid = (
            isinstance(reference, dict)
            and bool(reference)
            and np.array_equal(np.unique(labels), np.arange(5))
            and isinstance(scale, np.ndarray)
            and scale.shape == labels.shape
            and isinstance(params.get("vote"), tuple)
            and isinstance(params.get("pairs"), list)
        )
        mappings = ("main", "more", "context", "heads", "widths")
    if not valid or not all(isinstance(params.get(k), dict) and params[k] for k in mappings):
        raise ValueError("Incomplete fitted parameters")


def load(path, task, *, inspect=False):
    seen = {"meta"}

    def decode(x):
        if isinstance(x, list):
            return [decode(v) for v in x]
        if not isinstance(x, dict):
            return x
        if "array" in x:
            if x["array"] in seen:
                raise ValueError("Repeated bundle entry")
            seen.add(x["array"])
            array = arrays[x["array"]]
            if inspect and array.dtype.kind == "f" and not np.isfinite(array).all():
                raise ValueError("Invalid model weights")
            return array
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
            fitted = decode(meta["params"])
            if not inspect:
                return fitted
            if set(arrays.files) != seen:
                raise ValueError("Unexpected bundle entries")
            _validate_fitted(fitted, task)
            training = meta.get("training_sha256")
            if training is not None and not re.fullmatch("[a-f0-9]{64}", training):
                raise ValueError("Invalid training digest")
            return {**meta["signature"], "training_sha256": training}
    except (KeyError, BadZipFile, TypeError, UnicodeError) as exc:
        raise ValueError("Invalid fitted model bundle") from exc
