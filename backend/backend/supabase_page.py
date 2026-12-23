"""Private connection page served through Ari's same-origin API proxy."""

import secrets
from datetime import UTC, datetime
from html import escape
from typing import Any

from backend.supabase_watch import Observation, diff

_CSS = """
* { box-sizing:border-box }
body {color-scheme:dark;margin:0;background:radial-gradient(ellipse at 50% 0,#222039,transparent 65%),#0d0e14;
min-height:100vh;color:#f6f5ff;font:1rem/1.55 system-ui,sans-serif;overflow-wrap:anywhere}
main {max-width:35rem;margin:auto;padding:clamp(1.4rem,7vh,5rem) 1rem 2rem}
header,.pair {display:flex;align-items:center}
header {justify-content:space-between;margin:0 .3rem 1.5rem}
strong {font-size:1.55rem;letter-spacing:-.05em}
small,aside,footer {color:#b7b7cc;font-size:.88rem}
section {background:#191a24;border:1px solid #373748;border-radius:1.4rem;
padding:clamp(1.15rem,5vw,2.25rem);box-shadow:0 22px 60px #0003}
.pair {gap:.6rem;margin-bottom:1.25rem;color:#8e8ba8}
.pair b,.pair svg {background:#282838;width:2.75rem;height:2.75rem;border-radius:.9rem;display:grid;
place-items:center;color:#d2c4ff;font-size:1.6rem;border:1px solid #434257}
.pair svg {padding:.55rem;background:#16302c;border-color:#265147}
h1 {font-size:clamp(1.6rem,6vw,2.05rem);line-height:1.15;letter-spacing:-.045em;margin:0 0 .5rem}
h2,h3 {font-size:1.08rem;margin:1.4rem 0 .1rem}
p {margin:.65rem 0;color:#dddeeb}
footer {text-align:center;margin:1.2rem .4rem}
details {border-top:1px solid #383846;margin-top:1.3rem;padding-top:1rem}
summary {cursor:pointer;color:#c8bbff;font-weight:550}
label {display:block;margin-top:1.4rem;font-size:.94rem;font-weight:600}
input,button {font:inherit;color:inherit;display:block;width:100%;padding:.8rem .95rem;
border:1px solid #57586e;border-radius:.75rem;background:#101119;margin:.5rem 0}
button {cursor:pointer;font-weight:650;margin-top:1.3rem;background:#c5b5ff;border-color:transparent;color:#1a1231}
input::placeholder {color:#9799ad}
button:hover {filter:brightness(1.07)}
button:disabled {cursor:wait;opacity:.55}
button.secondary {background:transparent;color:#ffbcb6;border-color:#744e59}
:focus-visible {outline:3px solid #9987ff;outline-offset:3px}
code {color:#c7cae2;font-size:.95rem}
#feedback,.notice {color:#ffd69c}
#feedback:empty {margin:0}
ul {list-style:none;margin:0;padding:0}
li {background:#272632;padding:.9rem;border-left:3px solid #ffbe79;border-radius:.45rem;margin:.6rem 0}
"""

