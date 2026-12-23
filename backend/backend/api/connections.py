"""Owner-managed, short-lived connections. No third-party scripts or customer rows."""

import hashlib
import json
import secrets
from datetime import timedelta
from html import escape
from typing import Literal

import httpx
import sqlalchemy as sa
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from backend import cloud_projects as cloud
from backend.api.deps import ApiError, require_project, require_user
from backend.db import cloud_connections as links
from backend.db import projects, transaction
from backend.settings import get_settings
from shared.base import utcnow
from shared.errors import ErrorCode
from shared.tenancy import MemberRole

router = APIRouter(tags=["connections"])
PATH = "/projects/{project_id}/connections"
PRIVATE = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
Kind = Literal["firebase", "railway", "neon"]
FAILURES = (
    cloud.Unavailable,
    httpx.HTTPError,
    InvalidToken,
    ValueError,
    TypeError,
    KeyError,
    UnicodeError,
    AttributeError,
)


def cipher() -> Fernet:
    key = get_settings().connector_grant_key
    if not key:
        raise cloud.Unavailable
    return Fernet(key.get_secret_value().encode())


def seal(binding: dict, payload: dict) -> bytes:
    return cipher().encrypt(json.dumps([binding, payload]).encode())


def unseal(row) -> dict:
    binding, payload = json.loads(cipher().decrypt(row["sealed"]))
    if binding != {k: row[k] for k in ("project_id", "provider", "generation", "owner_id")}:
        raise cloud.Unavailable
    return payload


def digest(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def conflict():
    return ApiError(
        ErrorCode.CONFLICT_STATE, "Connection changed or expired. Reload and try again.", 409
    )


class Action(BaseModel):
    action: Literal["start", "select", "check", "disconnect"]
    generation: str = ""
    choice: str = Field(default="", max_length=150)


@router.post(PATH + "/{kind}")
def change(project_id: str, kind: Kind, body: Action, request: Request) -> JSONResponse:
    match = sa.and_(links.c.project_id == project_id, links.c.provider == kind)
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id, MemberRole.owner)
        conn.execute(sa.select(projects.c.id).where(projects.c.id == project_id).with_for_update())
        row = conn.execute(sa.select(links).where(match).with_for_update()).mappings().first()
        if (row["generation"] if row else "") != body.generation:
            raise conflict()
        if body.action == "disconnect":
            conn.execute(links.delete().where(match))
            return JSONResponse({}, headers=PRIVATE)
        if body.action == "start":
            if row and row["expires_at"] > utcnow():
                raise conflict()
            state = secrets.token_urlsafe(32)
            verifier = secrets.token_urlsafe(48)
            binding = dict(
                project_id=project_id,
                provider=kind,
                owner_id=user.id,
                generation=secrets.token_hex(16),
            )
            try:
                url = cloud.authorize(kind, state, verifier)
                sealed = seal(binding, {"verifier": verifier})
            except FAILURES:
                raise ApiError(
                    ErrorCode.SUBSYSTEM_UNAVAILABLE, "Provider not configured.", 503
                ) from None
            conn.execute(links.delete().where(match))
            conn.execute(
                links.insert().values(
                    **binding,
                    sealed=sealed,
                    session_hash=user.session_hash,
                    state_hash=digest(state),
                    expires_at=utcnow() + timedelta(minutes=10),
                )
            )
            return JSONResponse({"url": url}, headers=PRIVATE)
        if (
            not row
            or row["owner_id"] != user.id
            or row["expires_at"] <= utcnow()
            or row["state_hash"]
        ):
            raise conflict()
        try:
            payload = unseal(row)
        except FAILURES:
            raise conflict() from None
        selected = payload.get("selected")
        if body.action == "select":
            if (
                selected
                or row["session_hash"] != user.session_hash
                or body.choice not in payload.get("choices", {})
            ):
                raise conflict()
            selected = body.choice
        if not selected:
            raise conflict()
    try:
        choices = cloud.discover(kind, payload["access"])
        label = choices[selected]
    except FAILURES:
        # Never show a saved connection as active after losing access.
        with transaction() as conn:
            conn.execute(links.delete().where(match, links.c.generation == body.generation))
        raise ApiError(
            ErrorCode.SUBSYSTEM_UNAVAILABLE,
            "Project access could not be verified. Reconnect and retry.",
            503,
        ) from None
    with transaction() as conn:
        current = require_user(conn, request)
        require_project(conn, current, project_id, MemberRole.owner)
        if current.id != user.id:
            raise conflict()
        binding = dict(
            project_id=project_id, provider=kind, owner_id=user.id, generation=secrets.token_hex(16)
        )
        updated = conn.execute(
            links.update()
            .where(match, links.c.generation == body.generation, links.c.expires_at > utcnow())
            .values(
                generation=binding["generation"],
                session_hash=None,
                sealed=seal(
                    binding,
                    {
                        "access": payload["access"],
                        "selected": selected,
                        "label": label,
                        "checked": utcnow().strftime("%Y-%m-%d %H:%M UTC"),
                    },
                ),
            )
        )
        if updated.rowcount != 1:
            raise conflict()
    return JSONResponse({}, headers=PRIVATE)


