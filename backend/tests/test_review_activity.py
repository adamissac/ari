from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from helpers import setup_project

from backend.db import assessments, jobs, transaction


def test_recon_is_not_proof_of_worker_activity(client_factory):
    alice, bob = client_factory("alice"), client_factory("bob")
    ids = setup_project(alice, bob)
    sha = "66f556a3ca9e4fc625d845d94c74b62ed126a3b5"
    created = alice.post(
        f"/api/v1/projects/{ids['project']}/assessments",
        json={"scope_id": ids["scope"], "repo_id": ids["repo"], "commit_sha": sha},
    ).json()["assessment"]
    aid = created["id"]
    path = f"/api/v1/assessments/{aid}/activity"
    assert client_factory("outside").get(path).status_code in (403, 404)
    assert alice.get(path).json() == {"activity": "queued"}
    old = datetime.now(UTC) - timedelta(minutes=15)
    doc = {**created, "state": "RECON", "updated_at": old.isoformat()}
    with transaction() as conn:
        conn.execute(
            assessments.update()
            .where(assessments.c.id == aid)
            .values(state="RECON", updated_at=old, doc=doc)
        )
    assert alice.get(f"/api/v1/assessments/{aid}").json()["assessment"]["state"] == "RECON"
    page = alice.get(f"/api/v1/projects/{ids['project']}/assessments?repo_id={ids['repo']}").json()
    assert page["items"][0]["commit_sha"] == sha and page["items"][0]["state"] == "RECON"
    for status, seconds, expected in [
        ("running", 50, "leased"),
        ("running", -1, "stale"),
        ("dead", -1, "dead"),
    ]:
        with transaction() as conn:
            conn.execute(
                jobs.update()
                .where(jobs.c.payload["assessment_id"].astext == aid)
                .values(
                    status=status,
                    heartbeat_at=sa.func.now(),
                    lease_owner="fixture",
                    lease_expires_at=sa.func.now() + timedelta(seconds=seconds),
                )
            )
        assert alice.get(path).json() == {"activity": expected}
    with transaction() as conn:
        conn.execute(
            assessments.update()
            .where(assessments.c.id == aid)
            .values(state="FAILED", doc={**doc, "state": "FAILED"})
        )
    assert alice.get(path).json() == {"activity": "failed"}
