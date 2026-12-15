from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import ROOT_DIR, get_settings
from backend.models.agent import Agent
from backend.models.pack import CapabilityPack


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def packs_root() -> Path:
    settings = get_settings()
    root = Path(getattr(settings, "packs_dir", ROOT_DIR / "packs"))
    root.mkdir(parents=True, exist_ok=True)
    return root


def skills_root() -> Path:
    return Path(get_settings().skills_dir)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"无效 JSON：{path.name}: {exc}") from exc


def _manifest_signature(manifest: dict[str, Any]) -> str:
    raw = json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def discover_local_packs() -> list[dict[str, Any]]:
    root = packs_root()
    items: list[dict[str, Any]] = []
    if not root.is_dir():
        return items
    for path in sorted(root.iterdir()):
        if not path.is_dir():
            continue
        manifest_path = path / "manifest.json"
        if not manifest_path.is_file():
            continue
        try:
            manifest = _read_json(manifest_path)
        except HTTPException:
            continue
        agents = manifest.get("agents") or []
        skills = manifest.get("skills") or []
        tools = manifest.get("tools") or []
        items.append(
            {
                "pack_id": str(manifest.get("id") or path.name),
                "name": str(manifest.get("name") or path.name),
                "version": str(manifest.get("version") or "0.0.0"),
                "description": str(manifest.get("description") or ""),
                "path": str(path),
                "installed": False,
                "agents": [str(x) for x in agents] if isinstance(agents, list) else [],
                "skills": [str(x) for x in skills] if isinstance(skills, list) else [],
                "tools": [str(x) for x in tools] if isinstance(tools, list) else [],
            }
        )
    return items


