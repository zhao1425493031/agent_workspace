"""User message attachments: resolve local uploads into LLM-ready content."""
from __future__ import annotations

import base64
import json
import mimetypes
from pathlib import Path
from typing import Any

from backend.core.config import get_settings

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
TEXT_SUFFIXES = {
    ".txt",
    ".md",
    ".markdown",
    ".json",
    ".csv",
    ".tsv",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".html",
    ".htm",
    ".css",
    ".yaml",
    ".yml",
    ".xml",
    ".log",
    ".ini",
    ".toml",
    ".env",
    ".sql",
    ".sh",
    ".bat",
    ".ps1",
    ".rs",
    ".go",
    ".java",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".rb",
    ".php",
    ".r",
    ".swift",
    ".kt",
    ".scala",
    ".vue",
    ".svelte",
}


def uploads_root() -> Path:
    return Path(get_settings().workspace_sandbox_dir) / "_uploads"


def parse_attachments(raw: str | None) -> list[dict[str, Any]]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict):
            out.append(item)
        elif isinstance(item, str) and item.strip():
            out.append({"kind": "image", "url": item.strip()})
    return out


def attachments_from_payload(
    image_urls: list[str] | None = None,
    files: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for url in (image_urls or [])[:5]:
        if isinstance(url, str) and url.strip():
            items.append({"kind": "image", "url": url.strip()})
    for item in (files or [])[:5]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "file").strip() or "file"
        text = str(item.get("text") or "")
        path = str(item.get("path") or item.get("url") or "").strip()
        kind = str(item.get("kind") or ("text" if text else "file"))
        entry: dict[str, Any] = {"kind": kind, "name": name[:200]}
        if text:
            entry["text"] = text[:200_000]
        if path:
            entry["url"] = path
        items.append(entry)
    return items[:8]


def resolve_image_url(url: str) -> str:
    """Turn workspace upload paths into data URLs the model provider can read."""
    value = (url or "").strip()
    if not value:
        return ""
    if value.startswith("data:"):
        return value
    name = ""
    if "/api/uploads/files/" in value:
        name = value.rsplit("/", 1)[-1]
    elif value.startswith("file:") or "://" in value:
        return value
    else:
        # Bare filename stored in older payloads.
        candidate = Path(value).name
        if (uploads_root() / candidate).is_file():
            name = candidate
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        return value
    path = uploads_root() / name
    if not path.is_file():
        return value
    data = path.read_bytes()
    if len(data) > 8 * 1024 * 1024:
        return value
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def build_user_content(
    text: str,
    attachments: list[dict[str, Any]] | None = None,
    *,
    extra_image_urls: list[str] | None = None,
) -> str | list[dict[str, Any]]:
    """Build OpenAI-style multimodal user content from text + attachments.

    Image URLs stay as workspace paths until ``prepare_messages_for_llm``.
    """
    attachments = list(attachments or [])
    for url in extra_image_urls or []:
        if isinstance(url, str) and url.strip():
            attachments.append({"kind": "image", "url": url.strip()})

    images: list[str] = []
    file_blocks: list[str] = []
    for item in attachments:
        kind = str(item.get("kind") or "").lower()
        url = str(item.get("url") or "").strip()
        if kind == "image" or (url and not item.get("text") and kind in {"", "image"}):
            if url:
                images.append(url)
            continue
        name = str(item.get("name") or "附件")
        body = str(item.get("text") or "").strip()
        if body:
            file_blocks.append(f"【附件：{name}】\n{body}")
        elif url:
            file_blocks.append(f"【附件：{name}】已上传到工作区：{url}")
        else:
            file_blocks.append(f"【附件：{name}】（无可用文本内容）")

    images = images[:5]
    combined = (text or "").strip()
    if file_blocks:
        combined = (combined + "\n\n" if combined else "") + "\n\n".join(file_blocks)
    if not images:
        return combined or "（用户发送了附件）"

    prompt = combined or "请分析这些图片。"
    return [
        {"type": "text", "text": prompt},
        *[{"type": "image_url", "image_url": {"url": u}} for u in images],
    ]


def prepare_messages_for_llm(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resolve local upload image paths into data URLs for the provider."""
    prepared: list[dict[str, Any]] = []
    for raw in messages:
        if not isinstance(raw, dict):
            continue
        msg = dict(raw)
        content = msg.get("content")
        if isinstance(content, list):
            parts: list[Any] = []
            for part in content:
                if (
                    isinstance(part, dict)
                    and part.get("type") == "image_url"
                    and isinstance(part.get("image_url"), dict)
                ):
                    url = resolve_image_url(str(part["image_url"].get("url") or ""))
                    parts.append({"type": "image_url", "image_url": {"url": url}})
                else:
                    parts.append(part)
            msg["content"] = parts
        prepared.append(msg)
    return prepared


def content_as_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") in {None, "text"}:
                parts.append(str(item.get("text") or ""))
        return "\n".join(p for p in parts if p).strip()
    return str(content)
