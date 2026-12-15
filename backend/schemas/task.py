from __future__ import annotations

from datetime import datetime
from typing import Any
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class FileAttachment(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    text: str = Field(default="", max_length=200_000)
    kind: str = Field(default="text", max_length=32)
    url: str = Field(default="", max_length=2000)


class TaskCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=5000)
    agent: str
    execution_mode: Literal["auto", "chat", "task"] = "auto"
    repo_id: str | None = Field(default=None, max_length=36)
    image_urls: list[str] = Field(default_factory=list, max_length=5)
    files: list[FileAttachment] = Field(default_factory=list, max_length=5)


class TaskMessageCreate(BaseModel):
    content: str = Field(default="", max_length=8000)
    execution_mode: Literal["auto", "chat", "task"] | None = None
    image_urls: list[str] = Field(default_factory=list, max_length=5)
    files: list[FileAttachment] = Field(default_factory=list, max_length=5)


class TaskLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    level: str
    message: str


class TaskEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    seq: int
    event_type: str
    title: str
    content: str
    payload_json: str
    created_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class ArtifactRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    content_type: str
    relative_path: str
    size_bytes: int
    created_at: datetime


class ApprovalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str
    tool_name: str
    arguments_json: str
    reason: str
    status: str
    approval_chain_json: str = "[]"
    approval_step: int = 0
    created_at: datetime
    decided_at: datetime | None = None


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str
    agent: str
    execution_mode: str = "auto"
    status: str
    result: str = ""
    error_message: str = ""
    attempt: int = 0
    max_attempts: int = 3
    created_by: str | None = None
    workspace_id: str | None = None
    repo_id: str | None = None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class TaskDetail(TaskRead):
    messages: list[dict[str, Any]] = Field(default_factory=list)
    logs: list[TaskLogRead] = Field(default_factory=list)
    events: list[TaskEventRead] = Field(default_factory=list)
    artifacts: list[ArtifactRead] = Field(default_factory=list)
    approvals: list[ApprovalRead] = Field(default_factory=list)


class TaskStats(BaseModel):
    total: int = 0
    pending: int = 0
    queued: int = 0
    running: int = 0
    waiting_approval: int = 0
    completed: int = 0
    failed: int = 0
    cancelled: int = 0
    cancelling: int = 0
    timed_out: int = 0


class TaskListResponse(BaseModel):
    items: list[TaskRead]
    stats: TaskStats
