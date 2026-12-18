"""Private connection page served through Ari's same-origin API proxy."""

import secrets
from datetime import UTC, datetime
from html import escape
from typing import Any

from backend.supabase_watch import Observation, diff

_CSS = """
* { box-sizing:border-box }
body { color-scheme:dark; margin:0; background:#0d1418; color:#edf3f5;
       font:1rem/1.55 system-ui,sans-serif; overflow-wrap:anywhere }
main { max-width:36rem; margin:clamp(1rem,7vh,6rem) auto; padding:1rem }
header { display:flex; justify-content:space-between; align-items:center; margin-bottom:1.5rem }
strong { letter-spacing:.08em; font-size:1.25rem }
small { color:#9cbbc7; font-weight:600 }
section { padding:clamp(1rem,5vw,2rem); background:#1c282e; border:1px solid #30434b;
          border-radius:1.25rem }
h1 { font-size:clamp(1.55rem,5vw,2rem); line-height:1.2; letter-spacing:-.035em; margin:0 }
p { color:#cbdce3; margin:.8rem 0 }
aside,footer { font-size:.9rem; color:#a7bac2 }
footer { margin:1rem }
form { border-top:1px solid #40575f; padding-top:1.2rem; margin-top:1.25rem }
label { font-weight:600 }
input,button { font:inherit; color:inherit; display:block; width:100%; padding:.75rem;
               border:1px solid #78939e; border-radius:.55rem; background:#0d1418; margin-top:.5rem }
button { cursor:pointer; font-weight:600; margin-top:1.2rem; background:#acd0dd; color:#0d1418 }
button:disabled { cursor:wait; opacity:.55 }
button.secondary { color:#edf3f5; background:transparent }
:focus-visible { outline:3px solid #9cbbc7; outline-offset:3px }
code { color:#b3dfca; font-size:1rem }
#feedback { color:#e0bc80 }
#feedback:empty { margin:0 }
"""

_SCRIPT = """
const form = document.querySelector('form');
const button = form.querySelector('button');
const feedback = document.getElementById('feedback');
const ref = form.querySelector('input');
if (window.self === window.top) {
  button.disabled = false;
} else {
  feedback.textContent = 'Open this page in a separate tab to manage access.';
}
form.addEventListener('submit', async event => {
  event.preventDefault();
  if (button.disabled) return;
  button.disabled = true;
  feedback.textContent = ref ? 'Opening Supabase…' : 'Disconnecting…';
  try {
    const response = await fetch(location.pathname, {
      method: ref ? 'POST' : 'DELETE',
      mode: 'same-origin', redirect: 'error',
      headers: {'Content-Type': 'application/json', 'X-CSRF-Token': form.dataset.csrf},
      body: ref ? JSON.stringify({project_ref: ref.value}) : undefined
    });
    if (!response.ok) throw new Error();
    if (!ref && response.status === 204) {
      location.replace(location.pathname);
      return;
    }
    const target = new URL((await response.json()).authorize_url);
    if (!ref || target.origin !== 'https://api.supabase.com' || target.username ||
        target.password || target.pathname !== '/v1/oauth/authorize') throw new Error();
    location.assign(target.href);
  } catch {
    feedback.textContent = 'Could not update access. Reload this page and try again.';
    button.disabled = false;
  }
});
window.addEventListener('pageshow', event => {
  if (event.persisted) location.replace(location.pathname);
});
"""


def _report(data: dict[str, Any] | None, observed_at: datetime | None, status: str) -> str:
    snapshot = Observation.from_json(data)
    if snapshot is None or observed_at is None or data is None:
        return ""
    when = observed_at.astimezone(UTC).strftime("%d %b %Y, %H:%M UTC")
    findings = diff(None, snapshot)
    parts = [f"<h2>Last successful check</h2><small>{when}</small>"]
    if status != "checked":
        parts.append("<p>These results may be out of date.</p>")
    if findings:
        parts.append(f"<p>Warnings at that check ({len(findings)})</p><ul>")
        for finding in findings[:10]:
            parts.append(f"<li>{escape(finding.message)}</li>")
        parts.append("</ul>")
        if len(findings) > 10:
            parts.append(f"<p>Showing 10 of {len(findings)}. Review the rest in Supabase.</p>")
    else:
        parts.append("<p>No public buckets or security advisor warnings at that check.</p>")
    change = data.get("last_change")
    if change:
        changed_at = datetime.fromisoformat(change["at"]).astimezone(UTC)
        parts.append(f"<h3>Most recent change</h3><small>{changed_at:%d %b %Y, %H:%M UTC}</small>")
        parts.append(f"<p>{change['added']} new · {change['cleared']} no longer reported</p>")
        for subject in change.get("new_subjects", []):
            parts.append(f"<p>New warning for {escape(subject)}</p>")
        for message in change["messages"]:
            parts.append(f"<p>{escape(message)}</p>")
        if change["cleared"] > len(change["messages"]):
            parts.append("<p>Showing the first five cleared warnings.</p>")
    parts.append(
        "<aside>These checks read settings. A cleared warning does not prove that access is blocked.</aside>"
    )
    return "".join(parts)


def render(
    *,
    ref: str | None,
    status: str,
    csrf: str,
    result: str,
    observation: dict[str, Any] | None = None,
    observed_at: datetime | None = None,
) -> str:
    nonce = secrets.token_urlsafe(24)
    feedback = {
        "cancelled": "Authorization cancelled. No new connection was made.",
        "failed": "Ari could not verify access. Check your project reference and permissions.",
    }.get(result, "")
    if ref:
        title = "Supabase connected"
        check = {
            "checked": "The last check completed.",
            "read_failed": "The last check failed. If this continues, check your Supabase permissions.",
            "no_read_access": "Access unavailable. Disconnect and reconnect to authorize Ari.",
        }.get(status, "Waiting for the first check.")
        controls = f"""
        <code>{escape(ref)}</code>
        <p>{check}</p>
        {_report(observation, observed_at, status)}
        <aside>Disconnecting stops checks in Ari. To revoke the app's permission as well,
        remove Ari in Supabase.</aside>
        <button class="secondary" disabled>Disconnect from Ari</button>"""
    else:
        title = "Connect Supabase"
        controls = """
        <label for="ref">Project reference</label>
        <input id="ref" required minlength="20" maxlength="20" pattern="[a-z0-9]{20}"
               autocomplete="off" autocapitalize="none" spellcheck="false" aria-describedby="hint">
        <aside id="hint">Copy the 20-character reference from your Supabase project URL.
        Select only that project when you approve access.</aside>
        <button disabled>Continue to Supabase</button>"""
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none';
form-action 'none'; connect-src 'self'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · Ari</title><style nonce="{nonce}">{_CSS}</style>
</head><body><main>
<header><strong>ARI</strong><small>Project connections</small></header>
<section>
<h1>{title}</h1>
<p>Ari reads project metadata, storage bucket settings and database advisor results
to check for changes.</p>
<aside>Supabase's database read permission also allows read-only SQL.
Ari never sends SQL through this connection.</aside>
<form data-csrf="{escape(csrf)}">
{controls}
<p id="feedback" role="status">{feedback}</p>
<noscript>Enable JavaScript to manage your connection.</noscript>
</form>
</section>
<footer>Only Ari project owners can manage this connection.</footer>
</main><script nonce="{nonce}">{_SCRIPT}</script></body></html>"""
