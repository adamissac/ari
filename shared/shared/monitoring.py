"""Monitoring events and reassessment requests (docs/10)."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from shared.base import CommitSha, ShortText, StrictModel, UtcDatetime
from shared.ids import (
    ArtifactId,
    AssessmentId,
    MonitoringEventId,
    ProjectId,
    ReassessmentRequestId,
    RepositoryId,
)
from shared.intelligence import ImpactSet


class EventSource(StrEnum):
    github = "github"
    runtime = "runtime"
    internal = "internal"
    advisory = "advisory"


class EventType(StrEnum):
    push = "push"
    pull_request = "pull_request"
    log_anomaly = "log_anomaly"
    assessment_completed = "assessment_completed"
    advisory = "advisory"


class EventStatus(StrEnum):
    received = "received"
    processing = "processing"
    processed = "processed"
    ignored = "ignored"
    failed = "failed"


class CommitRange(StrictModel):
    base_sha: CommitSha | None = None
    head_sha: CommitSha


class MonitoringEvent(StrictModel):
    id: MonitoringEventId
    project_id: ProjectId
    repo_id: RepositoryId | None = None
    source: EventSource
    type: EventType
    occurred_at: UtcDatetime
    received_at: UtcDatetime
    dedupe_key: ShortText
    payload_artifact_id: ArtifactId | None = None
    commit_range: CommitRange | None = None
    ref: ShortText | None = Field(default=None, description="git ref, e.g. refs/heads/main")
    pr_number: int | None = Field(default=None, ge=1)
    simulated: bool = Field(
        default=False, description="True for replayed/fixture events; UI must label them"
    )
    test_event: bool = Field(
        default=False,
        description=(
            "True for owner-authorized onboarding test events. They traverse the real "
            "authenticated ingest channel (simulated stays False) but customer-facing "
            "views must label them unmistakably as tests."
        ),
    )
    status: EventStatus
    status_reason: ShortText | None = None
    impact: ImpactSet | None = None


class ReassessmentScope(StrEnum):
    full = "full"
    targeted = "targeted"
    regression_only = "regression_only"


class ReassessmentStatus(StrEnum):
    queued = "queued"
    coalesced = "coalesced"
    started = "started"
    blocked_no_scope = "blocked_no_scope"
    skipped = "skipped"


class ReassessmentRequest(StrictModel):
    id: ReassessmentRequestId
    project_id: ProjectId
    repo_id: RepositoryId
    event_ids: list[MonitoringEventId] = Field(min_length=1)
    scope: ReassessmentScope
    head_sha: CommitSha
    targets: list[ShortText] = Field(default_factory=list)
    status: ReassessmentStatus
    reason: ShortText
    assessment_id: AssessmentId | None = None
    created_at: UtcDatetime


# --------------------------------------------------------------- runtime signals (docs/10 "S")

RuntimeSource = Literal["runtime_demo", "replay", "simulated", "drill", "owned_staging"]
"""Provenance label. There is NO production telemetry source in MVP.

* ``owned_staging`` — authenticated counters from an owner-registered sandbox/owned_test
  app (Live Defense Phase 3). Simulated is false; never labelled as live replay.
* ``runtime_demo`` — sandboxed demo target (also authenticated when ingested with a
  valid token; kept for Phase 2 compatibility).
* ``replay`` / ``simulated`` — recorded or synthetic windows.
* ``drill`` — attack-drill synthetic counters (backend.simulated_attack).

Each source has its own scoring history, so a drill never becomes the baseline of a
real reporter.
"""

AUTHENTICATED_RUNTIME_SOURCES: frozenset[str] = frozenset({"owned_staging", "runtime_demo"})
"""Sources whose ingest events are labelled authenticated (``simulated=False``)."""
