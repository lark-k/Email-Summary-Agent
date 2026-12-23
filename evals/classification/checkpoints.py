"""Explicit preparation of immutable CPU checkpoints. Inference never downloads files."""

import json
import logging
import shutil
from hashlib import file_digest
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

SPEC = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf8"))
E5 = "multilingual-e5-small"
LAYA = "laya-multilingual"
E5_CUDA = "model_cuda.onnx"


def verify(folder, model):
    for name, (size, sha) in SPEC[model]["files"].items():
        _check(folder / name, size, sha)


def verify_cuda(folder):
    """The optional build artifact is independent of the frozen CPU manifest."""
    _check(
        folder / E5_CUDA,
        181935158,
        "f7c8fb2fbbb787da0fe94dddb4c246cce971335c4ae23c04904c4fc5c7df1143",
    )


def _check(path, size, sha, *, name=None):
    if path.stat().st_size == size:
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() == sha:
                return
    raise ValueError(f"Checkpoint failed SHA-256 verification: {name or path.name}")


def _prepare_tokenizer(path):
    """Reproduce the exact local Laya tokenizer metadata from the pinned public artifact."""
    size, sha = SPEC[LAYA]["source_tokenizer_config"]
    if path.stat().st_size != size:
        return  # a previously prepared copy must already match the final hash
    _check(path, size, sha, name="upstream tokenizer_config.json")
    config = json.loads(path.read_text(encoding="utf8"))
    config["extra_special_tokens"] = {
        f"extra_{i}": token for i, token in enumerate(config["extra_special_tokens"])
    }
    # Match the experiment's serialized bytes on Windows, Linux and macOS.
    content = json.dumps(config, ensure_ascii=False, indent=2).replace("\n", "\r\n")
    path.write_bytes(content.encode("utf8"))


def _install(target, source, url, size, sha):
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        scratch = Path(tmp.name)
    try:
        with (
            source.open("rb") if source is not None else urlopen(url, timeout=180) as stream,
            scratch.open("wb") as dest,
        ):
            shutil.copyfileobj(stream, dest, length=1024 * 1024)
        if target.name == "tokenizer_config.json":
            _prepare_tokenizer(scratch)
        _check(scratch, size, sha, name=target.name)
        scratch.chmod(0o644)
        scratch.replace(target)
    finally:
        scratch.unlink(missing_ok=True)


def prepare(root, profile, *, download=False, source=None):
    """Verify existing files or install only missing files. Refuse to replace a different model."""
    selected = (E5,) if profile == "license" else (E5, LAYA)
    for model in selected:
        spec = SPEC[model]
        prefix = (
            f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/{spec['prefix']}"
        )
        for name, (size, sha) in spec["files"].items():
            relative = Path(model) / name
            path = root / relative
            if path.exists() or (not download and source is None):
                _check(path, size, sha)
                continue
            origin = source / relative if source is not None else None
            logging.getLogger(__name__).info("Preparing %s", relative)
            _install(path, origin, prefix + name, size, sha)
    return {"verified": list(selected)}
