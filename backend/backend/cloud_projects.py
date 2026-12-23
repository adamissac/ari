"""OAuth code flow and read-only project metadata. Never fetch rows or service variables."""

import base64
import hashlib
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from backend.settings import get_settings


@dataclass(frozen=True)
class Provider:
    label: str
    authorize: str
    token: str
    scope: str
    endpoint: str


PROVIDERS = {
    "firebase": Provider(
        "Firebase",
        "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token",
        "https://www.googleapis.com/auth/firebase.readonly",
        "https://firebase.googleapis.com/v1beta1/projects",
    ),
    "railway": Provider(
        "Railway",
        "https://backboard.railway.com/oauth/auth",
        "https://backboard.railway.com/oauth/token",
        "project:viewer",
        "https://backboard.railway.com/graphql/v2",
    ),
    "neon": Provider(
        "Neon",
        "https://oauth2.neon.tech/oauth2/auth",
        "https://oauth2.neon.tech/oauth2/token",
        "urn:neoncloud:projects:read",
        "https://console.neon.tech/api/v2/projects",
    ),
}


class Unavailable(Exception):
    pass


def credentials(kind: str) -> tuple[str, str]:
    s = get_settings()
    client = s.connector_client_ids.get(kind)
    secret = s.connector_client_secrets.get(kind)
    if not client or not secret or not secret.get_secret_value():
        raise Unavailable
    return client, secret.get_secret_value()


def callback(kind: str) -> str:
    return get_settings().frontend_origin.rstrip("/") + "/api/v1/connections/" + kind + "/callback"


def authorize(kind: str, state: str, verifier: str) -> str:
    provider = PROVIDERS[kind]
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    query = {
        "client_id": credentials(kind)[0],
        "response_type": "code",
        "redirect_uri": callback(kind),
        "state": state,
        "scope": provider.scope,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    }
    if kind in ("firebase", "railway"):
        query["prompt"] = "consent"
    return provider.authorize + "?" + urlencode(query)


def client() -> httpx.Client:
    return httpx.Client(timeout=10, follow_redirects=False, trust_env=False)


def data(response: httpx.Response) -> dict:
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or result.get("errors") or result.get("error"):
        raise Unavailable
    return result


def exchange(kind: str, code: str, verifier: str) -> tuple[str, int]:
    provider = PROVIDERS[kind]
    cid, secret = credentials(kind)
    body = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": callback(kind),
        "code_verifier": verifier,
    }
    auth = None
    if kind == "railway":
        auth = (cid, secret)
    else:
        body.update(client_id=cid, client_secret=secret)
    with client() as c:
        token = data(
            c.post(provider.token, data=body, auth=auth)
            if auth
            else c.post(provider.token, data=body)
        )
    scope = token.get("scope", provider.scope)
    access = token.get("access_token")
    ttl = token.get("expires_in", 3600)
    if (
        not isinstance(scope, str)
        or set(scope.split()) != {provider.scope}
        or not isinstance(access, str)
        or not access.strip()
        or str(token.get("token_type")).lower() != "bearer"
        or type(ttl) is not int
        or ttl <= 0
    ):
        raise Unavailable
    return access, min(ttl, 3600)


def discover(kind: str, access: str) -> dict[str, str]:
    endpoint = PROVIDERS[kind].endpoint
    headers = {"Authorization": "Bearer " + access}
    with client() as c:
        if kind == "railway":
            result = data(
                c.post(
                    endpoint,
                    headers=headers,
                    json={"query": "query { projects { edges { node { id name } } } }"},
                )
            )
            rows = [edge["node"] for edge in result["data"]["projects"]["edges"]]
        else:
            result = data(
                c.get(
                    endpoint,
                    headers=headers,
                    params={"pageSize": 100} if kind == "firebase" else {"limit": 100},
                )
            )
            rows = result.get("results" if kind == "firebase" else "projects", [])
    choices = {}
    for row in rows:
        identifier = row["projectId" if kind == "firebase" else "id"]
        label = row.get("displayName" if kind == "firebase" else "name") or identifier
        if (
            not isinstance(identifier, str)
            or not 0 < len(identifier) <= 150
            or not isinstance(label, str)
            or identifier in choices
        ):
            raise Unavailable
        choices[identifier] = label[:120]
    return choices
