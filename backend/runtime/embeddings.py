from __future__ import annotations

import hashlib
import math
import re

import httpx

from backend.core.config import get_settings

DIM = 256


def embed_text_local(text: str, dim: int = DIM) -> list[float]:
    """Deterministic local embedding via hashed character/word n-grams."""
    vec = [0.0] * dim
    blob = (text or "").lower()
    tokens = re.findall(r"[\w\u4e00-\u9fff]{2,}", blob)
    grams = list(tokens)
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
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def embed_text(text: str, dim: int = DIM) -> list[float]:
    settings = get_settings()
    if settings.embedding_provider != "openai_compatible":
        return embed_text_local(text, dim=dim)
    base = (settings.embedding_base_url or "").rstrip("/")
    if not base:
        return embed_text_local(text, dim=dim)
    try:
        headers = {"Content-Type": "application/json"}
        if settings.embedding_api_key:
            headers["Authorization"] = f"Bearer {settings.embedding_api_key}"
        with httpx.Client(timeout=30) as client:
            resp = client.post(
                f"{base}/embeddings",
                headers=headers,
                json={"model": settings.embedding_model, "input": text or ""},
            )
            resp.raise_for_status()
            data = resp.json()
            emb = data["data"][0]["embedding"]
            return [float(x) for x in emb]
    except Exception:  # noqa: BLE001
        return embed_text_local(text, dim=dim)


def cosine(a: list[float], b: list[float]) -> float:
    n = min(len(a), len(b))
    if n == 0:
        return 0.0
    return sum(a[i] * b[i] for i in range(n))
