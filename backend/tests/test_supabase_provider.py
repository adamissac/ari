"""Exercise Management OAuth on a local transport with the documented provider shapes."""

import base64
import hashlib
import secrets
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from backend import supabase_provider as provider

REF = "a" * 20
CALLBACK = "https://app.example/api/v1/supabase/callback"


@pytest.fixture
def oauth(monkeypatch):
    secret = secrets.token_urlsafe()
    settings = SimpleNamespace(
        api_base_url="https://app.example/",
        supabase_oauth_client_id="app",
        supabase_oauth_client_secret=SecretStr(secret),
    )
    monkeypatch.setattr(provider, "get_settings", lambda: settings)
    requests = []
    payload = {
        "token_type": "Bearer",
        "access_token": secrets.token_urlsafe(),
        "refresh_token": secrets.token_urlsafe(),
        "scope": "storage:read projects:read database:read",
        "project_refs": [REF],
    }
    responses = [httpx.Response(200, json=payload), httpx.Response(200, json={"ref": REF})]

    def respond(request):
        requests.append(request)
        assert request.url.host == "api.supabase.com"
        return responses.pop(0)

    def client():
        return httpx.Client(
            base_url="https://api.supabase.com", transport=httpx.MockTransport(respond)
        )

    monkeypatch.setattr(provider, "_client", client)
    return requests, responses, payload, secret


def test_consent_and_exchange(oauth):
    requests, _, payload, secret = oauth
    verifier = secrets.token_urlsafe(48)
    url = urlsplit(provider.authorize_url("state", verifier, REF))
    assert url.hostname == "api.supabase.com" and url.path == "/v1/oauth/authorize"
    digest = hashlib.sha256(verifier.encode()).digest()
    assert parse_qs(url.query) == {
        "code_challenge": [base64.urlsafe_b64encode(digest).decode().rstrip("=")],
        "code_challenge_method": ["S256"],
        "project_ref": [REF],
        "state": ["state"],
        "client_id": ["app"],
        "response_type": ["code"],
        "redirect_uri": [CALLBACK],
    }
    assert provider.exchange("one-use", verifier, REF) == payload["refresh_token"]
    token, project = requests
    assert token.method == "POST" and token.url.path == "/v1/oauth/token"
    assert (
        token.headers["authorization"]
        == "Basic " + base64.b64encode(f"app:{secret}".encode()).decode()
    )
    assert parse_qs(token.content.decode()) == {
        "grant_type": ["authorization_code"],
        "code": ["one-use"],
        "code_verifier": [verifier],
        "redirect_uri": [CALLBACK],
    }
    assert project.method == "GET" and project.url.path == f"/v1/projects/{REF}"
    assert project.headers["authorization"] == f"Bearer {payload['access_token']}"


def test_rotation(oauth):
    requests, _, payload, _ = oauth
    assert provider.refresh("old", REF) == (payload["access_token"], payload["refresh_token"])
    (request,) = requests
    assert parse_qs(request.content.decode()) == {
        "grant_type": ["refresh_token"],
        "refresh_token": ["old"],
    }


@pytest.mark.parametrize(
    "change",
    [
        {"scope": "all"},
        {"scope": "projects:read storage:read database:read secrets:read"},
        {"scope": "projects:read database:read"},
        {"project_refs": None},
        {"project_refs": ["b" * 20]},
        {"project_refs": [REF, "b" * 20]},
        {"token_type": "Basic"},
        {"access_token": None},
        {"refresh_token": ""},
    ],
)
@pytest.mark.parametrize("renew", [True, False])
def test_unusable_grants_rejected_before_any_project_request(oauth, change, renew):
    requests, responses, payload, _ = oauth
    responses[0] = httpx.Response(200, json=payload | change)
    with pytest.raises(provider.ProviderError):
        if renew:
            provider.refresh("old", REF)
        else:
            provider.exchange("code", "verifier", REF)
    assert len(requests) == 1


def test_project_identity_mismatch(oauth):
    _, responses, _, _ = oauth
    responses[1] = httpx.Response(200, json={"ref": "b" * 20})
    with pytest.raises(provider.ProviderError):
        provider.exchange("code", "verifier", REF)


@pytest.mark.parametrize("status", [200, 302, 400, 429, 500])
def test_failure_never_echoes_secrets(oauth, status):
    requests, responses, _, secret = oauth
    responses[0] = httpx.Response(
        status,
        json={"error": "invalid_grant", "error_description": secret},
        headers={"location": "https://other.invalid"},
    )
    with pytest.raises(provider.ProviderError) as exc:
        provider.refresh(secret, REF)
    assert secret not in str(exc.value)
    assert isinstance(exc.value, provider.Revoked) == (status == 400)
    assert len(requests) == 1
