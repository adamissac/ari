"""Assessment readiness follows worker liveness even when the HTTP gate is optional."""

import pytest
import sqlalchemy as sa

from backend import llm
from backend.db import transaction, worker_heartbeats
from backend.worker_pool import Pool


@pytest.mark.parametrize(
    ("require_workers", "outage_code", "outage_status"),
    [("false", 200, "ready"), ("true", 503, "degraded")],
)
def test_idle_pool_stale_poll_and_recovery(
    client_factory, settings_override, monkeypatch, require_workers, outage_code, outage_status
) -> None:
    # Satisfy the other local capability checks without calling any providers.
    monkeypatch.setattr(llm, "TRANSPORT_OVERRIDE", lambda: llm.FakeTransport([]))
    settings_override(
        GITHUB_APP_ID="123",
        GITHUB_APP_PRIVATE_KEY_PATH="unused-test-path",
        SECURITY_SANDBOX="local-dev",
        WORKER_ON_DEMAND="true",
        WORKER_PROCESSES="3",
        READYZ_REQUIRE_WORKERS=require_workers,
    )
    client = client_factory()
    pool = Pool(max_workers=3)
    assert pool.tick() == 0
    with transaction() as conn:
        conn.execute(
            sa.update(worker_heartbeats)
            .where(worker_heartbeats.c.worker_id == pool.owner)
            .values(last_poll_at=sa.text("now() - interval '1 hour'"))
        )

    stale = client.get("/readyz")
    body = stale.json()
    assert (stale.status_code, body["status"]) == (outage_code, outage_status)
    assert body["workers"]["alive"] == 0
    assert body["capabilities_ready"] is False

    assert pool.tick() == 0
    recovered = client.get("/readyz")
    body = recovered.json()
    assert (recovered.status_code, body["status"]) == (200, "ready")
    assert body["workers"]["pool_alive"] is True
    assert body["capabilities_ready"] is True
