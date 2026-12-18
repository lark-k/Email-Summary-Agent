"""Run Compose in the current project, probing NVIDIA access before container creation."""

import os
import subprocess
import sys


def docker_device():
    # A host driver alone is insufficient. Docker rejects a missing GPU reservation
    # before Python can start, so probe with the already required local base image.
    image = os.environ.get("F94_BASE_IMAGE", "f94-cpu:20261217")
    try:
        result = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--pull=never",
                "--network=none",
                "--gpus=all",
                "--entrypoint=nvidia-smi",
                image,
                "--query-gpu=name",
                "--format=csv,noheader",
            ],
            capture_output=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        return "cpu"
    if result.returncode == 0 and result.stdout.strip():
        return "cuda"
    return "cpu"


def main():
    device = os.environ.get("F94_DOCKER_DEVICE") or docker_device()
    if device not in {"cuda", "cpu"}:
        raise SystemExit("F94_DOCKER_DEVICE must be cuda or cpu")
    print(f"Local classification container: {device}", file=sys.stderr)
    return subprocess.call(
        ["docker", "compose", *sys.argv[1:]],
        env={**os.environ, "F94_DOCKER_DEVICE": device},
    )


if __name__ == "__main__":
    raise SystemExit(main())
