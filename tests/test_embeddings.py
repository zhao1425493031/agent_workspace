from backend.runtime.embeddings import cosine, embed_text


def test_embed_deterministic():
    a = embed_text("FastAPI 调研报告")
    b = embed_text("FastAPI 调研报告")
    assert a == b
    assert abs(sum(x * x for x in a) - 1.0) < 1e-6


def test_cosine_similar():
    a = embed_text("python web api fastapi")
    b = embed_text("fastapi python api web")
    c = embed_text("gardening tomatoes soil")
    assert cosine(a, b) > cosine(a, c)
