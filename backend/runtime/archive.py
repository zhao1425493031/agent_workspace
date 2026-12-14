"""Archive actual registered deliverables, preserving their relative paths."""
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from sqlalchemy import select
from fastapi import HTTPException
from backend.db.session import session_scope
from backend.models.runtime import Artifact
from backend.models.task import Task
from backend.runtime import artifacts


async def build_archive(task_id: str, names: list[str] | None = None) -> tuple[bytes, list[str]]:
    async with session_scope() as session:
        if await session.get(Task, task_id) is None:
            raise HTTPException(404, "会话不存在")
        rows = (await session.execute(select(Artifact).where(Artifact.task_id == task_id)
            .order_by(Artifact.name))).scalars().all()
    requested = {artifacts.normalize_artifact_name(n) for n in names} if names else None
    selected = [r for r in rows if (r.name in requested if requested else not r.name.lower().endswith(".zip"))]
    if requested and requested - {r.name for r in selected}:
        raise HTTPException(409, "未找到指定的交付文件")
    if not selected:
        raise HTTPException(409, "当前会话没有可打包的交付文件")
    if len(selected) > 1000:
        raise HTTPException(413, "打包文件超过 1000 个")
    entries, total = [], 0
    root = (artifacts.artifacts_root() / task_id).resolve()
    for row in selected:
        name = artifacts.normalize_artifact_name(row.name)
        path = (artifacts.DATA_DIR / row.relative_path).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(409, "交付文件缺失或路径无效：" + name)
        total += path.stat().st_size
        if total > 64 * 1024 * 1024:
            raise HTTPException(413, "打包内容超过 64 MB，请分批下载")
        entries.append((name, path.read_bytes()))
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return output.getvalue(), [name for name, _ in entries]


async def create_archive(task_id: str, args: dict) -> tuple[bool, str]:
    import json
    try:
        name = artifacts.normalize_artifact_name(str(args.get("path") or "archive/deliverables.zip"))
        if not name.lower().endswith(".zip"):
            return False, "压缩包路径必须以 .zip 结尾"
        content, files = await build_archive(task_id, args.get("files") or None)
        artifact_id = await artifacts.save_artifact(task_id, name, content, "application/zip")
        return True, json.dumps({"artifact_id":artifact_id,"path":name,"files":files,
            "size_bytes":len(content),"download_ready":True},ensure_ascii=False)
    except (ValueError, HTTPException) as exc:
        return False, str(getattr(exc, "detail", exc))
