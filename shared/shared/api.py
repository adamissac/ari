"""HTTP request/response DTOs for backend ``/api/v1`` that are not entities themselves."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field, model_validator

from shared.assessment import AgentRun, Assessment
from shared.base import CommitSha, ShortText, StrictModel, UtcDatetime
from shared.findings import (
    AttackPath,
    Finding,
    HardeningRecommendation,
    Hypothesis,
    PatchCandidate,
    RemediationPlan,
    RootCause,
    ValidationResult,
    VerificationResult,
)
from shared.ids import FindingId, RepositoryId, ScopeId, SnapshotId
from shared.scope import ApprovalStatus, CheckCategory, ScopeTarget
from shared.standards import FindingStandards
from shared.tenancy import Budget, MemberRole, Organization, ProjectSettings, User


class HealthStatus(StrictModel):
    status: ShortText
    version: ShortText
    git_sha: ShortText | None = None
    schema_version: ShortText


class WorkerLiveness(StrictModel):
    """Live worker processes for /readyz (worker_heartbeats table).

    With on-demand workers (deploy/railway/start.sh, WORKER_ON_DEMAND) the pool starts a
    worker per waiting job and each leaves after WORKER_IDLE_EXIT_S, so any count from
    ``min_workers`` to ``max_workers`` is normal and ``expected`` is None."""

    alive: int = Field(description="live heartbeat rows, the on-demand pool's own row included")
    expected: int | None = Field(description="fixed worker count; None when workers scale")
    mode: ShortText | None = Field(default=None, description="on_demand | resident | None")
    min_workers: int | None = None
    max_workers: int | None = None
    pool_alive: bool | None = Field(
        default=None, description="on-demand pool polling the queue (None: no pool)"
    )
    busy: int
    queued_jobs: int
    running_jobs: int
    freshest_heartbeat_age_s: float | None
    required: bool


class LlmCapability(StrictModel):
    mode: ShortText = Field(description="live | fake | unavailable | host")
    model: ShortText
    configured: bool


class GithubCapability(StrictModel):
    app_configured: bool
    oauth_configured: bool
    webhook_secret_configured: bool
    verified: dict[str, Any] | None = None


class SandboxCapability(StrictModel):
    mode: ShortText
    configured: bool
    detail: ShortText = ""
    sdk_importable: bool | None = None
    daemon_reachable: bool | None = None


class ArtifactStoreCapability(StrictModel):
    writable: bool
    detail: ShortText = ""


class ReadinessCapabilities(StrictModel):
    """Can this deployment actually run an assessment, each dependency named separately."""

    llm: LlmCapability
    github: GithubCapability
    sandbox: SandboxCapability
    artifact_store: ArtifactStoreCapability
    anthropic_key_configured: bool


class ReadinessStatus(StrictModel):
    status: ShortText = Field(description="ready | degraded | not_ready")
    database: bool
    queue: bool
    workers: WorkerLiveness
    capabilities: ReadinessCapabilities
    capabilities_ready: bool
    llm_mode: ShortText = Field(description="live | fake | unavailable")
    github_app_configured: bool
    webhook_secret_configured: bool
    git_sha: ShortText | None = None
    schema_version: ShortText


class DiagnosticsReport(ReadinessStatus):
    """GET /diagnostics: readiness plus live verification (GitHub /app, sandbox SDK,
    migration head, queue counts, worker rows). Ops tooling; values are metadata only."""

    migrations: dict[str, Any]
    jobs: dict[str, int]
    worker_rows: list[dict[str, Any]]
    generated_at: ShortText


class MembershipView(StrictModel):
    organization: Organization
    role: MemberRole


class MeResponse(StrictModel):
    user: User
    memberships: list[MembershipView]
    csrf_token: ShortText


class DevLoginRequest(StrictModel):
    github_login: str = Field(pattern=r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
    display_name: ShortText | None = None


class ProjectCreate(StrictModel):
    name: ShortText = Field(min_length=1)
    org_id: str | None = Field(default=None, description="Defaults to caller's personal org")
    settings: ProjectSettings | None = None


class ProjectUpdate(StrictModel):
    name: ShortText | None = None
    settings: ProjectSettings | None = None


class RepositoryConnect(StrictModel):
    full_name: str = Field(pattern=r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+$")
    default_branch: ShortText = "main"
    installation_id: int | None = Field(default=None, ge=1)


class RepositoryUpdate(StrictModel):
    automatic_assessments: bool


SetupAnswer = bool | Annotated[str, Field(max_length=80)]


class RepositorySetupAnswers(StrictModel):
    """Answers to the eight repository setup questions; ``None`` means unanswered."""

    readiness: SetupAnswer | None = None
    strictness: SetupAnswer | None = None
    reviewChanges: SetupAnswer | None = None  # noqa: N815 - wire name shared with the UI
    comments: SetupAnswer | None = None
    watch: SetupAnswer | None = None
    scope: SetupAnswer | None = None
    delivery: SetupAnswer | None = None
    reviewStart: SetupAnswer | None = None  # noqa: N815 - wire name shared with the UI


class RepositorySetupUpdate(StrictModel):
    answers: RepositorySetupAnswers
    complete: bool = False


class RepositorySetup(StrictModel):
    """Server-saved setup walkthrough progress for one connected repository."""

    repo_id: RepositoryId
    answers: RepositorySetupAnswers = Field(default_factory=RepositorySetupAnswers)
    complete: bool = False
    completed_at: UtcDatetime | None = None
    updated_at: UtcDatetime | None = None


class AccessibleRepository(StrictModel):
    """A repository the signed-in user can reach through the GitHub App, and its Ari row."""

    full_name: str = Field(pattern=r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+$")
    installation_id: int = Field(ge=1)
    default_branch: ShortText
    private: bool
    connected_repo_id: RepositoryId | None = Field(
        default=None, description="The Ari repository row; kept after a disconnect as history"
    )
    disconnected: bool = Field(
        default=False, description="That row is disconnected: Ari reads nothing until reconnect"
    )


class AccessibleRepositoryList(StrictModel):
    """GET /github/repositories: the picker list and the App's install link."""

    items: list[AccessibleRepository]
    install_url: str | None = Field(default=None, pattern=r"^https://")
    live_checked: bool = Field(
        description="False: access is as of the last GitHub sign-in, not re-checked just now"
    )
    next_cursor: None = None


