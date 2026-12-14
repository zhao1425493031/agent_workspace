from __future__ import annotations

import base64
import mimetypes
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from backend.api.deps_auth import require_api_token
from backend.core.config import get_settings

router = APIRouter(tags=["uploads"], dependencies=[Depends(require_api_token)])


@router.post("/api/uploads/images")
async def upload_images(files: list[UploadFile] = File(...)):
    if not files:
        raise HTTPException(status_code=422, detail="未选择文件")
    settings = get_settings()
    root = Path(settings.workspace_sandbox_dir) / "_uploads"
    root.mkdir(parents=True, exist_ok=True)
    urls: list[str] = []
    for item in files[:5]:
        name = (item.filename or "image.bin").replace("..", "_")
        suffix = Path(name).suffix.lower() or ".bin"
        if suffix not in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}:
            raise HTTPException(status_code=422, detail=f"不支持的图片类型：{suffix}")
        dest = root / f"{uuid.uuid4().hex}{suffix}"
        data = await item.read()
        if len(data) > 8 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="单张图片不超过 8MB")
        dest.write_bytes(data)
        mime = mimetypes.guess_type(dest.name)[0] or "application/octet-stream"
        if len(data) <= 1_500_000:
            urls.append(f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}")
        else:
            urls.append(f"/api/uploads/files/{dest.name}")
    return {"urls": urls, "count": len(urls)}


@router.get("/api/uploads/files/{name}")
async def get_upload(name: str):
    safe = Path(name).name
    path = Path(get_settings().workspace_sandbox_dir) / "_uploads" / safe
    if not path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(path)
