from backend.services.pack_deps import check_pack_dependencies, check_local_pack_dir
from backend.services.pack_service import packs_root


def test_video_gen_requires_env(monkeypatch):
    monkeypatch.delenv("VIDEO_GEN_BASE_URL", raising=False)
    monkeypatch.delenv("VIDEO_GEN_API_KEY", raising=False)
    result = check_pack_dependencies(
        {
            "id": "video-gen",
            "tools": ["video_generate"],
            "policies": {"requires_env": ["VIDEO_GEN_BASE_URL", "VIDEO_GEN_API_KEY"]},
        }
    )
    assert result["ok"] is False
    assert "VIDEO_GEN_BASE_URL" in result["missing_env"] or "VIDEO_GEN_API_KEY" in result[
        "missing_env"
    ]


def test_local_packs_diagnose():
    root = packs_root()
    web = root / "web-ship"
    if web.is_dir():
        out = check_local_pack_dir(web)
        assert out["pack_id"] == "web-ship"
        assert "ok" in out