@router.get("/connections/{kind}/callback")
def callback(
    kind: Kind, request: Request, state: str = "", code: str = "", error: str = ""
) -> RedirectResponse:
    with transaction() as conn:
        user = require_user(conn, request)
        row = (
            conn.execute(
                links.update()
                .where(
                    links.c.provider == kind,
                    links.c.owner_id == user.id,
                    links.c.session_hash == user.session_hash,
                    links.c.state_hash == digest(state),
                    links.c.expires_at > utcnow(),
                )
                .values(state_hash=None)
                .returning(links)
            )
            .mappings()
            .first()
        )
        if not row:
            raise conflict()
        pid = row["project_id"]
        require_project(conn, user, pid, MemberRole.owner)
    match = sa.and_(
        links.c.project_id == pid, links.c.provider == kind, links.c.generation == row["generation"]
    )
    target = f"/api/v1/projects/{pid}/connections"
    try:
        if not code or error:
            raise cloud.Unavailable
        start = utcnow()
        access, ttl = cloud.exchange(kind, code, unseal(row)["verifier"])
        choices = cloud.discover(kind, access)
        if not choices:
            raise cloud.Unavailable
        binding = {k: row[k] for k in ("project_id", "provider", "owner_id", "generation")}
        sealed = seal(binding, {"access": access, "choices": choices})
        with transaction() as conn:
            current = require_user(conn, request)
            require_project(conn, current, pid, MemberRole.owner)
            if current.session_hash != row["session_hash"]:
                raise conflict()
            changed = conn.execute(
                links.update()
                .where(match, links.c.expires_at > utcnow())
                .values(sealed=sealed, expires_at=start + timedelta(seconds=ttl))
            )
            if changed.rowcount != 1:
                raise conflict()
    except FAILURES:
        with transaction() as conn:
            conn.execute(links.delete().where(match))
        target += "?failed=1"
    return RedirectResponse(target, 303, headers=PRIVATE)


def card(kind: str, row, user) -> str:
    generation = row["generation"] if row else ""
    content = ""
    if row:
        content = '<button data-action="disconnect">Disconnect</button>'
    try:
        cloud.credentials(kind)
        cipher()
        if not row or row["expires_at"] <= utcnow():
            content = (
                ("<p>Access expired.</p>" if row else "")
                + f'<button data-action="start">Connect {cloud.PROVIDERS[kind].label}</button>'
                + content
            )
        elif row["owner_id"] != user.id:
            content = "<p>Managed by another owner.</p>" + content
        else:
            payload = unseal(row)
            if "selected" in payload:
                content = (
                    f"""<p>Connected · {escape(payload["label"])} ({escape(payload["selected"])})</p>
                <p>Access checked {payload["checked"]}. Expires {row["expires_at"]:%H:%M UTC}.</p>
                <button data-action="check">Recheck access</button>"""
                    + content
                )
            elif "choices" in payload and row["session_hash"] == user.session_hash:
                options = "".join(
                    f'<option value="{escape(i)}">{escape(label)} ({escape(i)})</option>'
                    for i, label in payload["choices"].items()
                )
                content = (
                    f"""<label>Choose one project<select required><option value="">Select a project</option>{options}</select></label>
                <button data-action="select">Confirm project</button>"""
                    + content
                )
            else:
                content = (
                    "<p>Waiting for consent. Finish in the original browser or disconnect to restart.</p>"
                    + content
                )
    except FAILURES:
        content = (
            "<p>Unavailable on this server. Ask the operator to configure sign-in.</p>" + content
        )
    return f'<section data-kind="{kind}" data-generation="{generation}"><h2>{cloud.PROVIDERS[kind].label}</h2>{content}<p role="alert"></p></section>'


