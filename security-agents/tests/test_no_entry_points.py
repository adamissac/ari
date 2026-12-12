"""A repository with no recognised HTTP entry points (e.g. a JavaScript app) still gets its
functional review; only the security agents, which need an attack surface, are skipped."""

import shutil

from security_agents.checks.library import default_library
from security_agents.contracts import Budget
from security_agents.intel import LocalIntel
from security_agents.llm import FakeLLM, ProviderGateway
from security_agents.sandbox.driver import LocalProcessDriver
from security_agents.sandbox.workspace import SnapshotHandle, copy_tree
from security_agents.workflow import Orchestrator, OrchestratorConfig
from security_agents.workflow.states import AssessmentState

from .conftest import BUILD_RECIPE, PAYMENTS_LITE
from .test_contracts import TARGET_ID, live_scope


class NoEntryPoints:
    """The real index, minus its HTTP routes."""

    def __init__(self, inner):
        self._inner = inner

    def entry_points(self, *args, **kwargs):
        return []

    def __getattr__(self, name):
        return getattr(self._inner, name)


def test_no_entry_points_completes_with_functional_review_only(tmp_path):
    staging = tmp_path / "staging"
    copy_tree(PAYMENTS_LITE, staging)
    shutil.copy2(BUILD_RECIPE, staging / "build_recipe.json")
    snapshot = SnapshotHandle.from_directory(
        staging, tmp_path / "snapshot", snapshot_id="snp_noentry", repo_id="rep_noentry"
    )
    llm = FakeLLM({})  # no agent may call the model
    result = Orchestrator(
        OrchestratorConfig(
            assessment_id="asm_noentry",
            project_id="prj_noentry",
            org_id="org_noentry",
            scope=live_scope(),
            target_id=TARGET_ID,
            requested_by="usr_requester",
            budget=Budget(max_tokens=100_000, max_usd=1.0, max_wall_clock_s=300.0),
        ),
        intel=NoEntryPoints(LocalIntel(snapshot)),
        gateway=ProviderGateway(llm),
        driver=LocalProcessDriver(allow=True),
        library=default_library(),
        workdir=tmp_path / "work",
    ).run()
    assert result.state is AssessmentState.COMPLETED, (result.error_code, result.error_detail)
    states = result.state_log.states()
    assert AssessmentState.FUNCTIONAL_REVIEW.value in states  # the reviewer is started here
    assert result.runs == [] and result.findings == []
    assert any("security agents skipped" in note for *_, note in result.state_log.entries)


class JsEntryPointsOnly(NoEntryPoints):
    """The real index, with its routes relabelled as JavaScript handlers."""

    def entry_points(self, *args, **kwargs):
        return [
            e.model_copy(update={"path": "api/" + e.path.rsplit("/", 1)[-1].replace(".py", ".js")})
            for e in self._inner.entry_points(*args, **kwargs)
        ]


def test_js_only_entry_points_skip_with_a_precise_label(tmp_path):
    staging = tmp_path / "staging"
    copy_tree(PAYMENTS_LITE, staging)
    shutil.copy2(BUILD_RECIPE, staging / "build_recipe.json")
    snapshot = SnapshotHandle.from_directory(
        staging, tmp_path / "snapshot", snapshot_id="snp_jsentry", repo_id="rep_jsentry"
    )
    intel = JsEntryPointsOnly(LocalIntel(snapshot))
    assert intel.entry_points()
    result = Orchestrator(
        OrchestratorConfig(
            assessment_id="asm_jsentry",
            project_id="prj_jsentry",
            org_id="org_jsentry",
            scope=live_scope(),
            target_id=TARGET_ID,
            requested_by="usr_requester",
            budget=Budget(max_tokens=100_000, max_usd=1.0, max_wall_clock_s=300.0),
        ),
        intel=intel,
        gateway=ProviderGateway(FakeLLM({})),
        driver=LocalProcessDriver(allow=True),
        library=default_library(),
        workdir=tmp_path / "work",
    ).run()
    assert result.state is AssessmentState.COMPLETED, (result.error_code, result.error_detail)
    assert result.runs == [] and result.findings == []
    notes = [note for *_, note in result.state_log.entries]
    assert any("JavaScript/TypeScript HTTP entry points" in n and "skipped" in n for n in notes)


def test_node_recipe_on_a_driver_without_node_support_skips_with_a_label(tmp_path):
    import json

    from .test_node_recipe import recipe

    staging = tmp_path / "staging"
    copy_tree(PAYMENTS_LITE, staging)
    (staging / "build_recipe.json").write_text(json.dumps(recipe()))
    snapshot = SnapshotHandle.from_directory(
        staging, tmp_path / "snapshot", snapshot_id="snp_nodedrv", repo_id="rep_nodedrv"
    )

    class OtherDriver(LocalProcessDriver):
        name = "vercel-sandbox"

    result = Orchestrator(
        OrchestratorConfig(
            assessment_id="asm_nodedrv",
            project_id="prj_nodedrv",
            org_id="org_nodedrv",
            scope=live_scope(),
            target_id=TARGET_ID,
            requested_by="usr_requester",
            budget=Budget(max_tokens=100_000, max_usd=1.0, max_wall_clock_s=300.0),
        ),
        intel=LocalIntel(snapshot),
        gateway=ProviderGateway(FakeLLM({})),
        driver=OtherDriver(allow=True),
        library=default_library(),
        workdir=tmp_path / "work",
    ).run()
    assert result.state is AssessmentState.COMPLETED, (result.error_code, result.error_detail)
    assert result.runs == []
    notes = [note for *_, note in result.state_log.entries]
    assert any("not supported on the vercel-sandbox sandbox yet" in n for n in notes), notes


