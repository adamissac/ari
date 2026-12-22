"""Exercise GitHub duplicate-PR recovery entirely over a local mock transport."""

from types import SimpleNamespace

import httpx
import pytest

from backend.github import GitHubApp

REPO = "acme/notes"
HEAD = "ari/fix-notes"
BASE = "main"
WEB = "https://git.example"
URL = f"{WEB}/{REPO}/pull/42"


def _pr(**overrides):
    return {
        "state": "open",
        "number": 42,
        "html_url": URL,
        "head": {"ref": HEAD, "repo": {"full_name": REPO}},
        "base": {"ref": BASE, "repo": {"full_name": REPO}},
        **overrides,
    }


def _open(results, requests, message="A pull request already exists"):
    def respond(request):
        requests.append(request)
        if request.method == "POST":
            return httpx.Response(422, json={"message": message})
        return httpx.Response(200, json=results)

    with httpx.Client(
        base_url="https://api.example", transport=httpx.MockTransport(respond)
    ) as client:
        app = object.__new__(GitHubApp)
        app.settings = SimpleNamespace(github_web_url=WEB)
        app._client = client
        app.installation_token = lambda *_args, **_kwargs: "fixture"
        return app.open_pull_request(23, REPO, head=HEAD, base=BASE, title="Repair", body="Test")


def test_retry_finds_only_the_open_pr_for_the_intended_repository_and_branches():
    requests = []
    closed = _pr(state="closed", number=1, html_url=f"{WEB}/{REPO}/pull/1")
    correct = _pr(head={"ref": HEAD, "repo": {"full_name": "Acme/Notes"}})
    assert _open([closed, correct], requests) == URL
    assert [r.method for r in requests] == ["POST", "GET"]
    assert dict(requests[1].url.params) == {"head": f"acme:{HEAD}", "base": BASE, "state": "open"}


@pytest.mark.parametrize(
    "results",
    [
        [],
        {},
        [None],
        [_pr(state="closed")],
        [_pr(head={"ref": HEAD, "repo": None})],
        [_pr(head={"ref": HEAD, "repo": {"full_name": "other/notes"}})],
        [_pr(base={"ref": BASE, "repo": {"full_name": "acme/other"}})],
        [_pr(head={"ref": HEAD.upper(), "repo": {"full_name": REPO}})],
        [_pr(base={"ref": "preview", "repo": {"full_name": REPO}})],
        [_pr(html_url=None)],
        [_pr(html_url="https://other.example/acme/notes/pull/42")],
        [_pr(number=3)],
    ],
)
def test_recovery_rejects_mismatched_or_incomplete_responses(results):
    with pytest.raises(httpx.HTTPStatusError) as exc:
        _open(results, [])
    assert exc.value.response.status_code == 422


def test_unrelated_validation_error_does_not_trigger_recovery():
    requests = []
    with pytest.raises(httpx.HTTPStatusError):
        _open([_pr()], requests, message="Invalid head")
    assert [r.method for r in requests] == ["POST"]
