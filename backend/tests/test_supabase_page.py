import re

from backend.supabase_page import render


def test_consent_shows_scope_and_only_requests_reference():
    html = render(ref=None, status="", csrf="test", result="cancelled")
    assert "read-only SQL" in html and "never sends SQL" in html
    assert "Authorization cancelled" in html
    assert html.count("<input") == 1
    assert 'pattern="[a-z0-9]{20}"' in html
    assert "Continue to Supabase" in html
    assert 'content="no-referrer"' in html


def test_connection_display_uses_stored_state_and_never_echoes_query_text():
    html = render(ref=None, status="", csrf="test", result="connected")
    assert "Supabase connected" not in html
    html = render(ref="example", status="checked", csrf="test", result="failed")
    assert "<input" not in html
    assert "Results unavailable" in html
    assert "Disconnect from Ari" in html and "remove Ari in Supabase" in html
    assert "could not verify" in html


def test_page_escapes_fields_and_nonce_changes():
    marker = '"><script>alert(1)</script>'
    first, second = [
        render(ref=marker, status=marker, csrf=marker, result=marker) for _ in range(2)
    ]
    assert marker not in first and first.count("<script") == 1
    assert "&lt;script&gt;" in first
    nonce = re.findall(r'<script nonce="([^"]+)">', first)[0]
    assert f"script-src 'nonce-{nonce}'" in first and nonce not in second


def test_partial_check_does_not_look_clean():
    from datetime import UTC, datetime

    page = render(
        ref="a" * 20,
        status="checked",
        csrf="test",
        result="",
        observation={"public_buckets": []},
        observed_at=datetime.now(UTC),
    )
    assert "Results unavailable" in page
    assert "No public buckets" not in page


def test_bad_change_summary_cannot_hide_valid_results():
    from datetime import UTC, datetime

    from backend.supabase_watch import Observation

    data = {**Observation(frozenset({"documents"})).to_json(), "last_change": {"at": "yesterday"}}
    page = render(
        ref="a" * 20,
        status="checked",
        csrf="test",
        result="",
        observation=data,
        observed_at=datetime.now(UTC),
    )
    assert "documents is public" in page
    assert "Most recent change" not in page


def test_provider_picker_is_default_and_pin_is_optional():
    html = render(ref=None, status="", csrf="test", result="")
    assert 'id="ref" required' not in html
    assert 'ref.value || "choose-on-supabase"' in html
    assert "If you only see “All projects”, cancel." in html


def test_setup_and_connected_page_share_ari_console_palette():
    for ref in (None, "a" * 20):
        html = render(ref=ref, status="checked", csrf="test", result="")
        assert "background:#0d1418" in html
        assert "background:#1c282e;border:1px solid #30434b" in html
        assert "background:#e3ecef;border-color:transparent;color:#0d1418" in html
        assert "outline:3px solid #9cbbc7" in html
        assert "#c5b5ff" not in html
