from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import DATA_DIR, get_settings
from backend.models.agent import Agent
from backend.models.runtime import Approval, Artifact, TaskEvent
from backend.models.task import Task
from backend.models.hitl import TaskMessage
from backend.repositories.task_repo import TaskRepository
from backend.schemas.task import (
    ApprovalRead,
    ArtifactRead,
    TaskCreate,
    TaskDetail,
    TaskEventRead,
    TaskListResponse,
    TaskLogRead,
    TaskRead,
    TaskStats,
)
from backend.runtime.conversation import compose_initial_user_text
from backend.services.access import Actor, assert_can_access_owned, ownership_key

TERMINAL = {"completed", "failed", "cancelled", "timed_out"}
RETRYABLE = {"failed", "timed_out"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _event_read(row: TaskEvent) -> TaskEventRead:
    try:
        payload = json.loads(row.payload_json or "{}")
    except json.JSONDecodeError:
        payload = {}
    return TaskEventRead(
        id=row.id,
        seq=row.seq,
        event_type=row.event_type,
        title=row.title,
        content=row.content,
        payload_json=row.payload_json,
        created_at=row.created_at,
        payload=payload if isinstance(payload, dict) else {},
    )


def _message_attachments(row: TaskMessage) -> list:
    from backend.runtime.attachments import parse_attachments

    return parse_attachments(getattr(row, "attachments_json", None))


class TaskService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = TaskRepository(session)
        self.settings = get_settings()

    async def list_tasks(self, actor: Actor | None = None) -> TaskListResponse:
        admin = bool(actor and actor.is_admin)
        owner = ownership_key(actor) if actor else None
        items = await self.repo.list_all(created_by=owner, admin=admin)
        stats = await self.repo.stats(created_by=owner, admin=admin)
        return TaskListResponse(
            items=[TaskRead.model_validate(item) for item in items],
            stats=TaskStats(**stats),
        )

    async def get_task(
        self,
        task_id: str,
        *,
        after_seq: int = 0,
        include_logs: bool = True,
        actor: Actor | None = None,
    ) -> TaskDetail:
        task = await self.repo.get(task_id, with_logs=include_logs)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if actor is not None:
            assert_can_access_owned(created_by=task.created_by, actor=actor)
        events = (
            await self.session.execute(
                select(TaskEvent).where(TaskEvent.task_id == task_id, TaskEvent.seq > after_seq).order_by(TaskEvent.seq.asc())
            )
        ).scalars().all()
        artifacts = (
            await self.session.execute(
                select(Artifact).where(Artifact.task_id == task_id).order_by(Artifact.created_at.asc())
            )
        ).scalars().all()
        approvals = (
            await self.session.execute(
                select(Approval).where(Approval.task_id == task_id).order_by(Approval.created_at.desc())
            )
        ).scalars().all()
        base = TaskRead.model_validate(task)
        messages = (await self.session.execute(select(TaskMessage).where(
            TaskMessage.task_id == task_id
        ).order_by(TaskMessage.created_at, TaskMessage.id))).scalars().all()
        return TaskDetail(
            **base.model_dump(),
            messages=[{
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "attachments": _message_attachments(m),
                "created_at": m.created_at.isoformat(),
            } for m in messages],
            logs=[TaskLogRead.model_validate(x) for x in task.logs] if include_logs else [],
            events=[_event_read(x) for x in events],
            artifacts=[ArtifactRead.model_validate(x) for x in artifacts],
            approvals=[ApprovalRead.model_validate(x) for x in approvals],
        )

    async def create_task(self, payload: TaskCreate, actor: Actor | None = None) -> TaskRead:
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="任务名称不能为空")
        now = _utcnow()
        images = [u for u in (payload.image_urls or []) if isinstance(u, str) and u.strip()][:5]
        from backend.runtime.attachments import attachments_from_payload

        files = [f.model_dump() if hasattr(f, "model_dump") else f for f in (payload.files or [])]
        attachments = attachments_from_payload(images, files)
        owner = ownership_key(actor) if actor else None
        repo_id = (payload.repo_id or "").strip() or None
        if repo_id:
            from backend.models.repos import LocalRepo
            from backend.runtime.repo_workspace import validate_repo_root

            repo = await self.session.get(LocalRepo, repo_id)
            if repo is None or not repo.enabled:
                raise HTTPException(status_code=422, detail="无效或已禁用的本地仓库")
            try:
                validate_repo_root(repo.root_path)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=f"仓库路径无效：{exc}") from exc

        agent_name = payload.agent
        if payload.execution_mode == "auto":
            from backend.runtime.agent_route import suggest_agent

            suggested = suggest_agent(f"{name}\n{payload.description}", repo_id=repo_id)
            if suggested:
                agent_name = suggested

        agent_row = (
            await self.session.execute(
                select(Agent).where(Agent.name == agent_name, Agent.enabled.is_(True))
            )
        ).scalar_one_or_none()
        if agent_row is None:
            raise HTTPException(status_code=422, detail="无效或已禁用的 Agent")
        task = Task(
            id=str(uuid.uuid4()),
            name=name,
            description=payload.description.strip(),
            agent=agent_name,
            execution_mode=payload.execution_mode,
            status="pending",
            result="",
            error_message="",
            attempt=0,
            max_attempts=self.settings.task_max_attempts,
            image_urls_json=json.dumps(images, ensure_ascii=False),
            checkpoint_json="{}",
            created_by=owner,
            repo_id=repo_id,
            created_at=now,
            updated_at=now,
        )
        await self.repo.create(task)
        user_text = compose_initial_user_text(name, payload.description)
        self.session.add(TaskMessage(
            id=str(uuid.uuid4()),
            task_id=task.id,
            role="user",
            content=user_text,
            attachments_json=json.dumps(attachments, ensure_ascii=False),
            consumed=0,
            created_at=now,
        ))
        await self.repo.add_log(task.id, "任务已创建，等待 Agent Runtime 执行。")
        await self.session.commit()
        await self.session.refresh(task)
        return TaskRead.model_validate(task)

    async def cancel_task(self, task_id: str, actor: Actor | None = None) -> TaskRead:
        task = await self.repo.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if actor is not None:
            assert_can_access_owned(created_by=task.created_by, actor=actor)
        if task.status in TERMINAL:
            raise HTTPException(status_code=409, detail=f"任务已结束（{task.status}），无法取消")
        if task.status == "cancelling":
            return TaskRead.model_validate(task)

        if task.status in {"pending", "queued"}:
            await self.repo.update_fields(
                task_id,
                status="cancelled",
                finished_at=_utcnow(),
                lease_owner=None,
                lease_expires_at=None,
            )
            await self.repo.add_log(task_id, "任务已取消。", "warn")
        else:
            await self.repo.update_fields(task_id, status="cancelling")
            await self.repo.add_log(task_id, "已请求取消，等待执行器停止……", "warn")

        await self.session.commit()
        refreshed = await self.repo.get(task_id)
        assert refreshed is not None
        return TaskRead.model_validate(refreshed)

    async def retry_task(self, task_id: str, actor: Actor | None = None) -> TaskRead:
        task = await self.repo.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if actor is not None:
            assert_can_access_owned(created_by=task.created_by, actor=actor)
        if task.status not in RETRYABLE:
            raise HTTPException(status_code=409, detail="仅失败或超时的任务可重试")
        if task.attempt >= task.max_attempts:
            raise HTTPException(status_code=409, detail="已达到最大重试次数")

        await self.repo.update_fields(
            task_id,
            status="pending",
            result="",
            error_message="",
            finished_at=None,
            started_at=None,
            lease_owner=None,
            lease_expires_at=None,
        )
        await self.repo.add_log(task_id, "任务已重新入队，等待执行。")
        await self.session.commit()
        refreshed = await self.repo.get(task_id)
        assert refreshed is not None
        return TaskRead.model_validate(refreshed)

    async def rerun_task(self, task_id: str, actor: Actor | None = None) -> TaskRead:
        """Clone a past task into a fresh pending run (keeps history intact)."""
        task = await self.repo.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if actor is not None:
            assert_can_access_owned(created_by=task.created_by, actor=actor)
        try:
            images = json.loads(task.image_urls_json or "[]")
            if not isinstance(images, list):
                images = []
        except json.JSONDecodeError:
            images = []
        payload = TaskCreate(
            name=task.name,
            description=task.description or "",
            agent=task.agent,
            execution_mode=task.execution_mode,
            image_urls=[u for u in images if isinstance(u, str)][:5],
        )
        return await self.create_task(payload, actor=actor)

    async def list_events_after(
        self, task_id: str, after_seq: int = 0, actor: Actor | None = None
    ) -> list[TaskEventRead]:
        task = await self.repo.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if actor is not None:
            assert_can_access_owned(created_by=task.created_by, actor=actor)
        rows = (
            await self.session.execute(
                select(TaskEvent)
                .where(TaskEvent.task_id == task_id, TaskEvent.seq > after_seq)
                .order_by(TaskEvent.seq.asc())
            )
        ).scalars().all()
        return [_event_read(x) for x in rows]

    async def get_artifact_file(
        self, artifact_id: str, actor: Actor | None = None
    ) -> tuple[Path, Artifact]:
        row = await self.session.get(Artifact, artifact_id)
        if row is None:
            raise HTTPException(status_code=404, detail="产物不存在")
        if actor is not None:
            task = await self.repo.get(row.task_id)
            if task is None:
                raise HTTPException(status_code=404, detail="产物不存在")
            assert_can_access_owned(created_by=task.created_by, actor=actor)
        path = DATA_DIR / row.relative_path
        if not path.exists():
            raise HTTPException(status_code=404, detail="产物文件缺失")
        return path, row

    async def delete_task(self, task_id: str, actor: Actor | None = None) -> None:
        """Delete a conversation/task and related rows/files."""
        import shutil

        from sqlalchemy import delete

        from backend.models.pack import MediaJob
        from backend.runtime.artifacts import artifacts_root
        from backend.runtime.workspace_scope import scope_name

        task = await self.repo.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="对话不存在")
        if actor is not None:
            assert_can_access_owned(created_by=task.created_by, actor=actor)

        artifacts = (
            await self.session.execute(select(Artifact).where(Artifact.task_id == task_id))
        ).scalars().all()
        for row in artifacts:
            try:
                path = (DATA_DIR / row.relative_path).resolve()
                root = DATA_DIR.resolve()
                if path.is_relative_to(root) and path.is_file():
                    path.unlink(missing_ok=True)
            except OSError:
                pass

        await self.session.execute(delete(MediaJob).where(MediaJob.task_id == task_id))
        await self.session.delete(task)
        await self.session.commit()

        # Remove on-disk artifact/workspace dirs (best-effort)
        for folder in (
            artifacts_root() / task_id,
            Path(self.settings.workspace_sandbox_dir) / scope_name(task_id),
        ):
            try:
                if folder.is_dir():
                    shutil.rmtree(folder, ignore_errors=True)
            except OSError:
                pass

    async def delete_all_tasks(self, actor: Actor | None = None) -> int:
        """Delete all conversations visible to the actor (same scope as list_tasks)."""
        admin = bool(actor and actor.is_admin)
        owner = ownership_key(actor) if actor else None
        if not admin and not owner:
            raise HTTPException(status_code=400, detail="无法确定对话归属，无法全部清除")
        items = await self.repo.list_all(created_by=owner, admin=admin)
        ids = [item.id for item in items]
        for task_id in ids:
            await self.delete_task(task_id, actor=actor)
        return len(ids)

    async def claim_orphan_tasks(self, *, owner: str) -> int:
        """Assign created_by for legacy NULL-owner tasks/memories (admin only)."""
        from backend.models.memory import TaskMemory

        result = await self.session.execute(
            select(Task).where(Task.created_by.is_(None))
        )
        rows = list(result.scalars().all())
        for row in rows:
            row.created_by = owner
        mems = list(
            (
                await self.session.execute(
                    select(TaskMemory).where(TaskMemory.created_by.is_(None))
                )
            ).scalars().all()
        )
        for mem in mems:
            mem.created_by = owner
        await self.session.commit()
        return len(rows)
