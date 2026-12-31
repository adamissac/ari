"""Shareable read-only security reports.

POST /api/v1/projects/{id}/report-links      owner: make a link; the token is in this answer only
GET  /api/v1/projects/{id}/report-links      owner: the project's links (never their tokens)
POST /api/v1/report-links/{id}/revoke        owner: turn a link off (idempotent)
GET  /api/v1/reports/{token}                 anyone with the link: the plain report, or 404

The public answer is built by ``backend.reports.public_report`` from an allowlist of fields.
An unknown, revoked or expired token gets the same 404 with the same body.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from backend import reports
from backend.api.deps import ApiError, limiter, require_project, require_user
from backend.db import transaction
from shared.errors import ErrorCode
from shared.tenancy import MemberRole

router = APIRouter()

_PUBLIC_HEADERS = {
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
}


class ReportLinkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expires_in_days: int = Field(default=reports.DEFAULT_DAYS, ge=1, le=reports.MAX_DAYS)


@router.get("/projects/{project_id}/report-links")
def list_report_links(project_id: str, request: Request) -> dict[str, Any]:
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id, MemberRole.owner)
        return {"items": reports.list_links(conn, project_id)}


@router.post("/projects/{project_id}/report-links", status_code=201)
def create_report_link(
    project_id: str, request: Request, body: ReportLinkCreate | None = None
) -> dict[str, Any]:
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id, MemberRole.owner)
        limiter.check(f"report-link:{project_id}", 20, 3600)
        try:
            return reports.create_link(
                conn, project_id, user.id, (body or ReportLinkCreate()).expires_in_days
            )
        except reports.ReportLinkError as exc:
            raise ApiError(ErrorCode.VALIDATION_FAILED, str(exc), 422) from exc


@router.post("/report-links/{link_id}/revoke")
def revoke_report_link(link_id: str, request: Request) -> dict[str, Any]:
    with transaction() as conn:
        user = require_user(conn, request)
        project_id = reports.link_project(conn, link_id)
        if project_id is None:
            raise ApiError(ErrorCode.NOT_FOUND, "report link not found", 404)
        require_project(conn, user, project_id, MemberRole.owner)
        limiter.check(f"report-link:{project_id}:revoke", 60, 3600)
        return reports.revoke_link(conn, link_id, user.id)


@router.get("/reports/{token}")
def public_report(token: str, request: Request, response: Response) -> dict[str, Any]:
    """No sign-in. Rate limited per client so tokens cannot be guessed at speed."""
    client = request.client.host if request.client else "unknown"
    limiter.check(f"report-view:{client}", 300, 60)
    with transaction() as conn:
        report = reports.public_report(conn, token)
    if report is None:
        raise ApiError(ErrorCode.NOT_FOUND, "report not found", 404)
    response.headers.update(_PUBLIC_HEADERS)
    return report
