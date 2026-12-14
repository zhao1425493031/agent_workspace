from __future__ import annotations

from typing import Any

from backend.core.config import get_settings
from backend.runtime.net_safety import assert_public_http_url

_playwright = None
_browser = None
_page = None


async def _ensure_page():
    global _playwright, _browser, _page
    settings = get_settings()
    if not settings.browser_enabled:
        raise RuntimeError("BROWSER_ENABLED=false")
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError(
            "未安装 playwright。请执行: pip install playwright && playwright install chromium"
        ) from exc
    if _page is not None:
        return _page
    _playwright = await async_playwright().start()
    _browser = await _playwright.chromium.launch(headless=True)
    _page = await _browser.new_page()
    return _page


async def browser_navigate(_task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    url = str(args.get("url") or "").strip()
    try:
        assert_public_http_url(url)
    except ValueError as exc:
        return False, str(exc)
    try:
        page = await _ensure_page()
        timeout = get_settings().browser_timeout_sec * 1000
        await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
        title = await page.title()
        return True, f"已打开：{title}\nURL={page.url}"
    except Exception as exc:  # noqa: BLE001
        return False, f"浏览器导航失败：{exc}"


async def browser_snapshot(_task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    max_chars = max(500, min(int(args.get("max_chars") or 8000), 30000))
    try:
        page = await _ensure_page()
        text = await page.inner_text("body")
        text = " ".join((text or "").split())
        return True, text[:max_chars] or "(空页面)"
    except Exception as exc:  # noqa: BLE001
        return False, f"浏览器快照失败：{exc}"


async def browser_click(_task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    selector = str(args.get("selector") or "").strip()
    if not selector:
        return False, "缺少 selector"
    try:
        page = await _ensure_page()
        await page.click(selector, timeout=get_settings().browser_timeout_sec * 1000)
        return True, f"已点击：{selector}"
    except Exception as exc:  # noqa: BLE001
        return False, f"点击失败：{exc}"


async def browser_type(_task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    selector = str(args.get("selector") or "").strip()
    text = str(args.get("text") or "")
    if not selector:
        return False, "缺少 selector"
    try:
        page = await _ensure_page()
        await page.fill(selector, text, timeout=get_settings().browser_timeout_sec * 1000)
        return True, f"已输入到 {selector}（{len(text)} chars）"
    except Exception as exc:  # noqa: BLE001
        return False, f"输入失败：{exc}"
