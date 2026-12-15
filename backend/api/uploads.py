from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from backend.api.deps_auth import require_api_token
from backend.runtime.attachments import IMAGE_SUFFIXES, TEXT_SUFFIXES, uploads_root

router = APIRouter(tags=["uploads"], dependencies=[Depends(require_api_token)])

_MAX_BYTES = 8 * 1024 * 1024
_MAX_TEXT_CHARS = 200_000


def _safe_name(filename: str | None) -> tuple[str, str]:
    name = (filename or "file.bin").replace("..", "_")
    suffix = Path(name).suffix.lower() or ".bin"
    return Path(name).name[:180], suffix


def _looks_like_text(data: bytes) -> bool:
    if not data:
        return True
    if b"\x00" in data[:8192]:
        return False
    sample = data[:8192]
    try:
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError:
        pass
    # Accept mostly-printable latin-1 style configs (e.g. .service / .conf).
    printable = sum(1 for b in sample if 9 <= b <= 13 or 32 <= b <= 126)
    return printable / max(1, len(sample)) >= 0.85


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("utf-8", errors="replace")
    if len(text) > _MAX_TEXT_CHARS:
        text = text[:_MAX_TEXT_CHARS] + "\n…(已截断)"
    return text


@router.post("/api/uploads/images")
async def upload_images(files: list[UploadFile] = File(...)):
    """Backward-compatible image upload; stores files and returns fetchable URLs."""
    result = await upload_attachments(files)
    urls = [a["url"] for a in result["attachments"] if a.get("kind") == "image" and a.get("url")]
    return {"urls": urls, "count": len(urls), "attachments": result["attachments"]}


@router.post("/api/uploads/attachments")
async def upload_attachments(files: list[UploadFile] = File(...)):
    if not files:
        raise HTTPException(status_code=422, detail="未选择文件")
    root = uploads_root()
    root.mkdir(parents=True, exist_ok=True)
    attachments: list[dict] = []
    for item in files[:8]:
        display_name, suffix = _safe_name(item.filename)
        data = await item.read()
        if len(data) > _MAX_BYTES:
            raise HTTPException(status_code=413, detail=f"{display_name} 超过 8MB 限制")
        dest = root / f"{uuid.uuid4().hex}{suffix}"
        dest.write_bytes(data)
        url = f"/api/uploads/files/{dest.name}"
        if suffix in IMAGE_SUFFIXES:
            attachments.append(
                {"kind": "image", "name": display_name, "url": url, "size": len(data)}
            )
        elif suffix in TEXT_SUFFIXES or _looks_like_text(data):
            attachments.append(
                {
                    "kind": "text",
                    "name": display_name,
                    "url": url,
                    "text": _decode_text(data),
                    "size": len(data),
                }
            )
        else:
            # Binary / unknown: still accept; model gets path + size, no content dump.
            attachments.append(
                {
                    "kind": "file",
                    "name": display_name,
                    "url": url,
                    "size": len(data),
                }
            )
    return {"attachments": attachments, "count": len(attachments)}


@router.get("/api/uploads/files/{name}")
async def get_upload(name: str):
    safe = Path(name).name
    path = uploads_root() / safe
    if not path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(path)
