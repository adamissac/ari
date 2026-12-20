"""Boot recovery against local webhook receipts and a simulated GitHub delivery list."""

from datetime import datetime, timedelta
from unittest.mock import patch

import httpx
import sqlalchemy as sa
from helpers import post_webhook

from backend import redeliver
from backend.db import transaction, webhook_deliveries


def test_boot_checks_retained_and_concurrent_receipts_after_listing(client_factory) -> None:
    client = client_factory()

    def receive(guid: str) -> None:
        response = post_webhook(client, {"zen": guid}, event="ping", delivery=guid)
        assert response.status_code == 202 and response.json()["accepted"]

    receive("older-receipt")
    with transaction() as conn:
        conn.execute(
            sa.update(webhook_deliveries)
            .where(webhook_deliveries.c.delivery_id == "older-receipt")
            .values(received_at=sa.func.now() - timedelta(hours=25))
        )

    def list_attempts(*, since: datetime) -> list[dict[str, object]]:
        # A timeout can reach GitHub even when the API commits the receipt during pagination.
        receive("during-listing")
        recent = (since + timedelta(hours=1)).isoformat()
        return [
            {"guid": guid, "id": i, "status_code": 502, "delivered_at": recent}
            for i, guid in enumerate(("older-receipt", "during-listing", "missing-receipt"), 1)
        ]

    with (
        patch("backend.redeliver.httpx.get", return_value=httpx.Response(200)),
        patch("backend.github.GitHubApp") as app,
    ):
        app.return_value.hook_deliveries.side_effect = list_attempts
        assert redeliver.main() == 0
        app.return_value.redeliver.assert_called_once_with(3)


def test_boot_stops_before_contacting_github_when_api_stays_down() -> None:
    with (
        patch("backend.redeliver.httpx.get", return_value=httpx.Response(503)),
        patch("backend.redeliver.time"),
        patch("backend.github.GitHubApp") as app,
    ):
        assert redeliver.main() == 1
        app.assert_not_called()
