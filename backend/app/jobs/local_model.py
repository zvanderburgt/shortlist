"""Opt-in pinned Model2Vec weights. Only data files, no repository code."""

import hashlib
import os
import tempfile
import time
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
        raise FileNotFoundError(
            f"Missing or invalid {target}. Run benchmark_screening.py --download first."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/minishlab/potion-base-2M/resolve/{REVISION}/{name}"
    deadline = time.monotonic() + 30
    with httpx.stream("GET", url, follow_redirects=True, timeout=10) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            if time.monotonic() > deadline:
                raise TimeoutError("Model download timed out")
            data.extend(chunk)
            if len(data) > 8_000_000:
                raise ValueError("oversized weights")
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("model checksum")
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        tmp = Path(directory) / name
        tmp.write_bytes(data)
        tmp.replace(target)
    return data


@lru_cache(maxsize=1)
def load(download):
    from tokenizers import Tokenizer

    weights = artifact("model.safetensors", download=download)
    # The pinned, checksum-verified file contains a single float32 embedding matrix.
    offset = 8 + int.from_bytes(weights[:8], "little")
    matrix = np.frombuffer(weights, dtype="<f4", offset=offset).reshape(29528, 64)
    return Tokenizer.from_str(artifact("tokenizer.json", download=download).decode()), matrix


@lru_cache(maxsize=8192)
def _vector(text, download):
    tokenizer, matrix = load(download)
    ids = [i for i in tokenizer.encode(text, add_special_tokens=False).ids if i != 1]
    return matrix[ids].mean(axis=0) if ids else np.zeros(64, dtype=np.float32)


def encode(texts, download=False):
    return [_vector(text, download) for text in texts]


def vectors(texts, download):
    matrix = np.asarray(encode(texts, download), dtype=np.float32)
    return matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)


def similarities(roles, items, *, rescue=True, download=False):
    if not roles:
        raise ValueError("No target roles")
    targets = vectors(list(roles), download)
    if not targets.any():
        raise ValueError("No target roles could be encoded.")
    weights = np.array(list(roles.values()))
    titles = list(dict.fromkeys(item.title for item in items))
    scores = (vectors(titles, download) @ targets.T) * weights
    best = dict(zip(titles, scores.argmax(axis=1), strict=True))
    similarity = dict(zip(titles, scores.max(axis=1), strict=True))
    semantic = np.array([similarity[item.title] for item in items])
    ambiguous = [i for i, item in enumerate(items) if rescue and semantic[i] < 0.5 and item.excerpt]
    for start in range(0, len(ambiguous), 64):
        batch = ambiguous[start : start + 64]
        evidence = vectors([items[i].excerpt for i in batch], download) @ targets.T * weights
        semantic[batch] = np.maximum(semantic[batch], evidence.max(axis=1))
    return best, similarity, semantic, len(ambiguous)
