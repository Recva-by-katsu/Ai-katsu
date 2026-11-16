"""Deterministic local embeddings (no external calls, CPU-only).

Production deployments may swap in a transformer/ONNX encoder by replacing
``embed_texts`` (keeping the same dimension), but the default hashing encoder is
deliberately dependency-free so RAG works on a 4 vCPU / 8 GB VPS without a
second resident model competing with local generation.

The encoder is a hashed bag-of-features model:

* word unigrams, word bigrams and character 4-grams
* sublinear term-frequency weighting
* two signed hash projections per feature (reduces collision bias)
* L2 normalisation so cosine similarity is a plain dot product

This is a classic "hashing vectoriser" and gives solid lexical-semantic overlap
for documentation Q&A, including partial word matches via character n-grams.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter

from ..config import get_settings

settings = get_settings()

_WORD_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def _features(text: str) -> Counter:
    tokens = _tokenize(text)
    feats: Counter = Counter()
    if not tokens:
        return feats

    for tok in tokens:
        feats[("w", tok)] += 1
    for a, b in zip(tokens, tokens[1:]):
        feats[("b", f"{a}_{b}")] += 1

    # Character 4-grams across the joined text capture morphology/typos.
    joined = " ".join(tokens)
    if len(joined) >= 4:
        for i in range(len(joined) - 3):
            gram = joined[i:i + 4]
            if " " in gram:
                continue
            feats[("c", gram)] += 1
    return feats


def _hash(key: str, salt: int, dim: int) -> tuple[int, float]:
    digest = hashlib.blake2b(f"{salt}:{key}".encode(), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    idx = value % dim
    sign = 1.0 if (value // dim) % 2 == 0 else -1.0
    return idx, sign


def hash_embed(text: str, dim: int | None = None) -> list[float]:
    dim = dim or settings.embedding_dim
    vec = [0.0] * dim
    feats = _features(text)
    if not feats:
        return vec

    for (kind, value), count in feats.items():
        weight = 1.0 + math.log(count)
        key = f"{kind}:{value}"
        for salt in (0, 1):
            idx, sign = _hash(key, salt, dim)
            vec[idx] += sign * weight

    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return vec
    return [v / norm for v in vec]


def embed_texts(texts: list[str]) -> list[list[float]]:
    return [hash_embed(t) for t in texts]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)
