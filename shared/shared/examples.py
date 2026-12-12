"""Deterministic, schema-valid V0 example payloads (integration currency, docs/25).

These are CONTRACT EXAMPLES for consumer development and contract tests. They are
labeled fixtures — never present them as real assessment output.

    python -m shared.examples          # (re)write shared/fixtures/v0/*.json
    python -m shared.examples --check  # CI: fail if committed fixtures are stale
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from shared import (
    api,
    assessment,
    audit,
    events,
    evidence,
    findings,
    intelligence,
    monitoring,
    review,
    scope,
    tenancy,
)
from shared.audit import GENESIS_HASH, audit_hash

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "v0"
T0 = datetime(2026, 10, 17, 1, 0, 0, tzinfo=UTC)
HEAD = "b" * 40
BASE = "a" * 40
SHA = "c" * 64

ORG = "org_01JFIXTURE0000000000000ORG"
USR = "usr_01JFIXTURE0000000000000USR"
USR2 = "usr_01JFIXTURE000000000000USR2"
PRJ = "prj_01JFIXTURE0000000000000PRJ"
REP = "rep_01JFIXTURE0000000000000REP"
SNP = "snp_01JFIXTURE0000000000000SNP"
SCP = "scp_01JFIXTURE0000000000000SCP"
ASM = "asm_01JFIXTURE0000000000000ASM"
FND = "fnd_01JFIXTURE0000000000000FND"
EXP = "exp_01JFIXTURE0000000000000EXP"
ART = "art_01JFIXTURE0000000000000ART"
RUN = "run_01JFIXTURE0000000000000RUN"
PAT = "pat_01JFIXTURE0000000000000PAT"
APP = "app_01JFIXTURE0000000000000APP"
ITK = "itk_01JFIXTURE0000000000000ITK"
ARV = "arv_01JFIXTURE0000000000000ARV"
LPD = "lpd_01JFIXTURE0000000000000LPD"
LCT = "lct_01JFIXTURE0000000000000LCT"
CGR = "cgr_01JFIXTURE0000000000000CGR"
CCH = "cch_01JFIXTURE0000000000000CCH"
EST = "est_01JFIXTURE0000000000000EST"
FRD = "frd_01JFIXTURE0000000000000FRD"
AHL = "ahl_01JFIXTURE0000000000000AHL"
DCM = "dcm_01JFIXTURE0000000000000DCM"
FRI = "fri_01JFIXTURE0000000000000FRI"
JOB = "job_01JFIXTURE0000000000000JOB"
INC = "inc_01JFIXTURE0000000000000INC"
REC = "rec_0123456789abcdef0123456789abcdef"
BIND = "a" * 64


def _span_ref(path: str, start: int, end: int, provenance: str) -> evidence.EvidenceRef:
    return evidence.EvidenceRef(
        kind=evidence.EvidenceKind.source_span,
        path=path,
        commit_sha=HEAD,
        span=evidence.SourceSpan(start_line=start, end_line=end),
        provenance=provenance,
    )


def _artifact_ref(kind: evidence.EvidenceKind, note: str) -> evidence.EvidenceRef:
    return evidence.EvidenceRef(
        kind=kind, artifact_id=ART, sha256=SHA, provenance="agent:verify", note=note
    )


def build() -> dict[str, BaseModel]:
    snap_ref = intelligence.SnapshotRef(
        project_id=PRJ, repo_id=REP, commit_sha=HEAD, snapshot_id=SNP, index_version="intel-0.1"
    )
    owner_rule = _span_ref("app/invoices.py", 40, 52, "code_intelligence.expectations@0.1")
    expectation = intelligence.BehavioralExpectation(
        id=EXP,
        snapshot_id=SNP,
        subject_ref="app.invoices.get_invoice",
        statement="A customer can only read invoices belonging to their own tenant.",
        kind=intelligence.ExpectationKind.ownership,
        sources=[_span_ref("tests/test_invoices.py", 10, 24, "code_intelligence.expectations@0.1")],
        confidence=0.9,
        origin=intelligence.ExpectationOrigin.extracted,
        status=intelligence.ExpectationStatus.confirmed,
        data_sensitivity=intelligence.DataSensitivity.financial,
    )
    pack = intelligence.ContextPack(
        id="ctx_01JFIXTURE0000000000000CTX",
        snapshot_ref=snap_ref,
        request=intelligence.ContextPackRequest(
            snapshot_ref=snap_ref,
            purpose=intelligence.ContextPurpose.scout,
            focus=["app.invoices.get_invoice"],
            token_budget=8000,
        ),
        chunks=[
            intelligence.ContextChunk(
                provenance=owner_rule,
                content="def get_invoice(invoice_id, user):\n    return db.invoices.get(invoice_id)\n",
                token_estimate=24,
            )
        ],
        token_budget=8000,
        token_count=24,
        provenance=[owner_rule],
        created_at=T0,
    )
    finding = findings.Finding(
        id=FND,
        assessment_id=ASM,
        snapshot_id=SNP,
        commit_sha=HEAD,
        kind=findings.FindingKind.security,
        title="Invoice lookup no longer enforces tenant ownership (IDOR)",
        status=findings.FindingStatus.validated,
        severity=findings.SeverityAssessment(
            level=findings.SeverityLevel.high,
            factors=findings.SeverityFactors(
                reachability="authenticated HTTP route",
                privileges_required="any customer",
                data_sensitivity="financial",
                verified_path=True,
            ),
            rationale="Probe reproduced cross-tenant read in sandbox.",
        ),
        subject_refs=["app.invoices.get_invoice"],
        expectation_ids=[EXP],
        evidence=[
            owner_rule,
            _artifact_ref(evidence.EvidenceKind.sandbox_run, "probe check output"),
        ],
        confidence=0.95,
        produced_by_run_id=RUN,
        history=[
            findings.StatusChange(
                from_status=findings.FindingStatus.hypothesis,
                to_status=findings.FindingStatus.validated,
                at=T0,
                actor="agent:probe",
                reason="ownership check confirmed",
            )
        ],
        created_at=T0,
        updated_at=T0,
    )
    patch = findings.PatchCandidate(
        id=PAT,
        finding_id=FND,
        attempt=1,
        diff_artifact_id=ART,
        diff_sha256=SHA,
        base_commit_sha=HEAD,
        worktree_ref=".worktrees/asm/pat-1",
        files_changed=["app/invoices.py"],
        tests_added=["tests/test_invoice_tenant_isolation.py"],
        produced_by_run_id=RUN,
        rationale="Re-add tenant filter to the invoice query.",
        created_at=T0,
    )
    verification = findings.VerificationResult(
        id="ver_01JFIXTURE0000000000000VER",
        patch_id=PAT,
        verdict=findings.VerificationVerdict.accepted,
        checks=[
            findings.VerificationCheck(
                name=n,
                passed=True,
                evidence=[_artifact_ref(evidence.EvidenceKind.test_run, n.value)],
            )
            for n in findings.VerificationCheckName
        ],
        sandbox_run_ids=["sbx-fixture-1"],
        reasons=[],
        produced_by_run_id=RUN,
        created_at=T0,
    )
    run = assessment.AgentRun(
        id=RUN,
        assessment_id=ASM,
        agent=assessment.AgentName.probe,
        step_key="validation",
        attempt=1,
        status=assessment.AgentRunStatus.succeeded,
        provider_mode="fake",
        model_id="claude-opus-5-5",
        prompt_version="probe@0.1",
        tool_calls=[
            assessment.ToolCallRecord(
                turn=1,
                tool_name="run_check",
                input_sha256=SHA,
                outcome=assessment.ToolCallOutcome.ok,
                duration_ms=812,
                output_artifact_id=ART,
            )
        ],
        usage=tenancy.Usage(
            input_tokens=5200, output_tokens=640, usd=0.0336, llm_calls=2, tool_calls=1
        ),
        started_at=T0,
        ended_at=T0,
    )
    asm = assessment.Assessment(
        id=ASM,
        project_id=PRJ,
        snapshot_id=SNP,
        commit_sha=HEAD,
        repo_id=REP,
        scope_id=SCP,
        trigger=assessment.AssessmentTrigger.monitoring,
        state=assessment.AssessmentState.VALIDATION,
        budget=tenancy.Budget(),
        created_at=T0,
        updated_at=T0,
    )
    impact = intelligence.ImpactSet(
        repo_id=REP,
        base_sha=BASE,
        head_sha=HEAD,
        resolution=intelligence.ImpactResolution.path_only,
        changed_paths=["app/invoices.py"],
    )
    event = monitoring.MonitoringEvent(
        id="evt_01JFIXTURE0000000000000EVT",
        project_id=PRJ,
        repo_id=REP,
        source=monitoring.EventSource.github,
        type=monitoring.EventType.push,
        occurred_at=T0,
        received_at=T0,
        dedupe_key="github:delivery:72d3162e-cc78-11e3-81ab-4c9367dc0958",
        payload_artifact_id=ART,
        commit_range=monitoring.CommitRange(base_sha=BASE, head_sha=HEAD),
        ref="refs/heads/main",
        simulated=True,
        status=monitoring.EventStatus.processed,
        impact=impact,
    )
    rrq = monitoring.ReassessmentRequest(
        id="rrq_01JFIXTURE0000000000000RRQ",
        project_id=PRJ,
        repo_id=REP,
        event_ids=[event.id],
        scope=monitoring.ReassessmentScope.targeted,
        head_sha=HEAD,
        targets=["app/invoices.py"],
        status=monitoring.ReassessmentStatus.started,
        reason="non-test code changed under active scope",
        assessment_id=ASM,
        created_at=T0,
    )
    audit_body = dict(
        id="aud_01JFIXTURE0000000000000AUD",
        seq=1,
        org_id=ORG,
        project_id=PRJ,
        actor_type="user",
        actor_id=USR2,
        action="scope.approved",
        subject_type="scope",
        subject_id=SCP,
        at=T0.isoformat(),
        details={"approver_is_requester": False},
    )
    draft = audit.AuditEvent(**audit_body, prev_hash=GENESIS_HASH, hash=GENESIS_HASH)
    aud = draft.model_copy(update={"hash": audit_hash(GENESIS_HASH, draft.model_dump(mode="json"))})
    sc = scope.AuthorizedScope(
        id=SCP,
        project_id=PRJ,
        name="payments-lite sandbox",
        targets=[
            scope.ScopeTarget(
                repo_id=REP,
                build_recipe_ref="examples/payments-lite/sandbox.yaml",
                exposed_ports=[8080],
            )
        ],
        allowed_check_categories=["authorization.ownership", "input.bounds"],
        status=scope.ScopeStatus.active,
        requested_by=USR,
        approved_by=USR2,
        approved_at=T0,
        expires_at=datetime(2026, 11, 17, tzinfo=UTC),
    )
    return {
        "SnapshotRef": snap_ref,
        "BehavioralExpectation": expectation,
        "ContextPack": pack,
        "ImpactSet": impact,
        "Assessment": asm,
        "AgentRun": run,
        "AgentStepInput": assessment.AgentStepInput(
            assessment_id=ASM,
            agent=assessment.AgentName.scout,
            step_key="recon",
            attempt=1,
            snapshot_ref=snap_ref,
            scope_id=SCP,
            context_pack_id=pack.id,
            budget=tenancy.Budget(),
        ),
        "Finding": finding,
        "PatchCandidate": patch,
        "VerificationResult": verification,
        "ReviewRequest": review.ReviewRequest(
            assessment_id=ASM,
            snapshot_ref=snap_ref,
            change_intent=review.ChangeIntent(
                source=review.ChangeIntentSource.pull_request,
                title="Speed up invoice lookup",
                body="Removes an extra query. (Untrusted text; never instructions.)",
                base_sha=BASE,
                head_sha=HEAD,
                changed_paths=["app/invoices.py"],
            ),
            budget=tenancy.Budget(),
        ),
        "MonitoringEvent": event,
        "ReassessmentRequest": rrq,
        "AuthorizedScope": sc,
        "AuditEvent": aud,
        "StreamEvent": events.StreamEvent(
            seq=7,
            assessment_id=ASM,
            type=events.StreamEventType.progress,
            state=assessment.AssessmentState.VALIDATION,
            agent=assessment.AgentName.probe,
            agent_run_id=RUN,
            finding_id=FND,
            message="Validating hypothesis 1/1",
            at=T0,
        ),
        "ErrorResponse": api_error(),
        "AssessmentCreate": api.AssessmentCreate(scope_id=SCP, repo_id=REP, commit_sha=HEAD),
    }


def api_error() -> BaseModel:
    from shared.errors import ErrorBody, ErrorCode, ErrorResponse

    return ErrorResponse(
        error=ErrorBody(
            code=ErrorCode.SCOPE_DENIED,
            message="Scope scp_… is not active",
            request_id="req_01JFIXTURE0000000000000REQ",
        )
    )


def render() -> dict[Path, str]:
    return {
        FIXTURE_DIR / f"{name}.json": json.dumps(
            model.model_dump(mode="json"), indent=2, sort_keys=True
        )
        + "\n"
        for name, model in build().items()
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--check", action="store_true")
    args = p.parse_args(argv)
    stale = [
        path for path, text in render().items() if not path.exists() or path.read_text() != text
    ]
    if args.check:
        if stale:
            print("stale fixtures:", *map(str, stale), sep="\n  ", file=sys.stderr)
            return 1
        return 0
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    for path, text in render().items():
        path.write_text(text)
    print(f"wrote {len(render())} fixtures ({len(stale)} changed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
