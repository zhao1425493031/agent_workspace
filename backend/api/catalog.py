from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from fastapi import Request

from backend.api.deps import get_db
from backend.api.deps_auth import require_api_token, require_roles
from backend.core.config import get_settings
from backend.models.agent import ModelConfig
from backend.runtime.audit import write_audit
from backend.schemas.catalog import (
    AgentCreate,
    AgentRead,
    AgentUpdate,
    ModelConfigCreate,
    ModelConfigRead,
    ModelConfigUpdate,
    SettingsRead,
    ToolCreate,
    ToolRead,
    ToolUpdate,
)
from backend.services.access import actor_from_request
from backend.services.catalog_service import CatalogService

router = APIRouter(tags=["catalog"], dependencies=[Depends(require_api_token)])


@router.get("/api/skills")
async def list_skills() -> list[dict]:
    root = Path(get_settings().skills_dir)
    if not root.is_dir():
        return []
    items: list[dict] = []
    for path in sorted(root.iterdir()):
        skill = path / "SKILL.md"
        if not path.is_dir() or not skill.is_file():
            continue
        text = skill.read_text(encoding="utf-8", errors="ignore").strip()
        title = path.name
        summary = ""
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("#"):
                title = line.lstrip("#").strip() or title
            elif line:
                summary = line[:160]
                break
        items.append({"id": path.name, "name": title, "summary": summary})
    return items


@router.get("/api/settings", response_model=SettingsRead)
async def get_settings_api(session: AsyncSession = Depends(get_db)) -> SettingsRead:
    settings = get_settings()
    model_count = int(
        await session.scalar(
            select(func.count()).select_from(ModelConfig).where(ModelConfig.enabled.is_(True))
        )
        or 0
    )
    return SettingsRead(
        app_version=settings.app_version,
        app_env=settings.app_env,
        db_dialect=settings.db_dialect,
        executor_mode=settings.executor_mode,
        task_timeout_sec=settings.task_timeout_sec,
        task_max_attempts=settings.task_max_attempts,
        agent_max_steps=settings.agent_max_steps,
        auto_approve_write_tools=settings.auto_approve_write_tools,
        has_model=model_count > 0,
        model_count=model_count,
        memory_inject_limit=settings.memory_inject_limit,
        memory_summary_max_chars=settings.memory_summary_max_chars,
        memory_search_scan_limit=settings.memory_search_scan_limit,
        embedding_provider=settings.embedding_provider,
        embedding_model=settings.embedding_model,
        embedding_base_url_set=bool((settings.embedding_base_url or "").strip()),
        embedding_api_key_set=bool((settings.embedding_api_key or "").strip()),
    )


@router.get("/api/models", response_model=list[ModelConfigRead])
async def list_models(session: AsyncSession = Depends(get_db)) -> list[ModelConfigRead]:
    return await CatalogService(session).list_models()


@router.post(
    "/api/models",
    response_model=ModelConfigRead,
    status_code=201,
    dependencies=[Depends(require_roles("admin"))],
)
async def create_model(
    payload: ModelConfigCreate,
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> ModelConfigRead:
    row = await CatalogService(session).create_model(payload)
    actor = actor_from_request(request)
    await write_audit(
        action="model.create",
        actor=actor.actor,
        role=actor.role,
        resource=row.id,
        detail=row.name,
    )
    return row


@router.patch(
    "/api/models/{model_id}",
    response_model=ModelConfigRead,
    dependencies=[Depends(require_roles("admin"))],
)
async def update_model(
    model_id: str,
    payload: ModelConfigUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> ModelConfigRead:
    row = await CatalogService(session).update_model(model_id, payload)
    actor = actor_from_request(request)
    await write_audit(
        action="model.update",
        actor=actor.actor,
        role=actor.role,
        resource=model_id,
        detail=row.name,
    )
    return row


@router.delete(
    "/api/models/{model_id}",
    status_code=204,
    dependencies=[Depends(require_roles("admin"))],
)
async def delete_model(
    model_id: str, request: Request, session: AsyncSession = Depends(get_db)
) -> None:
    await CatalogService(session).delete_model(model_id)
    actor = actor_from_request(request)
    await write_audit(
        action="model.delete",
        actor=actor.actor,
        role=actor.role,
        resource=model_id,
        detail="",
    )


@router.get("/api/agents", response_model=list[AgentRead])
async def list_agents(
    enabled_only: bool = False, session: AsyncSession = Depends(get_db)
) -> list[AgentRead]:
    return await CatalogService(session).list_agents(enabled_only=enabled_only)


@router.get("/api/agents/suggest")
async def suggest_agent_route(text: str = "", repo_id: str = "") -> dict:
    from backend.runtime.agent_route import suggest_agent

    agent = suggest_agent(text, repo_id=repo_id or None)
    return {"agent": agent}


@router.post(
    "/api/agents",
    response_model=AgentRead,
    status_code=201,
    dependencies=[Depends(require_roles("admin"))],
)
async def create_agent(
    payload: AgentCreate, session: AsyncSession = Depends(get_db)
) -> AgentRead:
    return await CatalogService(session).create_agent(payload)


@router.patch(
    "/api/agents/{agent_id}",
    response_model=AgentRead,
    dependencies=[Depends(require_roles("admin"))],
)
async def update_agent(
    agent_id: str, payload: AgentUpdate, session: AsyncSession = Depends(get_db)
) -> AgentRead:
    return await CatalogService(session).update_agent(agent_id, payload)


@router.delete(
    "/api/agents/{agent_id}",
    status_code=204,
    dependencies=[Depends(require_roles("admin"))],
)
async def delete_agent(agent_id: str, session: AsyncSession = Depends(get_db)) -> None:
    await CatalogService(session).delete_agent(agent_id)


@router.get("/api/tools", response_model=list[ToolRead])
async def list_tools(session: AsyncSession = Depends(get_db)) -> list[ToolRead]:
    return await CatalogService(session).list_tools()


@router.post(
    "/api/tools",
    response_model=ToolRead,
    status_code=201,
    dependencies=[Depends(require_roles("admin"))],
)
async def create_tool(
    payload: ToolCreate, session: AsyncSession = Depends(get_db)
) -> ToolRead:
    return await CatalogService(session).create_tool(payload)


@router.patch(
    "/api/tools/{tool_id}",
    response_model=ToolRead,
    dependencies=[Depends(require_roles("admin"))],
)
async def update_tool(
    tool_id: str, payload: ToolUpdate, session: AsyncSession = Depends(get_db)
) -> ToolRead:
    return await CatalogService(session).update_tool(tool_id, payload)


@router.delete(
    "/api/tools/{tool_id}",
    status_code=204,
    dependencies=[Depends(require_roles("admin"))],
)
async def delete_tool(tool_id: str, session: AsyncSession = Depends(get_db)) -> None:
    await CatalogService(session).delete_tool(tool_id)
