from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import require_api_token, require_roles
from backend.runtime.audit import write_audit
from backend.services.access import actor_from_request
from backend.services.pack_service import PackService, discover_local_packs

router = APIRouter(tags=["packs"], dependencies=[Depends(require_api_token)])


class PackInstallBody(BaseModel):
    pack_id: str | None = Field(default=None, description="本地 packs/<id>")
    uri: str | None = Field(default=None, description="registry URI：local:/file:/https://")
    force: bool = False


class PackEnableBody(BaseModel):
    enabled: bool = True


@router.get("/api/packs")
async def list_packs(session: AsyncSession = Depends(get_db)) -> dict:
    svc = PackService(session)
    installed = await svc.list_installed()
    installed_ids = {p["pack_id"] for p in installed}
    available = discover_local_packs()
    for item in available:
        item["installed"] = item["pack_id"] in installed_ids
    return {"installed": installed, "available": available}


@router.post("/api/packs/install")
async def install_pack(
    body: PackInstallBody,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _: None = Depends(require_roles("admin")),
) -> dict:
    svc = PackService(session)
    if body.uri:
        result = await svc.install_from_registry(body.uri, force=body.force)
    elif body.pack_id:
        result = await svc.install_local(body.pack_id, force=body.force)
    else:
        return {"ok": False, "error": "需要 pack_id 或 uri"}
    actor = actor_from_request(request)
    await write_audit(
        action="pack.install",
        actor=actor.user_id or actor.role,
        role=actor.role,
        resource=f"capability_pack:{result.get('pack_id')}",
        detail=json.dumps(result, ensure_ascii=False)[:4000],
    )
    return result


@router.post("/api/packs/{pack_id}/enable")
async def enable_pack(
    pack_id: str,
    body: PackEnableBody,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _: None = Depends(require_roles("admin")),
) -> dict:
    svc = PackService(session)
    result = await svc.set_enabled(pack_id, body.enabled)
    actor = actor_from_request(request)
    await write_audit(
        action="pack.enable" if body.enabled else "pack.disable",
        actor=actor.user_id or actor.role,
        role=actor.role,
        resource=f"capability_pack:{pack_id}",
        detail=json.dumps(result, ensure_ascii=False)[:4000],
    )
    return result


@router.get("/api/packs/diagnose")
async def diagnose_packs(session: AsyncSession = Depends(get_db)) -> dict:
    """Check env/binaries for local + installed packs (does not install)."""
    from pathlib import Path

    from backend.services.pack_deps import check_local_pack_dir
    from backend.services.pack_service import packs_root

    available = []
    for item in discover_local_packs():
        available.append(check_local_pack_dir(Path(item["path"])))
    installed = await PackService(session).list_installed()
    return {"available": available, "installed": installed}


@router.post("/api/packs/bootstrap")
async def bootstrap_bundled_packs(
    request: Request,
    session: AsyncSession = Depends(get_db),
    _: None = Depends(require_roles("admin")),
) -> dict:
    """Install all packs shipped under packs/."""
    svc = PackService(session)
    results = []
    for item in discover_local_packs():
        results.append(await svc.install_local(item["pack_id"], force=False))
    actor = actor_from_request(request)
    await write_audit(
        action="pack.bootstrap",
        actor=actor.user_id or actor.role,
        role=actor.role,
        resource="capability_pack:*",
        detail=json.dumps({"count": len(results)}, ensure_ascii=False),
    )
    return {"installed": results}
