"""Project-bound credentials on the private volume shared by API and worker."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import tempfile
from pathlib import Path

import sqlalchemy as sa
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.engine import Connection

from backend import supabase_provider as provider
from backend.db import memberships, projects
from backend.db import supabase_grants as grants
from backend.settings import get_settings


def vault() -> tuple[Path, Fernet]:
    s = get_settings()
    root = s.supabase_grant_dir
    if not (root and root.is_absolute() and s.supabase_grant_key):
        raise provider.ProviderError("Supabase grant storage is not configured")
    try:
        cipher = Fernet(s.supabase_grant_key.get_secret_value())
        root.mkdir(mode=0o700, exist_ok=True)
        if root.is_symlink() or not root.is_dir() or root.stat().st_mode & 0o077:
            raise ValueError
        return root, cipher
    except (OSError, ValueError):
        raise provider.ProviderError("Supabase grant storage is unavailable") from None


def verifier(state: str) -> str:
    key = get_settings().supabase_grant_key
    if not key:
        raise provider.ProviderError("No grant key")
    data = b"pkce:" + state.encode()
    return hmac.new(key.get_secret_value().encode(), data, hashlib.sha256).hexdigest()


def path_for(generation: str) -> Path:
    if not re.fullmatch("[0-9a-f]{32}", generation):
        raise provider.ProviderError("Invalid grant identifier")
    return vault()[0] / generation


def store(generation: str, token: str) -> None:
    dest = path_for(generation)
    payload = vault()[1].encrypt(f"{generation}:{token}".encode())
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
        try:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, dest)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def credential(conn: Connection, project_id: str, ref: str) -> str | None:
    """Lock the grant through rotation so parallel workers never reuse a refresh token."""
    row = (
        conn.execute(
            sa.select(grants)
            .where(grants.c.project_id == project_id, grants.c.project_ref == ref, grants.c.active)
            .with_for_update()
        )
        .mappings()
        .first()
    )
    if not row:
        return None
    generation = row["generation"]
    owner = conn.scalar(
        sa.select(memberships.c.user_id)
        .join(projects, projects.c.org_id == memberships.c.org_id)
        .where(
            projects.c.id == project_id,
            memberships.c.user_id == row["owner_id"],
            memberships.c.role == "owner",
        )
    )
    try:
        if not owner:
            raise provider.Revoked("Project owner no longer authorized")
        blob = path_for(generation).read_bytes()
        marker, sep, token = vault()[1].decrypt(blob).decode().partition(":")
        if not sep or marker != generation:
            raise provider.ProviderError("Grant mismatch")
        access, rotated = provider.refresh(token, ref)
        store(generation, rotated)
        return access
    except provider.Revoked:
        path_for(generation).unlink(missing_ok=True)
        conn.execute(grants.delete().where(grants.c.project_id == project_id))
        return None
    except (InvalidToken, OSError, UnicodeError):
        raise provider.ProviderError("Grant unavailable") from None
