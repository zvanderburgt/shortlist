"""Opt-in pinned Model2Vec weights. Only data files, no repository code."""

import hashlib
import os
import tempfile
from functools import lru_cache
from pathlib import Path

import httpx
import numpy as np

REVISION = "389b9f64be5aa4ae7a6bc6fe95ef20ce485ae5da"
MODEL = "minishlab/potion-base-2M@" + REVISION
FILES = {
    "model.safetensors": "f95ffde02ad06f63ae38eb9d400038cd5ccaf8411ec3cb650c6025113f96cbb8",
    "tokenizer.json": "e67e803f624fb4d67dea1c730d06e1067e1b14d830e2c2202569e3ef0f70bb50",
}


def artifact(name, *, download=False):
    target = Path(os.getenv("MATCH_MODEL_DIR", str(Path.home() / ".shortlist/models"))) / name
    expected = FILES[name]
    if target.is_file():
        data = target.read_bytes()
        if hashlib.sha256(data).hexdigest() == expected:
            return data
    if not download:
        raise SystemExit(
            f"Missing or invalid {target}. Run benchmark_screening.py --download first."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/minishlab/potion-base-2M/resolve/{REVISION}/{name}"
    with httpx.stream("GET", url, follow_redirects=True, timeout=10) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > 8_000_000:
                raise ValueError("oversized weights")
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("model checksum")
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name, target)
    return data


@lru_cache(maxsize=1)
def load():
    from tokenizers import Tokenizer

    weights = artifact("model.safetensors")
    # The pinned, checksum-verified file contains a single float32 embedding matrix.
    offset = 8 + int.from_bytes(weights[:8], "little")
    matrix = np.frombuffer(weights, dtype="<f4", offset=offset).reshape(29528, 64)
    return Tokenizer.from_str(artifact("tokenizer.json").decode()), matrix


def encode(texts):
    tokenizer, matrix = load()
    vectors = []
    for text in texts:
        ids = [i for i in tokenizer.encode(text, add_special_tokens=False).ids if i != 1]
        vectors.append(matrix[ids].mean(axis=0) if ids else np.zeros(64, dtype=np.float32))
    return vectors
