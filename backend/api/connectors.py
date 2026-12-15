from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.deps import get_db
from backend.api.deps_auth import require_api_token
from backend.core.crypto import encrypt_secret
from backend.models.connectors import DataSource, HostTarget
from backend.runtime.host_checks import ALLOWED_HOST_CHECKS
from backend.runtime.ssh_runner import host_dict
from backend.runtime.tools.db_tools import datasource_dict
from backend.runtime.tools.host_tools import probe_host

router = APIRouter(tags=["connectors"])


class DataSourceConnection(BaseModel):
    """Discrete DB connection fields (preferred over raw URI in UI)."""

    path: str = ""
    host: str = ""
    port: int | None = None
    username: str = ""
    password: str | None = None
    database: str = ""


class DataSourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="sqlite", pattern="^(sqlite|postgresql|mysql)$")
    dsn: str = ""
    connection: DataSourceConnection | None = None
    table_allowlist: list[str] = Field(default_factory=list)
    ssh_host_id: str | None = None
    remote_host: str = "127.0.0.1"
    remote_port: int = 5432
    description: str = ""
    enabled: bool = True


class DataSourceUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    kind: str | None = Field(default=None, pattern="^(sqlite|postgresql|mysql)$")
    dsn: str | None = None
    connection: DataSourceConnection | None = None
    table_allowlist: list[str] | None = None
    ssh_host_id: str | None = None
    remote_host: str | None = None
    remote_port: int | None = None
    description: str | None = None
    enabled: bool | None = None


class HostCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    host: str = Field(min_length=1, max_length=255)
    port: int = 22
    username: str = "root"
    auth_type: str = Field(default="key", pattern="^(key|password)$")
    secret: str = ""
    check_allowlist: list[str] = Field(
        default_factory=lambda: ["uptime", "disk", "memory", "load"]
    )
    tags: list[str] = Field(default_factory=list)
    description: str = ""
    enabled: bool = True


class HostUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    host: str | None = None
    port: int | None = None
    username: str | None = None
    auth_type: str | None = Field(default=None, pattern="^(key|password)$")
    secret: str | None = None
    check_allowlist: list[str] | None = None
    tags: list[str] | None = None
    description: str | None = None
    enabled: bool | None = None


class DataSourceTestPayload(BaseModel):
    """Dry-run connection test from the dialog (saved or unsaved)."""

    id: str | None = None
    kind: str = Field(default="sqlite", pattern="^(sqlite|postgresql|mysql)$")
    dsn: str = ""
    connection: DataSourceConnection | None = None
    table_allowlist: list[str] = Field(default_factory=list)
    ssh_host_id: str | None = None
    remote_host: str = "127.0.0.1"
    remote_port: int = 5432


class HostTestPayload(BaseModel):
    id: str | None = None
    host: str = Field(min_length=1, max_length=255)
    port: int = 22
    username: str = "root"
    auth_type: str = Field(default="key", pattern="^(key|password)$")
    secret: str = ""


class ProbeAllPayload(BaseModel):
    host_ids: list[str] | None = None
    concurrency: int = Field(default=4, ge=1, le=10)


