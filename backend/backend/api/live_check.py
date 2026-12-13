"""/api/v1/projects/{id}/live-check: verify a deployed site, register a test account, run the
outside-in check and read its results. Every route answers 404 while the ``live_check`` feature
flag is off, except the read, which says ``enabled: false`` so the UI can hide the step."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from backend import live_check
from backend.api.deps import ApiError, limiter, require_project, require_user
from backend.db import transaction
from shared.errors import ErrorCode
from shared.tenancy import MemberRole

router = APIRouter()


class SiteBody(BaseModel):
    site_url: str = Field(min_length=3, max_length=500)


class TestAccountBody(BaseModel):
    email: str | None = Field(default=None, max_length=320)
    confirm_test_account: bool = False


class RunBody(BaseModel):
    # Used for this one run only: stored encrypted on it, wiped when the worker reads it.
    test_password: str | None = Field(default=None, max_length=200)
    try_writes: bool = False


def _off() -> ApiError:
    return ApiError(ErrorCode.NOT_FOUND, "the live check is not enabled", 404)


def _plain(exc: live_check.LiveCheckError) -> ApiError:
    return ApiError(ErrorCode.VALIDATION_FAILED, str(exc), 422)


def _owner(request: Request, project_id: str) -> str:
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id, MemberRole.owner)
    return user.id


@router.get("/projects/{project_id}/live-check")
def get_live_check(project_id: str, request: Request) -> dict[str, Any]:
    with transaction() as conn:
        user = require_user(conn, request)
        _, role = require_project(conn, user, project_id)
        if not live_check.enabled():
            return {"enabled": False}
        return live_check.state(conn, project_id, owner=role is MemberRole.owner)


@router.post("/projects/{project_id}/live-check/site")
def set_live_site(project_id: str, body: SiteBody, request: Request) -> dict[str, Any]:
    if not live_check.enabled():
        raise _off()
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id, MemberRole.owner)
        try:
            live_check.set_site(conn, project_id, body.site_url, user.id)
        except live_check.LiveCheckError as exc:
            raise _plain(exc) from exc
        return live_check.state(conn, project_id, owner=True)


@router.post("/projects/{project_id}/live-check/site/verify")
def verify_live_site(project_id: str, request: Request) -> dict[str, Any]:
    if not live_check.enabled():
        raise _off()
    user_id = _owner(request, project_id)
    limiter.check(f"live-verify:{project_id}", 20, 3600)
    try:
        live_check.verify_site(project_id, user_id)
    except live_check.LiveCheckError as exc:
        raise _plain(exc) from exc
    with transaction() as conn:
        return live_check.state(conn, project_id, owner=True)


@router.post("/projects/{project_id}/live-check/test-account")
def set_live_test_account(
    project_id: str, body: TestAccountBody, request: Request
) -> dict[str, Any]:
    if not live_check.enabled():
        raise _off()
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id, MemberRole.owner)
        try:
            live_check.set_test_account(
                conn, project_id, body.email, body.confirm_test_account, user.id
            )
        except live_check.LiveCheckError as exc:
            raise _plain(exc) from exc
        return live_check.state(conn, project_id, owner=True)


@router.post("/projects/{project_id}/live-check/runs", status_code=202)
def start_live_check(project_id: str, body: RunBody, request: Request) -> dict[str, Any]:
    if not live_check.enabled():
        raise _off()
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id, MemberRole.owner)
        try:
            check_id = live_check.request_run(
                conn,
                project_id,
                user.id,
                test_password=body.test_password or None,
                try_writes=body.try_writes,
            )
        except live_check.LiveCheckError as exc:
            raise _plain(exc) from exc
        return {"id": check_id, "state": "queued"}
