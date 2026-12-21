"""Claiming a repository another project holds: the claimant ends up with it live."""

from __future__ import annotations

import sqlalchemy as sa

from backend.api import github_repos
from backend.db import audit_events, repositories, transaction

REPO = "acme/claimed"


def _project(client, name="p"):
    r = client.post("/api/v1/projects", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _github_says_admin(monkeypatch):
    # GitHub is the authority on who may claim; the tests stand in for its live answers.
    monkeypatch.setattr(github_repos, "can_connect", lambda *a, **k: True)
    monkeypatch.setattr(github_repos, "verify_installation_access", lambda *a, **k: None)
    monkeypatch.setattr(github_repos, "verify_user_access", lambda *a, **k: None)


def _claim(client, pid):
    return client.post(
        f"/api/v1/projects/{pid}/repositories/claim",
        json={"full_name": REPO, "installation_id": 7, "default_branch": "main"},
    )


def _rows():
    with transaction() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sa.select(repositories).where(repositories.c.full_name == REPO)
            ).mappings()
        ]


def _connect(client, pid):
    r = client.post(
        f"/api/v1/projects/{pid}/repositories", json={"full_name": REPO, "installation_id": None}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_claiming_back_a_repository_reactivates_this_projects_own_row(client_factory, monkeypatch):
    """Live 2026-12-21: the test project had lost its repository to another project's claim.
    Claiming it back parked the other project's row and then refused with "reconnect it
    instead", leaving the repository connected to no project."""
    alice, bob = client_factory("alice"), client_factory("bob")
    alice_pid, bob_pid = _project(alice), _project(bob)
    alice_rid = _connect(alice, alice_pid)
    _github_says_admin(monkeypatch)
    assert _claim(bob, bob_pid).status_code == 201  # Bob takes it over; Alice's row is parked

    back = _claim(alice, alice_pid)

    assert back.status_code == 201, back.text
    assert back.json()["id"] == alice_rid  # her history, findings and settings come back
    live = [r for r in _rows() if r["disconnected_at"] is None]
    assert [(r["id"], r["project_id"]) for r in live] == [(alice_rid, alice_pid)]
    assert live[0]["installation_id"] == 7
    with transaction() as conn:
        actions = {
            (pid, doc["action"])
            for pid, doc in conn.execute(sa.select(audit_events.c.project_id, audit_events.c.doc))
        }
    assert (bob_pid, "repository.claimed_away") in actions
    assert (alice_pid, "repository.reconnected") in actions


def test_claiming_a_repository_new_to_this_project_connects_it(client_factory, monkeypatch):
    alice, bob = client_factory("alice"), client_factory("bob")
    alice_pid, bob_pid = _project(alice), _project(bob)
    _connect(alice, alice_pid)
    _github_says_admin(monkeypatch)

    taken = _claim(bob, bob_pid)

    assert taken.status_code == 201, taken.text
    live = [r for r in _rows() if r["disconnected_at"] is None]
    assert [r["project_id"] for r in live] == [bob_pid]
    assert len(_rows()) == 2  # Alice's row stays as history


def test_a_claim_github_does_not_back_changes_nothing(client_factory, monkeypatch):
    alice, bob = client_factory("alice"), client_factory("bob")
    alice_pid, bob_pid = _project(alice), _project(bob)
    _connect(alice, alice_pid)
    monkeypatch.setattr(github_repos, "can_connect", lambda *a, **k: False)

    refused = _claim(bob, bob_pid)

    assert refused.status_code == 403
    live = [r for r in _rows() if r["disconnected_at"] is None]
    assert [r["project_id"] for r in live] == [alice_pid]
