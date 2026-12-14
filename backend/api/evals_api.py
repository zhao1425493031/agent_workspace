from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from backend.api.deps_auth import require_api_token
from backend.services.eval_service import load_cases, run_eval_suite

router = APIRouter(tags=["evals"], dependencies=[Depends(require_api_token)])


@router.get("/api/evals/cases")
async def list_cases():
    cases = load_cases()
    return [
        {
            "id": c.get("id"),
            "name": c.get("name"),
            "description": c.get("description") or "",
            "agent": c.get("agent") or "Orchestrator",
            "mode": "live",
            "expect_artifacts_suffix": c.get("expect_artifacts_suffix") or [],
        }
        for c in cases
    ]


@router.post("/api/evals/run")
async def run_evals(request: Request):
    if getattr(request.state, "api_role", "") not in {"admin", "operator"}:
        raise HTTPException(status_code=403, detail="需要 admin 或 operator")
    try:
        return await run_eval_suite()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
