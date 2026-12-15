from __future__ import annotations

import hashlib
import math
import re
import threading
from dataclasses import dataclass

import httpx

from backend.core.config import get_settings

DIM = 256

_lock = threading.Lock()
_last_error: str = ""
_last_provider_used: str = "local"
_last_fallback: bool = False


@dataclass(frozen=True)
class EmbedResult:
    embedding: list[float]
    provider_used: str
    fallback: bool
    error: str = ""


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


def _set_state(*, provider_used: str, fallback: bool, error: str = "") -> None:
    global _last_error, _last_provider_used, _last_fallback
    with _lock:
        _last_provider_used = provider_used
        _last_fallback = fallback
        if error:
            _last_error = error[:500]
        elif not fallback:
            _last_error = ""


def embed_text_detailed(
    text: str,
    *,
    dim: int = DIM,
    allow_fallback: bool = True,
) -> EmbedResult:
    """Embed text; optionally refuse silent local fallback (for reindex / probe)."""
    settings = get_settings()
    configured = settings.embedding_provider
    if configured != "openai_compatible":
        emb = embed_text_local(text, dim=dim)
        _set_state(provider_used="local", fallback=False)
        return EmbedResult(embedding=emb, provider_used="local", fallback=False)

    base = (settings.embedding_base_url or "").rstrip("/")
    if not base:
        msg = "EMBEDDING_BASE_URL 未配置"
        if not allow_fallback:
            _set_state(provider_used="local", fallback=True, error=msg)
            raise RuntimeError(msg)
        emb = embed_text_local(text, dim=dim)
        _set_state(provider_used="local", fallback=True, error=msg)
        return EmbedResult(embedding=emb, provider_used="local", fallback=True, error=msg)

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
            emb = [float(x) for x in data["data"][0]["embedding"]]
        _set_state(provider_used="openai_compatible", fallback=False)
        return EmbedResult(
            embedding=emb, provider_used="openai_compatible", fallback=False
        )
    except Exception as exc:  # noqa: BLE001
        msg = f"{type(exc).__name__}: {exc}"
        if not allow_fallback:
            _set_state(provider_used="local", fallback=True, error=msg)
            raise RuntimeError(msg) from exc
        emb = embed_text_local(text, dim=dim)
        _set_state(provider_used="local", fallback=True, error=msg)
        return EmbedResult(
            embedding=emb, provider_used="local", fallback=True, error=msg
        )


def embed_text(text: str, dim: int = DIM) -> list[float]:
    return embed_text_detailed(text, dim=dim, allow_fallback=True).embedding


def probe_embedding() -> dict:
    """Live probe of configured embedding backend (strict, no silent fallback)."""
    settings = get_settings()
    configured = settings.embedding_provider
    base_set = bool((settings.embedding_base_url or "").strip())
    out = {
        "configured_provider": configured,
        "model": settings.embedding_model if configured == "openai_compatible" else "local-hash",
        "base_url_set": base_set,
        "api_key_set": bool((settings.embedding_api_key or "").strip()),
        "ok": False,
        "provider_used": "",
        "dim": 0,
        "error": "",
        "hint": "",
    }
    if configured == "local":
        emb = embed_text_local("probe")
        out.update(ok=True, provider_used="local", dim=len(emb))
        out["hint"] = (
            "当前为本地 hash embedding，语义召回较弱。"
            "个人自用建议在 .env 设置 EMBEDDING_PROVIDER=openai_compatible "
            "并配置 EMBEDDING_BASE_URL / EMBEDDING_API_KEY，然后点击「重算向量」。"
        )
        return out
    try:
        result = embed_text_detailed("probe", allow_fallback=False)
        out.update(
            ok=True,
            provider_used=result.provider_used,
            dim=len(result.embedding),
            hint="真实 embedding 可用。切换模型或提供方后请重算已有记忆向量。",
        )
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)[:500]
        out["hint"] = (
            "真实 embedding 不可用，写入/检索会回退到本地 hash。"
            "请检查 EMBEDDING_BASE_URL、密钥与模型名。"
        )
    return out


def get_embedding_runtime_state() -> dict:
    with _lock:
        return {
            "last_provider_used": _last_provider_used,
            "last_fallback": _last_fallback,
            "last_error": _last_error,
        }


def cosine(a: list[float], b: list[float]) -> float:
    n = min(len(a), len(b))
    if n == 0:
        return 0.0
    return sum(a[i] * b[i] for i in range(n))