@router.get(PATH)
def overview(project_id: str, request: Request, failed: str = "") -> HTMLResponse:
    with transaction() as conn:
        user = require_user(conn, request)
        require_project(conn, user, project_id, MemberRole.owner)
        rows = {
            r["provider"]: r
            for r in conn.execute(
                sa.select(links).where(links.c.project_id == project_id)
            ).mappings()
        }
        name = conn.scalar(sa.select(projects.c.name).where(projects.c.id == project_id))
    nonce = secrets.token_urlsafe(20)
    cards = "".join(card(k, rows.get(k), user) for k in cloud.PROVIDERS)
    page = (
        f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Connections · Ari</title><style nonce="{nonce}">
*{{box-sizing:border-box}} body{{background:#0d1418;color:#e3ecef;font:16px/1.5 system-ui;margin:0}}
main{{max-width:44rem;margin:auto;padding:2rem 1rem;overflow-wrap:anywhere}}h1,h2{{margin:.35rem 0;letter-spacing:-.035em}}h2{{font-size:1.16rem}}
section{{border:1px solid #35464e;border-radius:14px;background:#1c282e;padding:1.2rem;margin:1rem 0}}
p{{color:#bbcbd1;margin:.5rem 0}}a{{color:#b4dce8}} button,select{{max-width:100%;font:inherit;border:0;border-radius:8px;padding:.65rem .9rem;margin:.5rem .5rem 0 0;background:#e3ecef;color:#0d1418;cursor:pointer}}
select{{display:block;width:100%}}button[data-action=disconnect]{{background:#34464e;color:white}}[role=alert]{{color:#ffc88d}}
</style><main data-csrf="{escape(user.csrf_token)}"><a href="/projects/{project_id}">← {escape(name or "Project")}</a>
<h1>Connections</h1><p>Choose the services behind your app. You can skip any of them.</p>
{"<p role='alert'>Access could not be verified. Check permissions and try again.</p>" if failed else ""}
<section><h2>GitHub</h2><p>Review code in selected repositories.</p><a href="/projects/{project_id}/settings#connect-repo">Manage repositories</a></section>
<section><h2>Supabase</h2><p>Monitor public buckets and database warnings daily.</p><a href="/api/v1/projects/{project_id}/supabase">Manage Supabase</a></section>
<h2>Project access</h2><p>Sign in and choose a project. Ari reads project names and IDs to verify access. This does not check database security. Sessions last up to one hour.</p>
{cards}
<p>The provider may grant wider read access than Ari uses. Disconnect removes local access. Revoke the grant in your provider account too.</p></main>
<script nonce="{nonce}">"""
        + SCRIPT
        + "</script></html>"
    )
    return HTMLResponse(
        page,
        headers={
            **PRIVATE,
            "Content-Security-Policy": f"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; connect-src 'self'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'",
        },
    )


SCRIPT = """
document.querySelectorAll('button').forEach(button=>button.onclick=async()=>{
 const card=button.closest('section'),pick=card.querySelector('select'),msg=card.querySelector('[role=alert]');
 if(button.dataset.action==='select'&&!pick.reportValidity())return;
 card.querySelectorAll('button').forEach(b=>b.disabled=true);
 msg.textContent='Working…';
 try{
 const res=await fetch(location.pathname+'/'+card.dataset.kind,{method:'POST',redirect:'error',headers:{'Content-Type':'application/json','X-CSRF-Token':document.querySelector('main').dataset.csrf},body:JSON.stringify({action:button.dataset.action,generation:card.dataset.generation,choice:pick?.value||''})});
 if(!res.ok){if(res.status===503) return location.replace(location.pathname+'?failed=1');throw Error()}
 const result=await res.json();
 if(result.url)location.assign(result.url);else location.replace(location.pathname);
 }catch{msg.textContent='Could not update access. Reload and try again.';card.querySelectorAll('button').forEach(b=>b.disabled=false)}
});
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()});
"""
