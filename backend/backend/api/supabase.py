"""Project owner consent for Supabase Management OAuth."""

import hashlib
import secrets
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from backend import supabase_oauth as oauth
from backend import supabase_page, supabase_watch
from backend import supabase_provider as provider
from backend.api.deps import ApiError, require_project, require_user
from backend.db import projects, transaction
from backend.db import supabase_grants as grants
from backend.db import supabase_watches as watches
from backend.settings import get_settings
from shared.base import utcnow
from shared.errors import ErrorCode
from shared.tenancy import MemberRole

router = APIRouter(tags=["supabase"])
PATH = "/projects/{project_id}/supabase"
PRIVATE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}


PICK = "choose-on-supabase"  # Only valid on an inactive consent row.


class Consent(BaseModel):
    project_ref: str = Field(pattern=r"^([a-z0-9]{20}|choose-on-supabase)$")


def enabled() -> None:
    if not get_settings().supabase_watch_enabled:
        raise ApiError(ErrorCode.NOT_FOUND, "Supabase connection disabled", 404)


def digest(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


@router.get(PATH, response_class=HTMLResponse)
def page(project_id: str, request: Request, result: str = "") -> HTMLResponse:
    paused = not get_settings().supabase_watch_enabled
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id, MemberRole.owner)
        data = conn.execute(
            sa.select(
                grants.c.project_ref,
                watches.c.last_status,
                watches.c.observed_at,
                watches.c.observation,
            )
            .outerjoin(
                watches,
                sa.and_(
                    watches.c.project_id == grants.c.project_id,
                    watches.c.project_ref == grants.c.project_ref,
                ),
            )
            .where(grants.c.project_id == project_id, grants.c.active)
        ).first()
    if paused and not data:
        raise ApiError(ErrorCode.NOT_FOUND, "Supabase connection disabled", 404)
    return HTMLResponse(
        supabase_page.render(
            ref=data.project_ref if data else None,
            status="paused" if paused else data.last_status if data else "never_checked",
            observation=data.observation if data else None,
            observed_at=data.observed_at if data else None,
            csrf=user.csrf_token,
            result=result if result in ("connected", "cancelled", "failed") else "",
        ),
        headers=PRIVATE,
    )


@router.post(PATH)
def start(project_id: str, body: Consent, request: Request) -> JSONResponse:
    enabled()
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id, MemberRole.owner)
        conn.execute(sa.select(projects.c.id).where(projects.c.id == project_id).with_for_update())
        row = (
            conn.execute(
                sa.select(grants).where(grants.c.project_id == project_id).with_for_update()
            )
            .mappings()
            .first()
        )
        if row and row["active"]:
            raise ApiError(ErrorCode.CONFLICT_STATE, "Disconnect the existing project first", 409)
        state = secrets.token_urlsafe(32)
        try:
            oauth.vault()
            url = provider.authorize_url(
                state, oauth.verifier(state), None if body.project_ref == PICK else body.project_ref
            )
        except provider.ProviderError:
            raise ApiError(
                ErrorCode.SUBSYSTEM_UNAVAILABLE, "Supabase connection is not configured", 503
            ) from None
        conn.execute(grants.delete().where(grants.c.project_id == project_id))
        conn.execute(
            grants.insert().values(
                project_id=project_id,
                project_ref=body.project_ref,
                owner_id=user.id,
                generation=secrets.token_hex(16),
                session_hash=user.session_hash,
                state_hash=digest(state),
                expires_at=utcnow() + timedelta(minutes=10),
                active=False,
            )
        )
    return JSONResponse({"authorize_url": url}, headers=PRIVATE)


@router.get("/supabase/callback")
def callback(
    request: Request, state: str = "", code: str = "", error: str = ""
) -> RedirectResponse:
    enabled()
    # Commit one-time use before contacting the provider. A second start or a
    # disconnect invalidates this generation even during the network call.
    with transaction() as conn:
        user = require_user(conn, request)
        pending = (
            conn.execute(
                grants.update()
                .where(
                    grants.c.state_hash == digest(state),
                    grants.c.owner_id == user.id,
                    grants.c.session_hash == user.session_hash,
                    grants.c.expires_at > utcnow(),
                    ~grants.c.active,
                )
                .values(state_hash=None, session_hash=None, expires_at=None)
                .returning(grants)
            )
            .mappings()
            .first()
        )
        if not pending:
            raise ApiError(
                ErrorCode.FORBIDDEN, "Consent expired or already used. Start again.", 403
            )
        pid = pending["project_id"]
        require_project(conn, user, pid, MemberRole.owner)
    result = "cancelled"
    generation = pending["generation"]
    if code and not error:
        result = "failed"
        try:
            ref = pending["project_ref"]
            if ref == PICK:
                token, ref = provider.exchange_selected(code, oauth.verifier(state))
            else:
                token = provider.exchange(code, oauth.verifier(state), ref)
            with transaction() as conn:
                user = require_user(conn, request)
                require_project(conn, user, pid, MemberRole.owner)
                changed = conn.execute(
                    grants.update()
                    .where(grants.c.project_id == pid, grants.c.generation == generation)
                    .values(active=True, project_ref=ref)
                )
                if changed.rowcount == 1:
                    conn.execute(watches.delete().where(watches.c.project_id == pid))
                    conn.execute(watches.insert().values(project_id=pid, project_ref=ref))
                    # The job and watch become visible together only on successful commit.
                    supabase_watch.enqueue_check(conn, pid, generation, utcnow())
                    oauth.store(generation, token)
                    result = "connected"
        except (OSError, provider.ProviderError):
            result = "failed"
    if result != "connected":
        with transaction() as conn:
            conn.execute(
                grants.delete().where(
                    grants.c.project_id == pid, grants.c.generation == generation, ~grants.c.active
                )
            )
    return RedirectResponse(
        f"/api/v1/projects/{pid}/supabase?result={result}", 303, headers=PRIVATE
    )


@router.delete(PATH, status_code=204)
def disconnect(project_id: str, request: Request) -> Response:
    # Allow an owner to remove consent even if the scheduler is disabled.
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id, MemberRole.owner)
        conn.execute(sa.select(projects.c.id).where(projects.c.id == project_id).with_for_update())
        grant = (
            conn.execute(grants.delete().where(grants.c.project_id == project_id).returning(grants))
            .mappings()
            .first()
        )
        conn.execute(watches.delete().where(watches.c.project_id == project_id))
        if grant and grant["active"]:
            try:
                oauth.path_for(grant["generation"]).unlink(missing_ok=True)
            except (provider.ProviderError, OSError):
                raise ApiError(
                    ErrorCode.SUBSYSTEM_UNAVAILABLE, "Grant storage unavailable", 503
                ) from None
    return Response(status_code=204, headers=PRIVATE)
