"""Supabase Management OAuth. Only a single-project, read-only grant is accepted."""

from __future__ import annotations

import base64
import hashlib
import re
from typing import Any
from urllib.parse import urlencode

import httpx

from backend.settings import get_settings

_API = "https://api.supabase.com"
_SCOPES = {"projects:read", "database:read", "storage:read"}
_REF = re.compile("[a-z0-9]{20}")


class ProviderError(Exception):
    """Provider unavailable, malformed reply or incompatible grant."""


class TemporaryError(ProviderError):
    """The provider is temporarily unavailable."""


class Revoked(ProviderError):
    """The grant is no longer valid. Reconnect instead of retrying."""


def _credentials() -> tuple[str, str]:
    settings = get_settings()
    client_id, secret = settings.supabase_oauth_client_id, settings.supabase_oauth_client_secret
    if not client_id or not secret:
        raise ProviderError("Supabase OAuth is not configured")
    return client_id, secret.get_secret_value()


def _callback() -> str:
    return get_settings().api_base_url.rstrip("/") + "/api/v1/supabase/callback"


def authorize_url(state: str, verifier: str, ref: str | None) -> str:
    if ref is not None and not _REF.fullmatch(ref):
        raise ProviderError("Invalid project reference")
    digest = hashlib.sha256(verifier.encode()).digest()
    # Scopes are set in the Supabase app registration. Validate the actual grant below.
    return (
        _API
        + "/v1/oauth/authorize?"
        + urlencode(
            {
                "response_type": "code",
                "client_id": _credentials()[0],
                "redirect_uri": _callback(),
                **({"project_ref": ref} if ref is not None else {}),
                "state": state,
                "code_challenge": base64.urlsafe_b64encode(digest).decode().rstrip("="),
                "code_challenge_method": "S256",
            }
        )
    )


def _client() -> httpx.Client:
    return httpx.Client(base_url=_API, timeout=10, follow_redirects=False, trust_env=False)


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        raise ProviderError("Invalid Supabase response") from None
    if not isinstance(data, dict):
        raise ProviderError("Invalid Supabase response")
    return data


def _tokens(form: dict[str, str], ref: str | None) -> tuple[str, str, str]:
    try:
        with _client() as client:
            response = client.post("/v1/oauth/token", auth=_credentials(), data=form)
            if (
                response.status_code in (400, 401)
                and _json(response).get("error") == "invalid_grant"
            ):
                raise Revoked("Supabase authorization expired or revoked")
            if response.status_code == 429 or response.is_server_error:
                raise TemporaryError("Supabase temporarily unavailable")
            response.raise_for_status()
            data = _json(response)
            access, rotated = data.get("access_token"), data.get("refresh_token")
            if (
                not isinstance(access, str)
                or not access.strip()
                or not isinstance(rotated, str)
                or not rotated.strip()
                or data.get("token_type") != "Bearer"
            ):
                raise ProviderError("Missing Supabase credentials")
            scopes, refs = data.get("scope"), data.get("project_refs")
            if not isinstance(scopes, str) or set(scopes.split()) != _SCOPES:
                raise ProviderError("Expected read-only project, database and storage permissions")
            if (
                not isinstance(refs, list)
                or len(refs) != 1
                or not isinstance(refs[0], str)
                or not _REF.fullmatch(refs[0])
                or (ref is not None and refs != [ref])
            ):
                raise ProviderError("Authorize only the selected Supabase project")
            ref = refs[0]
            if form["grant_type"] == "authorization_code":
                project = client.get(
                    f"/v1/projects/{ref}", headers={"Authorization": f"Bearer {access}"}
                )
                project.raise_for_status()
                if _json(project).get("ref") != ref:
                    raise ProviderError("Supabase project does not match")
            return access, rotated, ref
    except (httpx.ConnectError, httpx.ConnectTimeout):
        # A read timeout after sending the POST could mean the token already rotated.
        raise TemporaryError("Could not connect to Supabase") from None
    except httpx.HTTPError:
        raise ProviderError("Could not confirm Supabase authorization") from None


def exchange(code: str, verifier: str, ref: str) -> str:
    """Confirm consent and return only the refresh credential for encrypted storage."""
    if not ref:
        raise ProviderError("Missing project reference")
    return exchange_selected(code, verifier, ref)[0]


def exchange_selected(code: str, verifier: str, ref: str | None = None) -> tuple[str, str]:
    """Use only the single verified project from the provider, never callback parameters."""
    _, rotated, selected = _tokens(
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": _callback(),
        },
        ref,
    )
    return rotated, selected


def refresh(token: str, ref: str) -> tuple[str, str]:
    """Caller must persist the rotated credential before using the access token."""
    if not ref or not _REF.fullmatch(ref):
        raise ProviderError("Missing project reference")
    access, rotated, _ = _tokens({"grant_type": "refresh_token", "refresh_token": token}, ref)
    return access, rotated
