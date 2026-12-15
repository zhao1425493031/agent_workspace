from backend.core.config import Settings
from backend.runtime import embeddings as emb
from backend.runtime.embeddings import cosine, embed_text, embed_text_detailed


def test_embed_deterministic(monkeypatch):
    settings = Settings(_env_file=None, embedding_provider="local")
    monkeypatch.setattr(emb, "get_settings", lambda: settings)
    a = embed_text("FastAPI 调研报告")
    b = embed_text("FastAPI 调研报告")
    assert a == b
    assert abs(sum(x * x for x in a) - 1.0) < 1e-6
    detailed = embed_text_detailed("FastAPI 调研报告")
    assert detailed.provider_used == "local"
    assert detailed.fallback is False


def test_cosine_similar(monkeypatch):
    settings = Settings(_env_file=None, embedding_provider="local")
    monkeypatch.setattr(emb, "get_settings", lambda: settings)
    a = embed_text("python web api fastapi")
    b = embed_text("fastapi python api web")
    c = embed_text("gardening tomatoes soil")
    assert cosine(a, b) > cosine(a, c)
