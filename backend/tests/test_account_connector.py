"""Real loopback HTTP and migrated Postgres, with a local GitHub provider."""

import secrets
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse

from backend import worker
from backend.github import sign, user_repositories
from backend.main import create_app


@contextmanager
def serve(app: FastAPI) -> Iterator[str]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.01)
            yield origin
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            assert not thread.is_alive()


def test_account_lifecycle_over_http(settings_override) -> None:
    provider = FastAPI()
    secret, access, installation = (secrets.token_urlsafe() for _ in range(3))
    token_response = {}
    account = {"id": 42, "login": "demo-owner"}
    listings = {
        "repositories": [{"full_name": "team/demo", "private": True, "default_branch": "trunk"}]
    }
    callback = ""

    @provider.get("/login/oauth/authorize")
    def authorize(client_id: str, redirect_uri: str, state: str):
        assert client_id == "local-client" and redirect_uri == callback
        return RedirectResponse(f"{callback}?state={state}&code=demo", status_code=302)

    @provider.post("/login/oauth/access_token")
    async def exchange(request: Request):
        form = parse_qs((await request.body()).decode())
        assert form["client_secret"] == [secret] and form["code"] == ["demo"]
        return {"access_token": access}

    @provider.get("/user")
    def user(request: Request):
        assert request.headers["authorization"] == f"Bearer {access}"
        return account

    @provider.get("/user/installations")
    def installations():
        return {"installations": [{"id": 7}]}

    @provider.get("/user/installations/7/repositories")
    def repos(request: Request):
        assert request.headers["authorization"] == f"Bearer {access}"
        return listings

    @provider.get("/users/{login}/installation", status_code=404)
    def personal(login: str):
        return {}

    @provider.post("/app/installations/7/access_tokens")
    async def app_token(request: Request):
        assert (await request.json())["permissions"] == {"contents": "read", "metadata": "read"}
        bearer = request.headers["authorization"].removeprefix("Bearer ")
        jwt.decode(bearer, signing_key.public_key(), algorithms=["RS256"], issuer="42")
        return token_response

    @provider.get("/installation/repositories")
    def selected(request: Request):
        assert request.headers["authorization"] == f"Bearer {installation}"
        return listings

    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = signing_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    with serve(provider) as github, serve(create_app()) as api:
        callback = api + "/api/v1/auth/github/callback"
        settings_override(
            github_oauth_client_id="local-client",
            github_oauth_client_secret=secret,
            github_api_url=github,
            github_web_url=github,
            api_base_url=api,
            github_app_id="42",
            github_webhook_secret=secret,
            github_app_private_key=key,
            github_app_private_key_path="",
            auth_dev_login_enabled="false",
        )
        with httpx.Client(base_url=api + "/api/v1/", trust_env=False) as client:

            def login():
                start = client.get("auth/github/login")
                assert start.status_code == 302
                assert urlsplit(start.headers["location"]).netloc == urlsplit(github).netloc
                redirect = client.get(start.headers["location"])
                return client.get(redirect.headers["location"])

            def picker():
                response = client.get("github/repositories")
                assert response.status_code == 200
                return [item["full_name"] for item in response.json()["items"]]

            assert client.get("me").status_code == 401
            result = login()
            assert result.status_code == 302 and result.headers["location"].endswith("/connect")
            me = client.get("me").json()
            assert me["user"]["github_login"] == "demo-owner"
            assert len(me["memberships"]) == 1 and me["memberships"][0]["role"] == "owner"
            assert picker() == ["team/demo"]
            headers = {"X-CSRF-Token": me["csrf_token"]}
            project = client.post("projects", json={"name": "test workspace"}, headers=headers)
            assert project.status_code == 201
            url = f"projects/{project.json()['id']}/repositories"
            repo = {"full_name": "team/demo", "installation_id": 7, "default_branch": "trunk"}
            assert client.post(url, json=repo, headers=headers).status_code == 503
            token_response["token"] = installation
            saved = listings.pop("repositories")
            assert client.post(url, json=repo, headers=headers).status_code == 503
            listings["repositories"] = saved
            connected = client.post(url, json=repo, headers=headers)
            assert connected.status_code == 201
            rid = connected.json()["id"]
            assert client.get("github/repositories").json()["items"][0]["connected_repo_id"] == rid
            assert client.post("auth/logout").status_code == 403
            assert (
                client.post("auth/logout", headers={"X-CSRF-Token": me["csrf_token"]}).status_code
                == 204
            )
            assert (
                client.get("me").status_code == client.get("github/repositories").status_code == 401
            )

            account.pop("id")
            assert login().status_code == 401
            assert client.get("me").status_code == 401
            account.update(id=42, login="renamed-owner")
            listings.clear()
            assert login().status_code == 302
            renamed = client.get("me").json()
            assert renamed["user"]["id"] == me["user"]["id"]
            assert renamed["user"]["github_login"] == "renamed-owner"
            assert picker() == ["team/demo"]
            listings["repositories"] = []
            assert login().status_code == 302
            assert picker() == []

            raw = b'{"action":"deleted","installation":{"id":7}}'
            delivery = {
                "X-GitHub-Event": "installation",
                "X-GitHub-Delivery": "account-sync-1",
                "X-Hub-Signature-256": sign(secret.encode(), raw),
            }
            first = client.post("webhooks/github", content=raw, headers=delivery)
            assert first.status_code == 202
            again = client.post("webhooks/github", content=raw, headers=delivery)
            assert again.status_code == 200 and again.json()["duplicate"]
            assert worker.drain(kinds=["process_github_delivery"]) == [first.json()["job_id"]]
            assert client.get(f"repositories/{rid}").json()["installation_id"] is None
            status = client.get(f"repositories/{rid}/automation-status").json()
            assert "no_github_app" in {reason["code"] for reason in status["reasons"]}


@pytest.mark.parametrize(
    "data",
    [
        [],
        {},
        {"installations": [None]},
        {"installations": [], "total_count": 1},
        {"installations": [{"id": True}]},
    ],
)
def test_malformed_installation_page_cannot_replace_a_snapshot(data):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=data))
    with httpx.Client(base_url="https://github.invalid", transport=transport) as client:
        with pytest.raises(httpx.DecodingError):
            user_repositories("local", client=client)


def test_suspended_installations_are_removed():
    def handle(request):
        assert request.url.path == "/user/installations"
        return httpx.Response(
            200, json={"installations": [{"id": 7, "suspended_at": "2026-01-01"}]}
        )

    with httpx.Client(
        base_url="https://github.invalid", transport=httpx.MockTransport(handle)
    ) as client:
        assert user_repositories("local", client=client) == []


def test_missing_oauth_secret_fails_before_redirect(client_factory, settings_override):
    settings_override(github_oauth_client_id="local-client", github_oauth_client_secret="")
    assert (
        client_factory().get("/api/v1/auth/github/login", follow_redirects=False).status_code == 503
    )


def test_inconsistent_second_page_keeps_previous_snapshot():
    def handle(request):
        if request.url.path == "/user/installations":
            return httpx.Response(200, json={"installations": [{"id": 7}]})
        rows = [{"full_name": f"team/demo-{i}", "private": True} for i in range(100)]
        if request.url.params["page"] == "1":
            return httpx.Response(200, json={"total_count": 101, "repositories": rows})
        return httpx.Response(200, json={"total_count": 100, "repositories": []})

    with httpx.Client(
        base_url="https://github.invalid", transport=httpx.MockTransport(handle)
    ) as client:
        with pytest.raises(httpx.DecodingError, match="pagination"):
            user_repositories("local", client=client)
