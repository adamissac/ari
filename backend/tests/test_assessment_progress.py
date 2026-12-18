"""A resumed progress stream must deliver the same saved events as a reload."""

from __future__ import annotations

import json

import pytest
import sqlalchemy as sa
from helpers import HEAD, setup_project

from backend.api import routes
from backend.db import assessments, transaction
from backend.host import emit_event
from shared.assessment import Assessment, AssessmentState
from shared.base import utcnow
from shared.events import StreamEventType
from shared.ids import IdPrefix, new_id


def _saved_assessment(ids: dict[str, str]) -> Assessment:
    now = utcnow()
    row = {
        "id": new_id(IdPrefix.asm),
        "project_id": ids["project"],
        "repo_id": ids["repo"],
        "scope_id": ids["scope"],
        "commit_sha": HEAD,
        "trigger": "manual",
        "state": "REPORTING",
    }
    assessment = Assessment.model_validate(
        {**row, "budget": {}, "created_at": now, "updated_at": now}
    )
    with transaction() as conn:
        conn.execute(sa.insert(assessments).values(**row, doc=assessment.model_dump(mode="json")))
        emit_event(conn, assessment.id, StreamEventType.progress, "Saving report")
    return assessment


@pytest.mark.parametrize(
    ("state", "event_type"),
    [
        (AssessmentState.COMPLETED, StreamEventType.completed),
        (AssessmentState.FAILED, StreamEventType.failed),
        (AssessmentState.CANCELLED, StreamEventType.failed),
        (AssessmentState.BUDGET_EXHAUSTED, StreamEventType.failed),
    ],
)
def test_terminal_commit_after_empty_poll(client_factory, monkeypatch, state, event_type) -> None:
    alice = client_factory("alice")
    assessment = _saved_assessment(setup_project(alice, client_factory("bob"), approve=False))
    url = f"/api/v1/assessments/{assessment.id}"
    read_events = routes._events_after

    def read_then_finish(assessment_id: str, after: int, limit: int = 500):
        rows = read_events(assessment_id, after, limit)
        if not rows and after == 1:
            # Commit the final state and both events together, just after the empty
            # read. The stream has already seen event 1 on its previous connection.
            now = utcnow()
            final = assessment.model_copy(
                update={"state": state, "updated_at": now, "completed_at": now}
            )
            with transaction() as conn:
                conn.execute(
                    sa.update(assessments)
                    .where(assessments.c.id == assessment_id)
                    .values(state=state.value, doc=final.model_dump(mode="json"))
                )
                emit_event(conn, assessment_id, StreamEventType.state_changed, "Done", state=state)
                emit_event(conn, assessment_id, event_type, state.value, state=state)
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(routes, "_events_after", read_then_finish)
        stream = alice.get(f"{url}/events", headers={"Last-Event-ID": "1"})

    assert stream.status_code == 200
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert alice.get(url).json()["assessment"]["state"] == state.value
    saved = alice.get(f"{url}/events/log?after=1").json()["items"]
    assert [event["seq"] for event in saved] == [2, 3]
    lines = stream.text.splitlines()
    assert [line for line in lines if line.startswith("id: ")] == ["id: 2", "id: 3"]
    assert [json.loads(line[6:]) for line in lines if line.startswith("data: ")] == saved
    caught_up = alice.get(f"{url}/events?after=3")
    assert caught_up.status_code == 200
    assert "data:" not in caught_up.text