class AutomationReason(StrictModel):
    code: ShortText
    message: ShortText


class AutomationStatus(StrictModel):
    """Whether a new push or pull request on a repository would actually be reviewed.

    ``ready``: it would. ``off``: an owner switch is off. ``blocked``: enabled but it cannot
    run (no GitHub access, no approved scope, quota reached). ``reasons`` lists every gate
    that stops it, plus informational notes.
    """

    repo_id: RepositoryId
    state: Literal["ready", "off", "blocked"]
    reasons: list[AutomationReason] = Field(default_factory=list)
    resets_at: UtcDatetime | None = None


Count = Annotated[int, Field(ge=0)]


class UsageSummary(StrictModel):
    """GET /api/v1/usage: the signed-in user's organization's plan and what it has used.

    Paid plans reset each UTC calendar month (``period="month"``); Free is a one-off
    allowance (``period="ever"``). ``*_allowed`` null means the plan has no such limit (Free
    counts checks, not lines; paid plans count lines, not checks). ``checks_measuring`` checks
    are counted but their lines are not measured yet. ``limits_enforced`` false: usage is
    recorded but nothing is refused yet. ``message``: why a new check or fix would be refused,
    in plain words, or null.
    """

    org_id: ShortText
    plan: Literal["free", "starter", "pro", "team"]
    plan_label: ShortText
    period: Literal["month", "ever"]
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    lines_used: Count
    lines_allowed: Count | None
    checks_used: Count
    checks_allowed: Count | None
    checks_measuring: Count
    fixes_used: Count
    fixes_allowed: Count
    apps_used: Count
    apps_allowed: Count
    limits_enforced: bool
    message: ShortText | None = None