class PackService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_installed(self) -> list[dict[str, Any]]:
        rows = (
            await self.session.execute(
                select(CapabilityPack).order_by(CapabilityPack.pack_id.asc())
            )
        ).scalars().all()
        out: list[dict[str, Any]] = []
        for r in rows:
            manifest: dict[str, Any] = {}
            try:
                parsed = json.loads(r.manifest_json or "{}")
                if isinstance(parsed, dict):
                    manifest = parsed
            except json.JSONDecodeError:
                pass
            agents = manifest.get("agents") or []
            skills = manifest.get("skills") or []
            tools = manifest.get("tools") or []
            policies_obj: dict[str, Any] = {}
            try:
                parsed_pol = json.loads(r.policies_json or "{}")
                if isinstance(parsed_pol, dict):
                    policies_obj = parsed_pol
            except json.JSONDecodeError:
                policies_obj = {}
            from backend.services.pack_deps import check_pack_dependencies

            deps = check_pack_dependencies(manifest, policies_obj)
            out.append(
                {
                    "id": r.id,
                    "pack_id": r.pack_id,
                    "name": r.name,
                    "version": r.version,
                    "description": r.description,
                    "source": r.source,
                    "source_uri": r.source_uri,
                    "enabled": r.enabled,
                    "signature": r.signature,
                    "installed_at": r.installed_at.isoformat() if r.installed_at else None,
                    "updated_at": r.updated_at.isoformat() if r.updated_at else None,
                    "policies": policies_obj,
                    "dependencies": deps,
                    "agents": [str(x) for x in agents] if isinstance(agents, list) else [],
                    "skills": [str(x) for x in skills] if isinstance(skills, list) else [],
                    "tools": [str(x) for x in tools] if isinstance(tools, list) else [],
                }
            )
        return out

    async def get_by_pack_id(self, pack_id: str) -> CapabilityPack | None:
        return (
            await self.session.execute(
                select(CapabilityPack).where(CapabilityPack.pack_id == pack_id)
            )
        ).scalar_one_or_none()

    async def install_local(
        self,
        pack_id: str,
        *,
        source: str = "local",
        source_uri: str = "",
        force: bool = False,
    ) -> dict[str, Any]:
        pack_dir = packs_root() / pack_id
        if not pack_dir.is_dir():
            # allow path-style id
            candidates = [p for p in packs_root().iterdir() if p.is_dir() and p.name == pack_id]
            if not candidates:
                raise HTTPException(status_code=404, detail=f"未找到能力包目录：{pack_id}")
            pack_dir = candidates[0]

        manifest = _read_json(pack_dir / "manifest.json")
        if not manifest:
            raise HTTPException(status_code=400, detail="缺少 manifest.json")
        resolved_id = str(manifest.get("id") or pack_dir.name).strip()
        if not resolved_id:
            raise HTTPException(status_code=400, detail="manifest.id 为空")

        version = str(manifest.get("version") or "0.0.0")
        name = str(manifest.get("name") or resolved_id)
        description = str(manifest.get("description") or "")
        policies = _read_json(pack_dir / "policies.json") or dict(manifest.get("policies") or {})
        signature = str(manifest.get("signature") or _manifest_signature(manifest))

        existing = await self.get_by_pack_id(resolved_id)
        if existing and not force and existing.version == version and existing.enabled:
            return {
                "pack_id": resolved_id,
                "version": version,
                "status": "unchanged",
                "enabled": existing.enabled,
            }

        # Copy skills into skills_dir
        skills_src = pack_dir / "skills"
        copied_skills: list[str] = []
        if skills_src.is_dir():
            dest_root = skills_root()
            dest_root.mkdir(parents=True, exist_ok=True)
            for skill_dir in skills_src.iterdir():
                if not skill_dir.is_dir() or not (skill_dir / "SKILL.md").is_file():
                    continue
                target = dest_root / skill_dir.name
                if target.exists():
                    shutil.rmtree(target)
                shutil.copytree(skill_dir, target)
                copied_skills.append(skill_dir.name)

        # Upsert agents from agents/*.json
        agents_dir = pack_dir / "agents"
        upserted_agents: list[str] = []
        if agents_dir.is_dir():
            for agent_file in sorted(agents_dir.glob("*.json")):
                data = _read_json(agent_file)
                agent_name = str(data.get("name") or "").strip()
                if not agent_name:
                    continue
                skill_ids = data.get("skill_ids") or []
                if not isinstance(skill_ids, list):
                    skill_ids = []
                # default bind to pack skills if unspecified
                if not skill_ids and copied_skills:
                    skill_ids = list(copied_skills)
                tool_allowlist = data.get("tool_allowlist") or []
                if not isinstance(tool_allowlist, list):
                    tool_allowlist = []

                row = (
                    await self.session.execute(select(Agent).where(Agent.name == agent_name))
                ).scalar_one_or_none()
                now = _utcnow()
                if row is None:
                    row = Agent(
                        id=str(uuid.uuid4()),
                        name=agent_name,
                        description=str(data.get("description") or ""),
                        system_prompt=str(data.get("system_prompt") or ""),
                        sort_order=int(data.get("sort_order") or 100),
                        tool_allowlist=json.dumps(tool_allowlist, ensure_ascii=False),
                        skill_ids=json.dumps(skill_ids, ensure_ascii=False),
                        pack_id=resolved_id,
                        enabled=bool(data.get("enabled", True)),
                        created_at=now,
                        updated_at=now,
                    )
                    self.session.add(row)
                else:
                    row.description = str(data.get("description") or row.description)
                    row.system_prompt = str(data.get("system_prompt") or row.system_prompt)
                    row.tool_allowlist = json.dumps(tool_allowlist, ensure_ascii=False)
                    row.skill_ids = json.dumps(skill_ids, ensure_ascii=False)
                    row.pack_id = resolved_id
                    row.enabled = bool(data.get("enabled", True))
                    if data.get("sort_order") is not None:
                        row.sort_order = int(data["sort_order"])
                    row.updated_at = now
                upserted_agents.append(agent_name)

        now = _utcnow()
        if existing is None:
            existing = CapabilityPack(
                id=str(uuid.uuid4()),
                pack_id=resolved_id,
                name=name,
                version=version,
                description=description,
                source=source,
                source_uri=source_uri or str(pack_dir),
                manifest_json=json.dumps(manifest, ensure_ascii=False),
                policies_json=json.dumps(policies, ensure_ascii=False),
                signature=signature,
                enabled=True,
                installed_at=now,
                updated_at=now,
            )
            self.session.add(existing)
            status = "installed"
        else:
            existing.name = name
            existing.version = version
            existing.description = description
            existing.source = source
            existing.source_uri = source_uri or str(pack_dir)
            existing.manifest_json = json.dumps(manifest, ensure_ascii=False)
            existing.policies_json = json.dumps(policies, ensure_ascii=False)
            existing.signature = signature
            existing.enabled = True
            existing.updated_at = now
            status = "upgraded"

        await self.session.commit()
        await self.session.refresh(existing)
        from backend.services.pack_deps import check_pack_dependencies

        deps = check_pack_dependencies(manifest, policies if isinstance(policies, dict) else {})
        return {
            "pack_id": resolved_id,
            "version": version,
            "status": status,
            "skills": copied_skills,
            "agents": upserted_agents,
            "signature": signature,
            "enabled": True,
            "dependencies": deps,
        }

    async def set_enabled(self, pack_id: str, enabled: bool) -> dict[str, Any]:
        row = await self.get_by_pack_id(pack_id)
        if row is None:
            raise HTTPException(status_code=404, detail="能力包未安装")
        row.enabled = enabled
        row.updated_at = _utcnow()
        # Disable/enable pack agents
        agents = (
            await self.session.execute(select(Agent).where(Agent.pack_id == pack_id))
        ).scalars().all()
        for agent in agents:
            agent.enabled = enabled
            agent.updated_at = _utcnow()
        await self.session.commit()
        return {"pack_id": pack_id, "enabled": enabled, "agents_touched": len(agents)}

    async def install_from_registry(self, uri: str, *, force: bool = False) -> dict[str, Any]:
        """Fetch pack zip/dir reference from internal registry URI.

        Supported:
        - local:<pack_id>  → packs/<pack_id>
        - file:<path>      → copy tree into packs/
        - https://.../pack.zip (requires egress allowlist in production)
        """
        uri = (uri or "").strip()
        if not uri:
            raise HTTPException(status_code=400, detail="缺少 uri")

        if uri.startswith("local:"):
            pack_id = uri.split(":", 1)[1].strip()
            return await self.install_local(pack_id, source="registry", source_uri=uri, force=force)

        if uri.startswith("file:"):
            src = Path(uri[5:])
            if not src.is_dir():
                raise HTTPException(status_code=400, detail="file: 路径必须是目录")
            manifest = _read_json(src / "manifest.json")
            pack_id = str(manifest.get("id") or src.name)
            dest = packs_root() / pack_id
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(src, dest)
            return await self.install_local(
                pack_id, source="registry", source_uri=uri, force=True
            )

        if uri.startswith("http://") or uri.startswith("https://"):
            from backend.runtime.net_safety import assert_public_http_url
            import httpx
            import zipfile
            import io

            assert_public_http_url(uri)
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
                resp = await client.get(uri)
                resp.raise_for_status()
            buf = io.BytesIO(resp.content)
            with zipfile.ZipFile(buf) as zf:
                # Extract to temp under packs/_staging then move
                staging = packs_root() / "_staging" / uuid.uuid4().hex
                staging.mkdir(parents=True, exist_ok=True)
                zf.extractall(staging)
                # find manifest
                manifests = list(staging.rglob("manifest.json"))
                if not manifests:
                    shutil.rmtree(staging.parent, ignore_errors=True)
                    raise HTTPException(status_code=400, detail="zip 中缺少 manifest.json")
                pack_root = manifests[0].parent
                manifest = _read_json(pack_root / "manifest.json")
                pack_id = str(manifest.get("id") or pack_root.name)
                dest = packs_root() / pack_id
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(pack_root, dest)
                shutil.rmtree(staging.parent, ignore_errors=True)
            return await self.install_local(
                pack_id, source="registry", source_uri=uri, force=True
            )

        raise HTTPException(
            status_code=400,
            detail="不支持的 registry URI（local: / file: / https://）",
        )
