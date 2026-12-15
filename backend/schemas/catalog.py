from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ModelConfigCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    provider: str = "openai_compatible"
    base_url: str = Field(default="https://api.openai.com/v1", max_length=512)
    model_name: str = Field(default="gpt-4o-mini", max_length=120)
    api_key: str = ""
    temperature: float = 0.2
    max_tokens: int = Field(default=2048, ge=1, le=128000)
    is_default: bool = False
    enabled: bool = True


class ModelConfigUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    provider: str | None = None
    base_url: str | None = Field(default=None, max_length=512)
    model_name: str | None = Field(default=None, max_length=120)
    api_key: str | None = None
    temperature: float | None = None
    max_tokens: int | None = Field(default=None, ge=1, le=128000)
    is_default: bool | None = None
    enabled: bool | None = None


class ModelConfigRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    provider: str
    base_url: str
    model_name: str
    api_key_masked: str = ""
    has_api_key: bool = False
    temperature: float
    max_tokens: int
    is_default: bool
    enabled: bool
    created_at: datetime
    updated_at: datetime


class AgentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    system_prompt: str = ""
    model_config_id: str | None = None
    enabled: bool = True
    sort_order: int = 0
    tool_allowlist: list[str] = Field(default_factory=list)
    skill_ids: list[str] = Field(default_factory=list)
    pack_id: str | None = None


class AgentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    system_prompt: str | None = None
    model_config_id: str | None = None
    enabled: bool | None = None
    sort_order: int | None = None
    tool_allowlist: list[str] | None = None
    skill_ids: list[str] | None = None
    pack_id: str | None = None


class AgentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str
    system_prompt: str
    model_config_id: str | None
    enabled: bool
    sort_order: int
    tool_allowlist: list[str] = Field(default_factory=list)
    skill_ids: list[str] = Field(default_factory=list)
    pack_id: str | None = None
    created_at: datetime
    updated_at: datetime


class ToolCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    kind: str = "builtin"
    risk_level: str = "read"
    enabled: bool = True
    config_json: str = "{}"


class ToolUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    kind: str | None = None
    risk_level: str | None = None
    enabled: bool | None = None
    config_json: str | None = None


class ToolRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str
    kind: str
    risk_level: str
    enabled: bool
    config_json: str
    created_at: datetime
    updated_at: datetime


class SettingsRead(BaseModel):
    app_version: str
    app_env: str
    db_dialect: str
    executor_mode: str
    task_timeout_sec: int
    task_max_attempts: int
    agent_max_steps: int = 12
    auto_approve_write_tools: bool = False
    has_model: bool = False
    model_count: int = 0
    memory_inject_limit: int = 5
    memory_summary_max_chars: int = 2000
    memory_search_scan_limit: int = 500
    embedding_provider: str = "local"
    embedding_model: str = "text-embedding-3-small"
    embedding_base_url_set: bool = False
    embedding_api_key_set: bool = False
