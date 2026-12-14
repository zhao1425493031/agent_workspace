from __future__ import annotations

import json
from pathlib import Path

from backend.core.config import get_settings


def _parse_skill_ids(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(x).strip() for x in data if str(x).strip()]
    except json.JSONDecodeError:
        pass
    return []


def load_skills_prompt(skill_ids: list[str] | None = None) -> str:
    """Load skills/*/SKILL.md into a prompt appendix.

    If skill_ids is a non-empty list, only those skill directories are included.
    If skill_ids is None or empty, load all skills (legacy / orchestrator).
    """
    root = Path(get_settings().skills_dir)
    if not root.exists():
        return ""
    wanted = {s.lower() for s in (skill_ids or []) if s}
    chunks: list[str] = []
    for skill_md in sorted(root.glob("*/SKILL.md")):
        name = skill_md.parent.name
        if wanted and name.lower() not in wanted:
            continue
        try:
            text = skill_md.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if not text:
            continue
        chunks.append(f"### Skill: {name}\n{text[:4000]}")
    if not chunks:
        return ""
    return "【可用 Skills】\n" + "\n\n".join(chunks[:20])


def load_skills_prompt_for_agent(agent) -> str:
    """Prefer agent.skill_ids; empty list keeps legacy 'all skills' behavior."""
    if agent is None:
        return load_skills_prompt(None)
    ids = _parse_skill_ids(getattr(agent, "skill_ids", "[]"))
    return load_skills_prompt(ids if ids else None)
