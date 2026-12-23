import json
import re
import secrets
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from helpers import add_member

from backend import cloud_projects as cloud
from backend.db import cloud_connections, transaction


@pytest.fixture
def project(client_factory, settings_override):
    settings_override(
        connector_client_ids=json.dumps(dict.fromkeys(cloud.PROVIDERS, "local")),
        connector_client_secrets=json.dumps(
            dict.fromkeys(cloud.PROVIDERS, secrets.token_urlsafe())
        ),
        connector_grant_key=Fernet.generate_key().decode(),
    )
    owner = client_factory("owner")
    pid = owner.post("/api/v1/projects", json={"name": "Notes"}).json()["id"]
    return owner, f"/api/v1/projects/{pid}/connections"


@pytest.mark.parametrize("kind", cloud.PROVIDERS)
@pytest.mark.parametrize("revoked", [False, True])
def test_choose_verify_and_disconnect(project, kind, monkeypatch, revoked):
    owner, url = project
    endpoint = f"{url}/{kind}"
    access = secrets.token_urlsafe()
    requests = []
    provider = cloud.PROVIDERS[kind]

    def respond(request):
        requests.append(str(request.url))
        if str(request.url) == provider.token:
            assert "code_verifier" in parse_qs(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "access_token": access,
                    "token_type": "Bearer",
                    "expires_in": 900,
                    "scope": provider.scope,
                },
            )
        assert str(request.url).split("?")[0] == provider.endpoint
        assert request.headers["authorization"] == "Bearer " + access
        row = {"id": "abc", "name": "<demo>"}
        result = {
            "firebase": {"results": [{"projectId": "abc", "displayName": "<demo>"}]},
            "railway": {"data": {"projects": {"edges": [{"node": row}]}}},
            "neon": {"projects": [row]},
        }
        return httpx.Response(200, json=result[kind])

    monkeypatch.setattr(
        cloud, "client", lambda: httpx.Client(transport=httpx.MockTransport(respond))
    )
    assert owner.get(url).status_code == 200
    start = owner.post(endpoint, json={"action": "start"})
    parsed = urlsplit(start.json()["url"])
    q = parse_qs(parsed.query)
    assert q["scope"] == [provider.scope] and q["code_challenge_method"] == ["S256"]
    cb = f"/api/v1/connections/{kind}/callback"
    params = {"state": q["state"][0], "code": "local"}
    assert (
        owner.get(
            cb, params={"state": "wrong", "code": "local"}, follow_redirects=False
        ).status_code
        == 409
    )
    assert not requests
    assert owner.get(cb, params=params, follow_redirects=False).headers["location"] == url
    assert owner.get(cb, params=params, follow_redirects=False).status_code == 409

    def page():
        html = owner.get(url).text
        assert access not in html and "<demo>" not in html and "&lt;demo&gt;" in html
        return html, re.search(f'data-kind="{kind}" data-generation="([^"]+)"', html)[1]

    html, generation = page()
    assert "Confirm project" in html and "Connected ·" not in html
    action = {"generation": generation, "action": "select", "choice": "unknown"}
    assert owner.post(endpoint, json=action).status_code == 409
    action["choice"] = "abc"
    assert owner.post(endpoint, json=action).status_code == 200
    assert owner.post(endpoint, json=action).status_code == 409
    html, generation = page()
    assert "Connected ·" in html
    assert (
        owner.post(endpoint, json={"generation": generation, "action": "check"}).status_code == 200
    )
    with transaction() as conn:
        assert access.encode() not in conn.scalar(sa.select(cloud_connections.c.sealed))
    if revoked:
        monkeypatch.setattr(cloud, "discover", lambda *_: {})
        result = owner.post(endpoint, json={"generation": page()[1], "action": "check"})
        assert result.status_code == 503
        assert "Connected ·" not in owner.get(url).text
        return
    assert (
        owner.post(endpoint, json={"generation": page()[1], "action": "disconnect"}).status_code
        == 200
    )
    assert "Connected ·" not in owner.get(url).text
    assert len(requests) == 4


def test_owner_only_and_disabled(project, client_factory, settings_override):
    owner, url = project
    member = client_factory("member")
    add_member(owner.me["memberships"][0]["organization"]["id"], member.me["user"]["id"], "member")
    assert member.get(url).status_code == 403
    assert member.post(url + "/firebase", json={"action": "start"}).status_code == 403
    settings_override(connector_client_ids="{}")
    assert "Unavailable on this server" in owner.get(url).text
    assert owner.post(url + "/neon", json={"action": "start"}).status_code == 503


def test_cancel_during_provider_exchange_cannot_restore_access(project, monkeypatch):
    owner, url = project
    start = owner.post(url + "/firebase", json={"action": "start"})
    state = parse_qs(urlsplit(start.json()["url"]).query)["state"][0]
    with transaction() as conn:
        generation = conn.scalar(sa.select(cloud_connections.c.generation))

    def revoke(*args):
        result = owner.post(
            url + "/firebase", json={"action": "disconnect", "generation": generation}
        )
        assert result.status_code == 200
        return {"abc": "Notes"}

    monkeypatch.setattr(cloud, "exchange", lambda *_: (secrets.token_urlsafe(), 600))
    monkeypatch.setattr(cloud, "discover", revoke)
    result = owner.get(
        "/api/v1/connections/firebase/callback",
        params={"state": state, "code": "local"},
        follow_redirects=False,
    )
    assert result.status_code == 409
    with transaction() as conn:
        assert conn.scalar(sa.select(cloud_connections.c.generation)) is None


@pytest.mark.parametrize("kind", cloud.PROVIDERS)
def test_reject_broader_grant(project, kind, monkeypatch):
    def respond(request):
        return httpx.Response(
            200,
            json={
                "access_token": secrets.token_urlsafe(),
                "token_type": "Bearer",
                "scope": cloud.PROVIDERS[kind].scope + " extra:write",
            },
        )

    monkeypatch.setattr(
        cloud, "client", lambda: httpx.Client(transport=httpx.MockTransport(respond))
    )
    with pytest.raises(cloud.Unavailable):
        cloud.exchange(kind, "code", "local")