# Static paths MUST be registered before /{id} routes (otherwise 405 Method Not Allowed).
@router.post("/api/connector-tests/datasource", dependencies=[Depends(require_api_token)])
@router.post("/api/data-sources/test-connection", dependencies=[Depends(require_api_token)])
async def test_data_source_connection(
    payload: DataSourceTestPayload, session: AsyncSession = Depends(get_db)
):
    from backend.core.crypto import decrypt_secret
    from backend.runtime.tools.db_tools import probe_datasource, resolve_dsn

    existing_dsn = ""
    kind = payload.kind
    tables = list(payload.table_allowlist or [])
    ssh_host_id = payload.ssh_host_id
    remote_host = payload.remote_host
    remote_port = payload.remote_port

    if payload.id:
        row = await session.get(DataSource, payload.id)
        if row is None:
            raise HTTPException(status_code=404, detail="数据源不存在")
        existing_dsn = decrypt_secret(row.dsn_encrypted) if row.dsn_encrypted else ""
        if not payload.kind:
            kind = row.kind
        else:
            kind = payload.kind
        if not tables:
            try:
                tables = json.loads(row.table_allowlist_json or "[]")
            except json.JSONDecodeError:
                tables = []
        if ssh_host_id is None:
            ssh_host_id = row.ssh_host_id
        if not (payload.remote_host or "").strip():
            remote_host = row.remote_host
        if not payload.remote_port:
            remote_port = row.remote_port

    conn_dict = payload.connection.model_dump() if payload.connection else None
    # Prefer explicit dsn from client when present (UI builds it from host/user/password/db).
    raw_dsn = (payload.dsn or "").strip()
    try:
        dsn = raw_dsn or resolve_dsn(
            kind,
            dsn="",
            connection=conn_dict,
            existing_dsn=existing_dsn,
            keep_password_if_blank=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not dsn:
        raise HTTPException(
            status_code=400,
            detail="请填写主机、端口、用户名、密码和数据库名后再测试",
        )

    ok, detail = await probe_datasource(
        kind=kind,
        dsn=dsn,
        table_allowlist=tables,
        ssh_host_id=ssh_host_id,
        remote_host=remote_host,
        remote_port=remote_port,
    )
    return {"ok": ok, "detail": detail}


@router.post("/api/connector-tests/hosts-probe-all", dependencies=[Depends(require_api_token)])
async def probe_all_hosts_safe(payload: ProbeAllPayload | None = None):
    """Batch probe — static path to avoid colliding with /api/hosts/{host_id}."""
    from backend.runtime.tools.host_tools import probe_hosts_batch

    body = payload or ProbeAllPayload()
    return await probe_hosts_batch(
        host_ids=body.host_ids,
        concurrency=body.concurrency,
        only_enabled=True,
    )


@router.post("/api/connector-tests/host", dependencies=[Depends(require_api_token)])
@router.post("/api/hosts/test-connection", dependencies=[Depends(require_api_token)])
async def test_host_connection(payload: HostTestPayload, session: AsyncSession = Depends(get_db)):
    from backend.core.crypto import decrypt_secret
    from backend.runtime.ssh_runner import run_ssh_command

    secret = (payload.secret or "").strip()
    auth_type = payload.auth_type
    if not secret and payload.id:
        row = await session.get(HostTarget, payload.id)
        if row is None:
            raise HTTPException(status_code=404, detail="主机不存在")
        secret = decrypt_secret(row.secret_encrypted) if row.secret_encrypted else ""
        if not payload.auth_type:
            auth_type = row.auth_type
        elif not secret:
            auth_type = row.auth_type
    if not secret:
        raise HTTPException(status_code=400, detail="请填写密钥/密码（编辑时可留空沿用已保存凭证）")

    ok, out = await run_ssh_command(
        host=payload.host.strip(),
        port=int(payload.port or 22),
        username=(payload.username or "root").strip(),
        auth_type=auth_type,
        secret=secret,
        command="echo aw_ok && uptime",
        timeout_sec=20.0,
    )
    return {
        "ok": ok,
        "detail": out if ok else f"连接失败：{out}",
        "latency_hint": "ssh uptime",
    }


@router.get("/api/data-sources", dependencies=[Depends(require_api_token)])
async def list_data_sources(session: AsyncSession = Depends(get_db)):
    rows = (
        await session.execute(select(DataSource).order_by(DataSource.created_at.desc()))
    ).scalars().all()
    return [datasource_dict(r) for r in rows]


@router.post("/api/data-sources", dependencies=[Depends(require_api_token)], status_code=201)
async def create_data_source(
    payload: DataSourceCreate, request: Request, session: AsyncSession = Depends(get_db)
):
    from backend.runtime.audit import write_audit
    from backend.services.access import actor_from_request

    exists = (
        await session.execute(select(DataSource.id).where(DataSource.name == payload.name.strip()))
    ).scalar_one_or_none()
    if exists:
        raise HTTPException(status_code=400, detail="数据源名称已存在")
    from backend.runtime.tools.db_tools import resolve_dsn

    if payload.ssh_host_id:
        host = await session.get(HostTarget, payload.ssh_host_id)
        if host is None:
            raise HTTPException(status_code=400, detail="SSH 主机不存在")
    try:
        dsn = resolve_dsn(
            payload.kind,
            dsn=payload.dsn or "",
            connection=payload.connection.model_dump() if payload.connection else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not dsn:
        raise HTTPException(status_code=400, detail="请填写连接信息")
    now = datetime.now(timezone.utc)
    row = DataSource(
        id=str(uuid.uuid4()),
        name=payload.name.strip(),
        kind=payload.kind,
        dsn_encrypted=encrypt_secret(dsn),
        table_allowlist_json=json.dumps(
            [t.strip() for t in payload.table_allowlist if t.strip()], ensure_ascii=False
        ),
        ssh_host_id=payload.ssh_host_id or None,
        remote_host=payload.remote_host.strip() or "127.0.0.1",
        remote_port=int(payload.remote_port or 5432),
        description=payload.description.strip(),
        enabled=payload.enabled,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await session.commit()
    actor = actor_from_request(request)
    await write_audit(
        action="datasource.create",
        actor=actor.actor,
        role=actor.role,
        resource=row.id,
        detail=row.name,
    )
    return datasource_dict(row)


@router.patch("/api/data-sources/{source_id}", dependencies=[Depends(require_api_token)])
async def update_data_source(
    source_id: str,
    payload: DataSourceUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    from backend.runtime.audit import write_audit
    from backend.services.access import actor_from_request

    from backend.core.crypto import decrypt_secret
    from backend.runtime.tools.db_tools import resolve_dsn

    row = await session.get(DataSource, source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    if payload.name is not None:
        row.name = payload.name.strip()
    if payload.kind is not None:
        row.kind = payload.kind
    if payload.connection is not None or (payload.dsn is not None and payload.dsn != ""):
        existing = decrypt_secret(row.dsn_encrypted) if row.dsn_encrypted else ""
        try:
            dsn = resolve_dsn(
                row.kind,
                dsn=payload.dsn or "",
                connection=payload.connection.model_dump() if payload.connection else None,
                existing_dsn=existing,
                keep_password_if_blank=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if dsn:
            row.dsn_encrypted = encrypt_secret(dsn)
    if payload.table_allowlist is not None:
        row.table_allowlist_json = json.dumps(
            [t.strip() for t in payload.table_allowlist if t.strip()], ensure_ascii=False
        )
    if payload.ssh_host_id is not None:
        row.ssh_host_id = payload.ssh_host_id or None
    if payload.remote_host is not None:
        row.remote_host = payload.remote_host.strip() or "127.0.0.1"
    if payload.remote_port is not None:
        row.remote_port = int(payload.remote_port)
    if payload.description is not None:
        row.description = payload.description.strip()
    if payload.enabled is not None:
        row.enabled = payload.enabled
    row.updated_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(row)
    actor = actor_from_request(request)
    await write_audit(
        action="datasource.update",
        actor=actor.actor,
        role=actor.role,
        resource=source_id,
        detail=row.name,
    )
    return datasource_dict(row)


@router.delete("/api/data-sources/{source_id}", dependencies=[Depends(require_api_token)], status_code=204)
async def delete_data_source(
    source_id: str, request: Request, session: AsyncSession = Depends(get_db)
):
    from backend.runtime.audit import write_audit
    from backend.services.access import actor_from_request

    row = await session.get(DataSource, source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    await session.delete(row)
    await session.commit()
    actor = actor_from_request(request)
    await write_audit(
        action="datasource.delete",
        actor=actor.actor,
        role=actor.role,
        resource=source_id,
        detail="",
    )
    return None


@router.post("/api/data-sources/{source_id}/test", dependencies=[Depends(require_api_token)])
async def test_data_source(source_id: str, session: AsyncSession = Depends(get_db)):
    """List-row connectivity check — same as dialog probe (SELECT 1), not schema dump."""
    from backend.core.crypto import decrypt_secret
    from backend.runtime.tools.db_tools import probe_datasource

    row = await session.get(DataSource, source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    dsn = decrypt_secret(row.dsn_encrypted) if row.dsn_encrypted else ""
    if not dsn:
        raise HTTPException(status_code=400, detail="该数据源未配置连接信息")
    try:
        tables = json.loads(row.table_allowlist_json or "[]")
    except json.JSONDecodeError:
        tables = []
    tables = [str(t).strip() for t in tables if str(t).strip()]
    ok, detail = await probe_datasource(
        kind=row.kind,
        dsn=dsn,
        table_allowlist=tables,
        ssh_host_id=row.ssh_host_id,
        remote_host=row.remote_host,
        remote_port=row.remote_port,
    )
    if ok and not tables:
        detail = f"{detail}；提示：尚未配置表白名单，AI 查询前请先在编辑里填写"
    return {"ok": ok, "detail": detail}


class DataSourceQueryBody(BaseModel):
    sql: str = Field(min_length=1, max_length=8000)
    limit: int = Field(default=50, ge=1, le=200)
    format: str = Field(default="csv", pattern="^(csv|tsv)$")


@router.post("/api/data-sources/{source_id}/query", dependencies=[Depends(require_api_token)])
async def query_data_source(
    source_id: str, payload: DataSourceQueryBody, session: AsyncSession = Depends(get_db)
):
    """Run a read-only allowlisted SELECT and return CSV/TSV for UI download."""
    from backend.runtime.tools.db_tools import sql_query
    from fastapi.responses import PlainTextResponse

    row = await session.get(DataSource, source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    ok, text_out = await sql_query(
        "api",
        {
            "source_id": source_id,
            "sql": payload.sql,
            "limit": payload.limit,
            "format": payload.format,
        },
    )
    if not ok:
        raise HTTPException(status_code=400, detail=text_out)
    # Strip the leading status line for pure CSV body when possible
    body = text_out
    if "\n" in text_out:
        first, rest = text_out.split("\n", 1)
        if first.startswith("共 ") and rest.strip():
            body = rest
    media = "text/csv; charset=utf-8" if payload.format == "csv" else "text/tab-separated-values; charset=utf-8"
    return PlainTextResponse(body, media_type=media)


@router.get("/api/hosts", dependencies=[Depends(require_api_token)])
async def list_hosts(session: AsyncSession = Depends(get_db)):
    from backend.runtime.tools.host_tools import host_fleet_stats

    rows = (
        await session.execute(select(HostTarget).order_by(HostTarget.created_at.desc()))
    ).scalars().all()
    items = [host_dict(r) for r in rows]
    return {
        "items": items,
        "stats": host_fleet_stats(items),
        "allowed_checks": list(ALLOWED_HOST_CHECKS.keys()),
    }


@router.post("/api/hosts/probe-all", dependencies=[Depends(require_api_token)])
async def probe_all_hosts(payload: ProbeAllPayload | None = None):
    # Alias kept for compatibility; prefer /api/connector-tests/hosts-probe-all
    return await probe_all_hosts_safe(payload)


@router.post("/api/hosts", dependencies=[Depends(require_api_token)], status_code=201)
async def create_host(payload: HostCreate, request: Request, session: AsyncSession = Depends(get_db)):
    from backend.runtime.audit import write_audit
    from backend.services.access import actor_from_request

    exists = (
        await session.execute(select(HostTarget.id).where(HostTarget.name == payload.name.strip()))
    ).scalar_one_or_none()
    if exists:
        raise HTTPException(status_code=400, detail="主机名称已存在")
    checks = [c for c in payload.check_allowlist if c in ALLOWED_HOST_CHECKS]
    now = datetime.now(timezone.utc)
    row = HostTarget(
        id=str(uuid.uuid4()),
        name=payload.name.strip(),
        host=payload.host.strip(),
        port=int(payload.port or 22),
        username=payload.username.strip() or "root",
        auth_type=payload.auth_type,
        secret_encrypted=encrypt_secret(payload.secret) if payload.secret else "",
        check_allowlist_json=json.dumps(checks or ["uptime", "disk", "memory", "load"], ensure_ascii=False),
        tags_json=json.dumps([t.strip() for t in payload.tags if t.strip()], ensure_ascii=False),
        description=payload.description.strip(),
        enabled=payload.enabled,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await session.commit()
    actor = actor_from_request(request)
    await write_audit(
        action="host.create", actor=actor.actor, role=actor.role, resource=row.id, detail=row.name
    )
    return host_dict(row)


@router.post("/api/hosts/{host_id}/probe", dependencies=[Depends(require_api_token)])
async def probe_host_api(host_id: str, session: AsyncSession = Depends(get_db)):
    row = await session.get(HostTarget, host_id)
    if row is None:
        raise HTTPException(status_code=404, detail="主机不存在")
    session.expunge(row)
    payload = await probe_host(row)
    return payload


@router.patch("/api/hosts/{host_id}", dependencies=[Depends(require_api_token)])
async def update_host(
    host_id: str, payload: HostUpdate, request: Request, session: AsyncSession = Depends(get_db)
):
    from backend.runtime.audit import write_audit
    from backend.services.access import actor_from_request

    row = await session.get(HostTarget, host_id)
    if row is None:
        raise HTTPException(status_code=404, detail="主机不存在")
    if payload.name is not None:
        row.name = payload.name.strip()
    if payload.host is not None:
        row.host = payload.host.strip()
    if payload.port is not None:
        row.port = int(payload.port)
    if payload.username is not None:
        row.username = payload.username.strip() or row.username
    if payload.auth_type is not None:
        row.auth_type = payload.auth_type
    if payload.secret is not None and payload.secret != "":
        row.secret_encrypted = encrypt_secret(payload.secret)
    if payload.check_allowlist is not None:
        checks = [c for c in payload.check_allowlist if c in ALLOWED_HOST_CHECKS]
        row.check_allowlist_json = json.dumps(checks, ensure_ascii=False)
    if payload.tags is not None:
        row.tags_json = json.dumps([t.strip() for t in payload.tags if t.strip()], ensure_ascii=False)
    if payload.description is not None:
        row.description = payload.description.strip()
    if payload.enabled is not None:
        row.enabled = payload.enabled
    row.updated_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(row)
    actor = actor_from_request(request)
    await write_audit(
        action="host.update", actor=actor.actor, role=actor.role, resource=host_id, detail=row.name
    )
    return host_dict(row)


@router.delete("/api/hosts/{host_id}", dependencies=[Depends(require_api_token)], status_code=204)
async def delete_host(host_id: str, request: Request, session: AsyncSession = Depends(get_db)):
    from backend.runtime.audit import write_audit
    from backend.services.access import actor_from_request

    row = await session.get(HostTarget, host_id)
    if row is None:
        raise HTTPException(status_code=404, detail="主机不存在")
    await session.delete(row)
    await session.commit()
    actor = actor_from_request(request)
    await write_audit(
        action="host.delete", actor=actor.actor, role=actor.role, resource=host_id, detail=""
    )
    return None
