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
    assert "last check completed" in html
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
