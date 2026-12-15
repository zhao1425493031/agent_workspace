import pytest

from backend.core.config import Settings
from backend.runtime import conversation as conv
from backend.runtime.conversation import route_mode, route_mode_async


def test_heuristic_route_mode():
    assert route_mode("你好", "auto") == "chat"
    assert route_mode("制作一个网页", "auto") == "task"
    assert route_mode("如何制作一个网页？", "auto") == "chat"
    assert route_mode("帮我改仓库里的登录逻辑", "auto") == "task"
    assert route_mode("对本仓库做一次 code review", "auto") == "task"


@pytest.mark.asyncio
async def test_llm_route_falls_back_when_disabled(monkeypatch):
    settings = Settings(_env_file=None, intent_route_llm=False)
    from backend.core import config as cfg

    monkeypatch.setattr(cfg, "get_settings", lambda: settings)
    assert await route_mode_async("模糊需求请帮忙", "auto") in {"chat", "task"}


@pytest.mark.asyncio
async def test_llm_route_uses_classifier(monkeypatch):
    from backend.core import config as cfg

    settings = Settings(_env_file=None, intent_route_llm=True)
    monkeypatch.setattr(cfg, "get_settings", lambda: settings)

    async def fake_llm(text: str):
        return "task"

    monkeypatch.setattr(conv, "_llm_route_mode", fake_llm)
    assert await route_mode_async("帮我弄一下那个东西", "auto") == "task"
