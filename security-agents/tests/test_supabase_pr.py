"""The fix pull request carries only proven fixes, each with its own migration timestamp."""

from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest

from security_agents.checks.supabase_fix import RlsFix, RlsProof
from security_agents.checks.supabase_pr import render_fix_pr


def _fix(table: str) -> RlsFix:
    return RlsFix(
        table, "user_id", f"supabase/migrations/20250302090001_ari_enable_rls_{table}.sql", f"-- {table}\n"
    )


def _proof(table: str, proven: bool) -> RlsProof:
    proof = RlsProof(
        proven=proven,
        table=table,
        before={
            "anon_reads": 2,
            "anon_updates": 2,
            "alice_updates_bobs_rows": 1,
            "alice_updates_own_rows": 1,
        },
        after={"anon_reads": 0, "anon_updates": 0, "alice_updates_bobs_rows": 0, "alice_updates_own_rows": 1},
        problems=[] if proven else ["after the fix anon can still read rows"],
    )
    proof._finish(_fix(table))
    return proof


def test_only_proven_fixes_go_in_and_unproven_ones_are_named() -> None:
    pr = render_fix_pr(
        [(_fix("notes"), _proof("notes", True)), (_fix("todos"), _proof("todos", False)),
         (_fix("posts"), _proof("posts", True))],
        head_sha="a" * 40,
    )  # fmt: skip
    assert pr is not None
    assert sorted(pr.files) == [
        "supabase/migrations/20250302090001_ari_enable_rls_notes.sql",
        "supabase/migrations/20250302090002_ari_enable_rls_posts.sql",
    ]
    assert "todos" not in "".join(pr.files) and "### Not included" in pr.body
    assert "`public.todos`: after the fix anon can still read rows" in pr.body
    assert "read **2** rows before, **0** after" in pr.body
    assert "The row's owner still can change their own row." in pr.body
    assert pr.title == "Ari: lock down public.notes, public.posts"


def test_nothing_proven_means_no_pull_request() -> None:
    assert render_fix_pr([(_fix("notes"), _proof("notes", False))], head_sha="a" * 40) is None


def test_no_owner_update_claim_when_updates_were_never_enabled() -> None:
    proof = _proof("notes", True)
    for state in (proof.before, proof.after):
        state["alice_updates_own_rows"] = 0
        state["alice_updates_bobs_rows"] = 0
    proof._finish(_fix("notes"))
    pr = render_fix_pr([(_fix("notes"), proof)], head_sha="b" * 40)
    assert pr is not None
    assert "can no longer" not in pr.body
    assert "changed another user's row" not in pr.body


def test_stale_evidence_cancels_the_entire_batch() -> None:
    fix = _fix("notes")
    proof = _proof("notes", True)
    valid = (_fix("posts"), _proof("posts", True))
    for changed in (
        replace(fix, sql=fix.sql + "-- edited\n"),
        replace(fix, owner_column="author_id"),
        replace(fix, path="different.sql"),
        _fix("profiles"),
    ):
        with pytest.raises(ValueError, match="Run the proof again"):
            render_fix_pr([valid, (changed, proof)], head_sha="a" * 40)
    proof.after["anon_reads"] = 1
    with pytest.raises(ValueError, match="Run the proof again"):
        render_fix_pr([(fix, proof)], head_sha="a" * 40)


def test_flag_alone_cannot_authorize_a_fix() -> None:
    with pytest.raises(ValueError, match="Run the proof again"):
        render_fix_pr([(_fix("notes"), RlsProof(True, "notes"))], head_sha="a" * 40)


def test_report_identifies_exact_sql_even_after_renumbering() -> None:
    fixes = [(_fix(name), _proof(name, True)) for name in ("notes", "posts")]
    pr = render_fix_pr(fixes, head_sha="b" * 40)
    assert pr and "b" * 40 in pr.body
    for sql in pr.files.values():
        assert hashlib.sha256(sql.encode()).hexdigest() in pr.body
