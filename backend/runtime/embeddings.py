from __future__ import annotations

import hashlib
import math
import re


DIM = 256


def embed_text(text: str, dim: int = DIM) -> list[float]:
    """Deterministic local embedding via hashed character/word n-grams (no external model)."""
    vec = [0.0] * dim
    blob = (text or "").lower()
    tokens = re.findall(r"[\w\u4e00-\u9fff]{2,}", blob)
    grams = list(tokens)
    # char bigrams for CJK density
    compact = re.sub(r"\s+", "", blob)
    for i in range(max(0, len(compact) - 1)):
        grams.append(compact[i : i + 2])
    if not grams:
        return vec
    for g in grams:
        h = hashlib.sha256(g.encode("utf-8")).digest()
        idx = int.from_bytes(h[:4], "big") % dim
        sign = 1.0 if h[4] % 2 == 0 else -1.0
        vec[idx] += sign
    # L2 normalize
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    n = min(len(a), len(b))
    if n == 0:
        return 0.0
    return sum(a[i] * b[i] for i in range(n))
