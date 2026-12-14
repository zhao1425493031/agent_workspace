from __future__ import annotations

from pathlib import Path

from backend.core.config import get_settings


def load_skills_prompt() -> str:
    """Load skills/*/SKILL.md into a prompt appendix."""
    root = Path(get_settings().skills_dir)
    if not root.exists():
        return ""
    chunks: list[str] = []
    for skill_md in sorted(root.glob("*/SKILL.md")):
        try:
            text = skill_md.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if not text:
            continue
        name = skill_md.parent.name
        chunks.append(f"### Skill: {name}\n{text[:4000]}")
    if not chunks:
        return ""
    return "【可用 Skills】\n" + "\n\n".join(chunks[:20])