def test_vercel_node_support_is_opt_in(monkeypatch):
    from security_agents.tools.services import node_drivers

    monkeypatch.delenv("SECURITY_AGENTS_NODE_ON_VERCEL", raising=False)
    assert "vercel-sandbox" not in node_drivers()
    monkeypatch.setenv("SECURITY_AGENTS_NODE_ON_VERCEL", "1")
    assert "vercel-sandbox" in node_drivers()


def _supabase_app(root, sql=None):
    (root / "supabase" / "migrations").mkdir(parents=True)
    (root / "supabase" / "migrations" / "20250101000000_init.sql").write_text(
        sql
        or "create table public.notes (id uuid primary key, user_id uuid, body text);\n"
        "create table public.profiles (id uuid primary key);\n"
        "alter table public.profiles enable row level security;\n",
        encoding="utf-8",
    )
    (root / "package.json").write_text('{"dependencies": {"@supabase/supabase-js": "^2"}}', encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "ai.ts").write_text(
        "export const k = import.meta.env.VITE_OPENAI_API_KEY\n", encoding="utf-8"
    )


def _run_static_only(tmp_path, name, history=None, sql=None):
    staging = tmp_path / f"staging-{name}"
    staging.mkdir()
    _supabase_app(staging, sql)
    snapshot = SnapshotHandle.from_directory(
        staging, tmp_path / f"snapshot-{name}", snapshot_id=f"snp_{name}", repo_id="rep_supa"
    )
    kwargs = {} if history is None else {"history": history}
    return Orchestrator(
        OrchestratorConfig(
            assessment_id=f"asm_{name}",
            project_id="prj_supa",
            org_id="org_supa",
            scope=live_scope(),
            target_id=TARGET_ID,
            requested_by="usr_requester",
            budget=Budget(max_tokens=100_000, max_usd=1.0, max_wall_clock_s=300.0),
        ),
        intel=LocalIntel(snapshot),
        gateway=ProviderGateway(FakeLLM({})),  # no agent may call the model
        driver=LocalProcessDriver(allow=True),
        library=default_library(),
        workdir=tmp_path / f"work-{name}",
        **kwargs,
    ).run()


def test_a_supabase_app_without_routes_gets_flagged_static_findings(tmp_path):
    result = _run_static_only(tmp_path, "supa")
    assert result.state is AssessmentState.COMPLETED, (result.error_code, result.error_detail)
    assert result.runs == []  # still no agent ran and no model was called
    got = sorted((f.hypothesis.weakness_class, f.hypothesis.cited_spans[0].path) for f in result.findings)
    assert got == [("CWE-522", "src/ai.ts"), ("CWE-862", "supabase/migrations/20250101000000_init.sql")]
    for f in result.findings:
        assert f.status == "hypothesis"  # flagged, never confirmed without an executed check
        assert f.hypothesis.cited_spans[0].provenance == "static_analysis"
        assert "flagged, not confirmed" in f.hypothesis.rationale
    rls = next(f for f in result.findings if f.hypothesis.weakness_class == "CWE-862")
    assert "Drafted fix (not yet applied or proven)" in rls.hypothesis.rationale
    assert "alter table public.notes enable row level security;" in rls.hypothesis.rationale
    assert "(select auth.uid()) = user_id" in rls.hypothesis.rationale
    assert "finding.hypothesis" in [e.action for e in result.audit]
    assert any("static Supabase checks flagged 2" in note for *_, note in result.state_log.entries)


def test_a_refuted_static_finding_is_not_raised_again(tmp_path):
    from security_agents.intel import FindingsHistory, hypothesis_key

    refuted = hypothesis_key("CWE-862", "supabase/migrations/20250101000000_init.sql", "public.notes")
    result = _run_static_only(
        tmp_path, "refuted", history=FindingsHistory(records=[{"key": refuted, "outcome": "refuted"}])
    )
    assert [f.hypothesis.weakness_class for f in result.findings] == ["CWE-522"]


def test_a_table_without_an_owner_column_gets_no_drafted_fix(tmp_path):
    sql = "create table public.settings (id uuid primary key, value text);\n"
    result = _run_static_only(tmp_path, "noowner", sql=sql)
    rls = next(f for f in result.findings if f.hypothesis.weakness_class == "CWE-862")
    assert "No fix drafted: public.settings has no uuid owner column" in rls.hypothesis.rationale
    assert "Drafted fix" not in rls.hypothesis.rationale