class RecipeRetryAccepted(StrictModel):
    """POST /repositories/{id}/recipe/retry: the proposal job queued, or the pending one joined."""

    job_id: ShortText
    queued: bool


class SnapshotCreate(StrictModel):
    commit_sha: CommitSha


class ScopeCreate(StrictModel):
    name: ShortText
    targets: list[ScopeTarget] = Field(min_length=1, max_length=8)
    allowed_check_categories: list[CheckCategory] = Field(default_factory=list)
    expires_at: UtcDatetime
    notes: ShortText | None = None


class ApprovalDecision(StrictModel):
    decision: ApprovalStatus
    reason: ShortText | None = None

    @model_validator(mode="after")
    def _final(self) -> ApprovalDecision:
        if self.decision is ApprovalStatus.pending:
            raise ValueError("decision must be approved or declined")
        return self


class AssessmentCreate(StrictModel):
    scope_id: ScopeId
    repo_id: RepositoryId
    commit_sha: CommitSha | None = None
    snapshot_id: SnapshotId | None = None
    budget: Budget | None = None


class AcceptRisk(StrictModel):
    reason: ShortText = Field(min_length=3)


class AssessmentDetail(StrictModel):
    assessment: Assessment
    agent_runs: list[AgentRun]
    findings: list[Finding]


class PatchDelivery(StrictModel):
    status: Literal["pending", "pr_opened", "pushed", "failed", "skipped"]
    reason: str | None = None
    url: str | None = None
    branch: str | None = None
    commit_sha: str | None = None
    at: datetime | None = None


class PatchView(StrictModel):
    patch: PatchCandidate
    verification: VerificationResult | None = None
    delivery: PatchDelivery | None = None


class WebhookAck(StrictModel):
    delivery_id: ShortText
    duplicate: bool
    accepted: bool
    job_id: str | None = None
    reason: ShortText | None = None


# ----------------------------------------------------- finding detail / report (0.8.0)


class HypothesisEntry(StrictModel):
    type: Literal["hypothesis"]
    record: Hypothesis


class ValidationResultEntry(StrictModel):
    type: Literal["validation_result"]
    record: ValidationResult


class AttackPathEntry(StrictModel):
    type: Literal["attack_path"]
    record: AttackPath


class RootCauseEntry(StrictModel):
    type: Literal["root_cause"]
    record: RootCause


class RemediationPlanEntry(StrictModel):
    type: Literal["remediation_plan"]
    record: RemediationPlan


class HardeningEntry(StrictModel):
    type: Literal["hardening"]
    record: HardeningRecommendation


FindingRecordEntry = Annotated[
    HypothesisEntry
    | ValidationResultEntry
    | AttackPathEntry
    | RootCauseEntry
    | RemediationPlanEntry
    | HardeningEntry,
    Field(discriminator="type"),
]


class FindingDetail(StrictModel):
    """``GET /findings/{id}``: the finding plus its typed evidence records, oldest first."""

    finding: Finding
    records: list[FindingRecordEntry]


class ReportFinding(StrictModel):
    finding: Finding
    patches: list[PatchView]


class ReportFindingStandards(StrictModel):
    finding_id: FindingId
    standards: FindingStandards | None = None


class ReportStandards(StrictModel):
    classification_only: Literal[True] = True
    findings: list[ReportFindingStandards]
    hardening: list[HardeningRecommendation]
    unscored_reason: ShortText


class AssessmentReport(StrictModel):
    """``GET /assessments/{id}/report``: assembled only from persisted records."""

    assessment: Assessment
    agent_runs: list[AgentRun]
    findings: list[ReportFinding]
    generated_at: UtcDatetime
    source: Literal["persisted records"] = "persisted records"
    standards: ReportStandards
