from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class TaskCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=5000)
    agent: str


class TaskLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    level: str
    message: str


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str
    agent: str
    status: str
    result: str = ""
    error_message: str = ""
    attempt: int = 0
    max_attempts: int = 3
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class TaskDetail(TaskRead):
    logs: list[TaskLogRead] = Field(default_factory=list)


class TaskStats(BaseModel):
    total: int = 0
    pending: int = 0
    queued: int = 0
    running: int = 0
    completed: int = 0
    failed: int = 0
    cancelled: int = 0
    cancelling: int = 0
    timed_out: int = 0


class TaskListResponse(BaseModel):
    items: list[TaskRead]
    stats: TaskStats
