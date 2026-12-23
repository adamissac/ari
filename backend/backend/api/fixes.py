"""Problems in plain words and "Fix it".

GET  /api/v1/projects/{id}/problems   one entry per problem (stable key): evidence, why it
                                      matters, open or fixed, and the latest fix request.
GET  /api/v1/findings/{id}/problem    the same entry for one finding.
POST /api/v1/findings/{id}/fix        ask Ari to write, prove and open a PR for the fix. A second
                                      call returns the request already in progress.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Request

from backend import fixes
from backend.api.deps import ApiError, limiter, require_project, require_user
from backend.db import findings, transaction
from backend.settings import get_settings
from shared.errors import ErrorCode
from shared.tenancy import MemberRole

router = APIRouter()


def _finding_project(conn: Any, finding_id: str) -> str:
    project_id = conn.execute(
        sa.select(findings.c.project_id).where(findings.c.id == finding_id)
    ).scalar_one_or_none()
    if project_id is None:
        raise ApiError(ErrorCode.NOT_FOUND, "finding not found", 404)
    return str(project_id)


@router.get("/projects/{project_id}/problems")
def list_problems(project_id: str, request: Request, repo_id: str | None = None) -> dict[str, Any]:
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id)
        items = fixes.problems(conn, project_id, repo_id)
        for p in items:
            p["draft_only"] = get_settings().fix_proof_database_url is None
            p["request_blocker"] = (
                fixes.request_blocker(conn, project_id, p["repo_id"], user.id, p["finding_id"])
                if p["fixable"]
                else None
            )
            p["can_request"] = p["fixable"] and p["request_blocker"] is None
    return {
        "items": items,
        "open": sum(1 for p in items if p["state"] == "open"),
        "fixed": sum(1 for p in items if p["state"] == "fixed"),
    }


@router.get("/findings/{finding_id}/problem")
def get_problem(finding_id: str, request: Request) -> dict[str, Any]:
    with transaction() as conn:
        user = require_user(conn, request)
        project_id = _finding_project(conn, finding_id)
        require_project(conn, user, project_id)
        problem = fixes.problem_for(conn, finding_id)
        if problem:
            problem["draft_only"] = get_settings().fix_proof_database_url is None
            problem["request_blocker"] = (
                fixes.request_blocker(conn, project_id, problem["repo_id"], user.id, finding_id)
                if problem["fixable"]
                else None
            )
            problem["can_request"] = problem["fixable"] and problem["request_blocker"] is None
    if problem is None:
        raise ApiError(ErrorCode.NOT_FOUND, "finding not found", 404)
    return problem


@router.post("/findings/{finding_id}/fix", status_code=202)
def request_fix(finding_id: str, request: Request) -> dict[str, Any]:
    with transaction() as conn:
        user = require_user(conn, request)
        project_id = _finding_project(conn, finding_id)
        require_project(conn, user, project_id, MemberRole.owner)
        limiter.check(f"fix:{project_id}", 30, 3600)
        try:
            return fixes.request_fix(conn, finding_id, user.id)
        except fixes.FixError as exc:
            raise ApiError(ErrorCode.VALIDATION_FAILED, str(exc), 422) from exc
