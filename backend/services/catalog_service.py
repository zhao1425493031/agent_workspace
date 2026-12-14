from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.crypto import decrypt_secret, encrypt_secret, mask_secret
from backend.models.agent import Agent, ModelConfig, Tool
from backend.schemas.catalog import (
    AgentCreate,
    AgentRead,
    AgentUpdate,
    ModelConfigCreate,
    ModelConfigRead,
    ModelConfigUpdate,
    ToolCreate,
    ToolRead,
    ToolUpdate,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_allowlist(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(x) for x in data]
    except json.JSONDecodeError:
        pass
    return []


def _agent_read(row: Agent) -> AgentRead:
    return AgentRead(
        id=row.id,
        name=row.name,
        description=row.description,
        system_prompt=row.system_prompt,
        model_config_id=row.model_config_id,
        enabled=row.enabled,
        sort_order=row.sort_order,
        tool_allowlist=_parse_allowlist(getattr(row, "tool_allowlist", "[]")),
        skill_ids=_parse_allowlist(getattr(row, "skill_ids", "[]")),
        pack_id=getattr(row, "pack_id", None),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _model_to_read(row: ModelConfig) -> ModelConfigRead:
    plain = ""
    if row.api_key_encrypted:
        try:
            plain = decrypt_secret(row.api_key_encrypted)
        except ValueError:
            plain = ""
    return ModelConfigRead(
        id=row.id,
        name=row.name,
        provider=row.provider,
        base_url=row.base_url,
        model_name=row.model_name,
        api_key_masked=mask_secret(plain) if plain else "",
        has_api_key=bool(plain),
        temperature=float(row.temperature or "0.2"),
        max_tokens=row.max_tokens,
        is_default=row.is_default,
        enabled=row.enabled,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class CatalogService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ---- models ----
    async def list_models(self) -> list[ModelConfigRead]:
        rows = (
            await self.session.execute(select(ModelConfig).order_by(ModelConfig.created_at.desc()))
        ).scalars().all()
        return [_model_to_read(row) for row in rows]

    async def create_model(self, payload: ModelConfigCreate) -> ModelConfigRead:
        now = _utcnow()
        if payload.is_default:
            await self.session.execute(update(ModelConfig).values(is_default=False))
        row = ModelConfig(
            id=str(uuid.uuid4()),
            name=payload.name.strip(),
            provider=payload.provider.strip() or "openai_compatible",
            base_url=payload.base_url.strip().rstrip("/"),
            model_name=payload.model_name.strip(),
            api_key_encrypted=encrypt_secret(payload.api_key.strip()) if payload.api_key.strip() else "",
            temperature=str(payload.temperature),
            max_tokens=payload.max_tokens,
            is_default=payload.is_default,
            enabled=payload.enabled,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return _model_to_read(row)

    async def update_model(self, model_id: str, payload: ModelConfigUpdate) -> ModelConfigRead:
        row = await self.session.get(ModelConfig, model_id)
        if row is None:
            raise HTTPException(status_code=404, detail="模型配置不存在")
        data = payload.model_dump(exclude_unset=True)
        if data.get("is_default"):
            await self.session.execute(update(ModelConfig).values(is_default=False))
        if "api_key" in data:
            api_key = (data.pop("api_key") or "").strip()
            if api_key:
                row.api_key_encrypted = encrypt_secret(api_key)
        if "name" in data and data["name"] is not None:
            row.name = data["name"].strip()
        if "provider" in data and data["provider"] is not None:
            row.provider = data["provider"].strip()
        if "base_url" in data and data["base_url"] is not None:
            row.base_url = data["base_url"].strip().rstrip("/")
        if "model_name" in data and data["model_name"] is not None:
            row.model_name = data["model_name"].strip()
        if "temperature" in data and data["temperature"] is not None:
            row.temperature = str(data["temperature"])
        if "max_tokens" in data and data["max_tokens"] is not None:
            row.max_tokens = data["max_tokens"]
        if "is_default" in data and data["is_default"] is not None:
            row.is_default = data["is_default"]
        if "enabled" in data and data["enabled"] is not None:
            row.enabled = data["enabled"]
        row.updated_at = _utcnow()
        await self.session.commit()
        await self.session.refresh(row)
        return _model_to_read(row)

    async def delete_model(self, model_id: str) -> None:
        row = await self.session.get(ModelConfig, model_id)
        if row is None:
            raise HTTPException(status_code=404, detail="模型配置不存在")
        await self.session.delete(row)
        await self.session.commit()

    async def get_default_model(self) -> ModelConfig | None:
        result = await self.session.execute(
            select(ModelConfig)
            .where(ModelConfig.enabled.is_(True))
            .order_by(ModelConfig.is_default.desc(), ModelConfig.created_at.asc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    # ---- agents ----
    async def list_agents(self, *, enabled_only: bool = False) -> list[AgentRead]:
        stmt = select(Agent).order_by(Agent.sort_order.asc(), Agent.name.asc())
        if enabled_only:
            stmt = stmt.where(Agent.enabled.is_(True))
        rows = (await self.session.execute(stmt)).scalars().all()
        return [_agent_read(row) for row in rows]

    async def create_agent(self, payload: AgentCreate) -> AgentRead:
        exists = await self.session.scalar(select(Agent.id).where(Agent.name == payload.name.strip()))
        if exists:
            raise HTTPException(status_code=409, detail="Agent 名称已存在")
        now = _utcnow()
        row = Agent(
            id=str(uuid.uuid4()),
            name=payload.name.strip(),
            description=payload.description.strip(),
            system_prompt=payload.system_prompt.strip(),
            model_config_id=payload.model_config_id,
            enabled=payload.enabled,
            sort_order=payload.sort_order,
            tool_allowlist=json.dumps(payload.tool_allowlist or [], ensure_ascii=False),
            skill_ids=json.dumps(payload.skill_ids or [], ensure_ascii=False),
            pack_id=payload.pack_id,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return _agent_read(row)

    async def update_agent(self, agent_id: str, payload: AgentUpdate) -> AgentRead:
        row = await self.session.get(Agent, agent_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Agent 不存在")
        data = payload.model_dump(exclude_unset=True)
        if "name" in data and data["name"] is not None:
            name = data["name"].strip()
            clash = await self.session.scalar(
                select(Agent.id).where(Agent.name == name, Agent.id != agent_id)
            )
            if clash:
                raise HTTPException(status_code=409, detail="Agent 名称已存在")
            row.name = name
        for field in ("description", "system_prompt"):
            if field in data and data[field] is not None:
                setattr(row, field, data[field].strip())
        for field in ("model_config_id", "enabled", "sort_order"):
            if field in data:
                setattr(row, field, data[field])
        if "tool_allowlist" in data and data["tool_allowlist"] is not None:
            row.tool_allowlist = json.dumps(data["tool_allowlist"], ensure_ascii=False)
        if "skill_ids" in data and data["skill_ids"] is not None:
            row.skill_ids = json.dumps(data["skill_ids"], ensure_ascii=False)
        if "pack_id" in data:
            row.pack_id = data["pack_id"]
        row.updated_at = _utcnow()
        await self.session.commit()
        await self.session.refresh(row)
        return _agent_read(row)

    async def delete_agent(self, agent_id: str) -> None:
        row = await self.session.get(Agent, agent_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Agent 不存在")
        await self.session.delete(row)
        await self.session.commit()

    async def get_agent_by_name(self, name: str) -> Agent | None:
        result = await self.session.execute(select(Agent).where(Agent.name == name))
        return result.scalar_one_or_none()

    # ---- tools ----
    async def list_tools(self) -> list[ToolRead]:
        rows = (
            await self.session.execute(select(Tool).order_by(Tool.name.asc()))
        ).scalars().all()
        return [ToolRead.model_validate(row) for row in rows]

    async def create_tool(self, payload: ToolCreate) -> ToolRead:
        from backend.runtime.mcp.discover import dumps_config, sync_mcp_tool_metadata
        from backend.runtime.tools.registry import BUILTIN_TOOL_NAMES

        name = payload.name.strip()
        kind = (payload.kind.strip() or "builtin").lower()
        if kind == "builtin" and name not in BUILTIN_TOOL_NAMES:
            raise HTTPException(
                status_code=422,
                detail=f"kind=builtin 仅允许内置工具名：{', '.join(sorted(BUILTIN_TOOL_NAMES))}",
            )
        exists = await self.session.scalar(select(Tool.id).where(Tool.name == name))
        if exists:
            raise HTTPException(status_code=409, detail="工具名称已存在")
        now = _utcnow()
        config_json = payload.config_json or "{}"
        if kind == "mcp":
            try:
                cfg = json.loads(config_json)
            except json.JSONDecodeError as exc:
                raise HTTPException(status_code=422, detail="config_json 不是合法 JSON") from exc
            if not isinstance(cfg, dict):
                raise HTTPException(status_code=422, detail="config_json 必须是对象")
            cfg = await sync_mcp_tool_metadata(cfg, name)
            config_json = dumps_config(cfg)
            if cfg.get("remote_description") and not payload.description.strip():
                payload_desc = str(cfg["remote_description"])
            else:
                payload_desc = payload.description.strip()
        else:
            payload_desc = payload.description.strip()
        row = Tool(
            id=str(uuid.uuid4()),
            name=name,
            description=payload_desc,
            kind=kind,
            risk_level=payload.risk_level.strip() or "read",
            enabled=payload.enabled,
            config_json=config_json,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return ToolRead.model_validate(row)

    async def update_tool(self, tool_id: str, payload: ToolUpdate) -> ToolRead:
        from backend.runtime.mcp.discover import dumps_config, sync_mcp_tool_metadata
        from backend.runtime.tools.registry import BUILTIN_TOOL_NAMES

        row = await self.session.get(Tool, tool_id)
        if row is None:
            raise HTTPException(status_code=404, detail="工具不存在")
        data = payload.model_dump(exclude_unset=True)
        if "name" in data and data["name"] is not None:
            name = data["name"].strip()
            clash = await self.session.scalar(
                select(Tool.id).where(Tool.name == name, Tool.id != tool_id)
            )
            if clash:
                raise HTTPException(status_code=409, detail="工具名称已存在")
            row.name = name
        for field in ("description", "kind", "risk_level", "config_json", "enabled"):
            if field in data and data[field] is not None:
                value = data[field]
                if isinstance(value, str) and field != "config_json":
                    value = value.strip()
                setattr(row, field, value)

        kind = (row.kind or "builtin").lower()
        row.kind = kind
        if kind == "builtin" and row.name not in BUILTIN_TOOL_NAMES:
            raise HTTPException(
                status_code=422,
                detail=f"kind=builtin 仅允许内置工具名：{', '.join(sorted(BUILTIN_TOOL_NAMES))}",
            )
        if kind == "mcp":
            try:
                cfg = json.loads(row.config_json or "{}")
            except json.JSONDecodeError as exc:
                raise HTTPException(status_code=422, detail="config_json 不是合法 JSON") from exc
            if not isinstance(cfg, dict):
                raise HTTPException(status_code=422, detail="config_json 必须是对象")
            cfg = await sync_mcp_tool_metadata(cfg, row.name)
            row.config_json = dumps_config(cfg)
            if cfg.get("remote_description") and not (data.get("description") or "").strip():
                row.description = str(cfg["remote_description"])

        row.updated_at = _utcnow()
        await self.session.commit()
        await self.session.refresh(row)
        return ToolRead.model_validate(row)

    async def delete_tool(self, tool_id: str) -> None:
        row = await self.session.get(Tool, tool_id)
        if row is None:
            raise HTTPException(status_code=404, detail="工具不存在")
        await self.session.delete(row)
        await self.session.commit()
