from __future__ import annotations

import json
from pathlib import Path

from backend.core.config import ROOT_DIR
from backend.runtime.skills_loader import load_skills_prompt, load_skills_prompt_for_agent
from backend.services.pack_service import discover_local_packs, packs_root


def test_bundled_packs_discoverable():
    packs = discover_local_packs()
    ids = {p["pack_id"] for p in packs}
    assert "web-ship" in ids
    assert "video-gen" in ids
    assert "video-edit" in ids
    assert "data-query" in ids
    assert "infra-watch" in ids
    assert packs_root().is_dir()
    data_query = next(p for p in packs if p["pack_id"] == "data-query")
    assert "Data Analyst" in data_query["agents"]
    assert "data-retrieve" in data_query["skills"]
    assert "sql_query" in data_query["tools"]


def test_web_ship_manifest_shape():
    manifest = json.loads(
        (ROOT_DIR / "packs" / "web-ship" / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["id"] == "web-ship"
    assert "web-deliver" in (manifest.get("skills") or [])
    assert (ROOT_DIR / "packs" / "web-ship" / "skills" / "web-deliver" / "SKILL.md").is_file()


def test_skills_filter_by_ids(tmp_path, monkeypatch):
    skills = tmp_path / "skills"
    (skills / "alpha").mkdir(parents=True)
    (skills / "beta").mkdir(parents=True)
    (skills / "alpha" / "SKILL.md").write_text("# Alpha\nA", encoding="utf-8")
    (skills / "beta" / "SKILL.md").write_text("# Beta\nB", encoding="utf-8")

    class _S:
        skills_dir = skills

    monkeypatch.setattr("backend.runtime.skills_loader.get_settings", lambda: _S())
    all_prompt = load_skills_prompt(None)
    assert "Alpha" in all_prompt and "Beta" in all_prompt
    only = load_skills_prompt(["alpha"])
    assert "Alpha" in only and "Beta" not in only


def test_skills_for_agent_binding(monkeypatch, tmp_path):
    skills = tmp_path / "skills"
    (skills / "web-deliver").mkdir(parents=True)
    (skills / "web-deliver" / "SKILL.md").write_text("# Web\nShip it", encoding="utf-8")
    (skills / "other").mkdir(parents=True)
    (skills / "other" / "SKILL.md").write_text("# Other\nX", encoding="utf-8")

    class _S:
        skills_dir = skills

    monkeypatch.setattr("backend.runtime.skills_loader.get_settings", lambda: _S())

    class Agent:
        skill_ids = json.dumps(["web-deliver"])

    text = load_skills_prompt_for_agent(Agent())
    assert "Web" in text
    assert "Other" not in text


def test_new_tools_registered():
    from backend.runtime.tools.registry import BUILTIN_TOOL_NAMES

    for name in (
        "deploy_static",
        "deploy_compose_hint",
        "ffmpeg_edit",
        "video_generate",
        "db_schema",
        "sql_query",
        "host_status",
    ):
        assert name in BUILTIN_TOOL_NAMES