_SCRIPT = r"""
const form = document.querySelector('form');
const button = form.querySelector('button');
const feedback = document.getElementById('feedback');
const ref = form.querySelector('input');
if (ref) {
  ref.addEventListener('input', () => {
    const value = ref.value.trim();
    const match = value.match(/^https:\/\/(?:([a-z0-9]{20})\.supabase\.co|supabase\.com\/dashboard\/project\/([a-z0-9]{20}))(?:\/|$)/);
    const id = match ? match[1] || match[2] : value;
    if (/^[a-z0-9]{20}$/.test(id)) ref.value = id;
    ref.setCustomValidity(ref.validity.patternMismatch ? 'Paste the 20-character project ID or a Supabase project URL.' : '');
  });
}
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
      body: ref ? JSON.stringify({project_ref: ref.value || "choose-on-supabase"}) : undefined
    });
    if (!response.ok) {
      const messages = {
        401: 'Your session expired. Sign back in to Ari.',
        403: 'Reload this page and check that you are a project owner.',
        409: 'Access changed in another tab. Reload to see the current connection.',
        429: 'Too many attempts. Wait a minute and try again.',
        503: 'Supabase connections are temporarily unavailable. Try again later.'
      };
      feedback.textContent = messages[response.status] || 'Could not update access. Reload and try again.';
      button.disabled = false;
      return;
    }
    if (!ref && response.status === 204) {
      if (form.dataset.paused === 'true') {
        form.replaceChildren('Disconnected from Ari. Remove Ari in Supabase to revoke access there too.');
        document.querySelector('h1').textContent = 'Supabase disconnected';
      } else {
        location.replace(location.pathname);
      }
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


def _valid_change(change: Any) -> bool:
    if not isinstance(change, dict) or not isinstance(change.get("at"), str):
        return False
    try:
        if datetime.fromisoformat(change["at"]).tzinfo is None:
            return False
    except ValueError:
        return False
    for field, total in (("messages", "cleared"), ("new_subjects", "added")):
        count = change.get(total)
        items = change.get(field, [])
        if type(count) is not int or count < 0 or not isinstance(items, list):
            return False
        if len(items) > min(count, 5) or not all(isinstance(x, str) for x in items):
            return False
    return "messages" in change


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
        parts.append(f"<p>Warnings ({len(findings)})</p><ul>")
        for finding in findings[:10]:
            parts.append(f"<li>{escape(finding.message)}</li>")
        parts.append("</ul>")
        if len(findings) > 10:
            parts.append(f"<p>Showing 10 of {len(findings)}. Review the rest in Supabase.</p>")
    else:
        parts.append("<p>No public buckets or advisor warnings found.</p>")
    change = data.get("last_change")
    if change is not None and _valid_change(change):
        changed_at = datetime.fromisoformat(change["at"]).astimezone(UTC)
        parts.append(f"<h3>Most recent change</h3><small>{changed_at:%d %b %Y, %H:%M UTC}</small>")
        parts.append(f"<p>{change['added']} new · {change['cleared']} no longer reported</p>")
        for subject in change.get("new_subjects", []) if len(findings) > change["added"] else []:
            parts.append(f"<p>New warning for {escape(subject)}</p>")
        for message in change["messages"]:
            parts.append(f"<p>{escape(message)}</p>")
        if change["cleared"] > len(change["messages"]):
            parts.append("<p>Showing the first five cleared warnings.</p>")
        if change["cleared"]:
            parts.append("<aside>A cleared warning does not prove access is blocked.</aside>")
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
        "failed": "Ari could not verify access. Select exactly one project and approve only the requested read permissions.",
    }.get(result, "")
    if ref:
        title = {"read_failed": "Check interrupted", "no_read_access": "Reconnect Supabase"}.get(
            status, "Supabase connected"
        )
        check = {
            "checked": "The last check completed.",
            "read_failed": "The last check failed. If this continues, check your Supabase permissions.",
            "no_read_access": "Access unavailable. Disconnect and reconnect to authorize Ari.",
        }.get(status, "Waiting for the first check.")
        report = _report(observation, observed_at, status)
        if status == "paused":
            title = "Monitoring paused"
            check = "Daily checks are off. You can still disconnect this project."
            report = ""
        if status == "checked" and not report:
            check = "Results unavailable. Wait for the next daily check."
        controls = f"""
        <code>{escape(ref)}</code>
        {f"<p>{check}</p>" if status != "checked" or not report else ""}
        {report}
        <details><summary>Manage access</summary>
        <p>To revoke access, remove Ari in Supabase.</p>
        <button class="secondary" disabled>Disconnect from Ari</button></details>"""
    else:
        title = "Connect Supabase"
        controls = """
        <p>Get a daily check for public storage buckets and database warnings.</p>

        <p>Sign in to Supabase and select just the project for this app. If you only see “All projects”, cancel.</p>
        <details><summary>Limit sign-in to a specific project</summary>
        <label for="ref">Project ID or URL (optional)</label>
        <input id="ref" placeholder="https://your-project.supabase.co" pattern="[a-z0-9]{20}"
               autocomplete="off" autocapitalize="none" spellcheck="false" aria-describedby="hint">
        <aside id="hint">Paste your dashboard link or 20-character ID.</aside></details>
        <button disabled>Continue to Supabase</button>
        <aside>Ari checks one project. You can disconnect at any time.</aside>
        <details><summary>What can Ari access?</summary>
        <p>Ari reads project details, bucket settings and security warnings. Supabase allows read-only SQL. Ari never sends SQL.</p></details>"""
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none';
form-action 'none'; connect-src 'self'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · Ari</title><style nonce="{nonce}">{_CSS}</style>
</head><body><main>
<header><strong>Ari</strong><small>Project connections</small></header>
<section>
<div class="pair" aria-hidden="true"><b>A</b>—<svg viewBox="0 0 24 24"><path fill="#52e5ab" d="M14 1 2 14h9l-1 9 12-14h-9z"/></svg></div>
<h1>{title}</h1>
<form data-csrf="{escape(csrf)}" data-paused="{str(status == "paused").lower()}">
{controls}
<p id="feedback" role="status">{feedback}</p>
<noscript>Enable JavaScript to manage your connection.</noscript>
</form>
</section>
<footer>Only Ari project owners can manage this connection.</footer>
</main><script nonce="{nonce}">{_SCRIPT}</script></body></html>"""
