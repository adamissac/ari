"""Fix it and the plan's proven-fix allowance, on the real scan of the vibe-notes sample
(the ``scanned`` fixture from test_fixes: real API, worker, Postgres, static checks)."""

from __future__ import annotations

from test_fixes import _problems, scanned  # noqa: F401  (pytest fixture)

from backend import usage, worker

FREE_FIX = "You've used your free proven fix. Buy more fixes or upgrade."


def _org(s) -> str:
    return str(s["alice"].me["memberships"][0]["organization"]["id"])


def test_one_free_fix_then_refused_with_the_flag_on(scanned, settings_override):  # noqa: F811
    settings_override(feature_flags="usage_limits")
    problems = _problems(scanned)
    first = scanned["alice"].post(f"/api/v1/findings/{problems['rls_disabled']['finding_id']}/fix")
    assert first.status_code == 202, first.text
    # Asking again for the same problem returns the request in progress; not counted again.
    again = scanned["alice"].post(f"/api/v1/findings/{problems['rls_disabled']['finding_id']}/fix")
    assert again.status_code == 202 and again.json()["id"] == first.json()["id"]
    other = scanned["alice"].post(
        f"/api/v1/findings/{problems['policy_allows_all']['finding_id']}/fix"
    )
    assert other.status_code == 402, other.text
    assert other.json()["error"]["message"] == FREE_FIX
    assert other.json()["error"]["details"]["reason"] == "fixes"
    body = scanned["alice"].get("/api/v1/usage").json()
    assert body["fixes_used"] == 1 and body["fixes_allowed"] == 1 and FREE_FIX in body["message"]
    # The scan itself is the free plan's one full check.
    assert body["checks_used"] == 1


def test_fixes_are_counted_but_not_refused_with_the_flag_off(scanned, settings_override):  # noqa: F811
    settings_override(feature_flags="")
    problems = _problems(scanned)
    for kind in ("rls_disabled", "policy_allows_all"):
        r = scanned["alice"].post(f"/api/v1/findings/{problems[kind]['finding_id']}/fix")
        assert r.status_code == 202, r.text
    body = scanned["alice"].get("/api/v1/usage").json()
    assert body["fixes_used"] == 2 and body["limits_enforced"] is False


def test_a_fix_that_failed_gives_the_allowance_back(scanned, settings_override, monkeypatch):  # noqa: F811
    settings_override(feature_flags="usage_limits")
    problems = _problems(scanned)

    def broken(*_a, **_k):
        raise usage_fail()

    def usage_fail() -> Exception:
        from backend.fixes import FixError

        return FixError("Ari has no copy of this repository to work from.")

    import backend.fixes as fixes_mod

    monkeypatch.setattr(fixes_mod, "_extract", broken)
    r = scanned["alice"].post(f"/api/v1/findings/{problems['rls_disabled']['finding_id']}/fix")
    assert r.status_code == 202
    worker.drain(kinds=["fix_request"])
    assert _problems(scanned)["rls_disabled"]["fix"]["state"] == "failed"
    assert scanned["alice"].get("/api/v1/usage").json()["fixes_used"] == 0
    # The allowance is free again: the other problem can be fixed.
    ok = scanned["alice"].post(
        f"/api/v1/findings/{problems['policy_allows_all']['finding_id']}/fix"
    )
    assert ok.status_code == 202, ok.text
    assert usage.PLANS["free"].fixes == 1
