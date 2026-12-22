"""The pull request Ari opens for proven Supabase fixes: one new migration per fix, and a body a
non-expert can read in a minute: what was open, what the fix does, and what the proof showed.

Only proven fixes go in. A fix whose proof failed is listed under "not included" with the
reason, so nothing unproven reaches the repository as if it were checked.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace

from .supabase_fix import PolicyFix, RlsFix, RlsProof, _advance_stamp


@dataclass(frozen=True)
class FixPullRequest:
    branch: str
    title: str
    body: str
    files: dict[str, str] = field(default_factory=dict)  # path -> new file content


def _summary(fix: RlsFix | PolicyFix, proof: RlsProof) -> str:
    table = f"`public.{fix.table}`"
    if isinstance(fix, RlsFix):
        return f"- {table} — Both users could read, create, edit and delete only their own rows."
    actions = {"insert": "create", "update": "edit", "delete": "delete"}
    verbs = [v for k, v in actions.items() if k in fix.commands or "all" in fix.commands]
    changes = ", ".join(verbs[:-1]) + " and " + verbs[-1] if len(verbs) > 1 else verbs[0]
    result = f"- {table} — Only owners could {changes} their rows."
    if proof.after["anon_reads"]:
        result += " **Still public.** Visitors could still read rows without signing in."
    if any(
        other in proof.after[f"{user}_reads_owners"] for user, other in (("alice", "bob"), ("bob", "alice"))
    ):
        return result + " **Shared reads remain.** A signed-in user could read another user's row."
    return result if proof.after["anon_reads"] else result + " Read access stayed the same."


def _proof_lines(fix: RlsFix | PolicyFix, proof: RlsProof) -> list[str]:
    before, after = proof.before, proof.after

    def change(key: str) -> str:
        return f"{before[key]} → {after[key]}"

    lines = [
        f"### `public.{fix.table}`",
        "",
        f"Visitor reads fell from {before['anon_reads']} to {after['anon_reads']} rows."
        if before["anon_reads"] > after["anon_reads"]
        else f"Visitor reads stayed at {after['anon_reads']} rows.",
        "",
        "| Who and whose rows | Create | Edit | Delete |",
        "|---|---|---|---|",
    ]
    for label, name, suffix in (
        ("Visitor", "anon", ""),
        ("Alice, own", "alice", "_own_rows"),
        ("Alice, Bob's", "alice", "_bobs_rows"),
        ("Bob, own", "bob", "_own_rows"),
        ("Bob, Alice's", "bob", "_alices_rows"),
    ):
        cells = [change(f"{name}_{verb}s{suffix}") for verb in ("insert", "update", "delete")]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    lines.append("")
    for user in ("anon", "alice", "bob"):
        key = f"{user}_reads_owners"
        visible = [", ".join(owner.title() for owner in state[key]) or "none" for state in (before, after)]
        viewer = "visitors" if user == "anon" else user.title()
        lines.append(f"- Rows visible to {viewer} by owner — {visible[0]} → {visible[1]}")
    checksum = hashlib.sha256(fix.sql.encode()).hexdigest()
    return [*lines, "", f"Migration `{fix.path}`", "", f"SQL checksum (SHA-256) `{checksum}`", ""]


def render_fix_pr(
    fixes: list[tuple[RlsFix | PolicyFix, RlsProof]], *, head_sha: str
) -> FixPullRequest | None:
    proven = [(f, p) for f, p in fixes if p.proven]
    if not proven:
        return None
    if any(not proof.matches(fix) for fix, proof in proven):
        raise ValueError("The migration or evidence has changed. Run the proof again.")
    # Each draft takes the next free timestamp on its own; in one pull request they must not
    # share one, or their order would depend on the file names.
    renumbered = []
    previous = ""
    if len({fix.table for fix, _ in proven}) != len(proven):
        raise ValueError("Two repairs target the same table. Test a combined migration first.")
    for fix, proof in proven:
        match = re.fullmatch(r"(supabase/migrations/)([0-9]{14})(_.*)", fix.path)
        if not match:
            raise ValueError("Expected a timestamped Supabase migration.")
        prefix, stamp, suffix = match.groups()
        if stamp <= previous:
            stamp = _advance_stamp(previous)
            fix = replace(fix, path=f"{prefix}{stamp}{suffix}")
        previous = stamp
        renumbered.append((fix, proof))
    proven = renumbered
    tables = sorted({f.table for f, _ in proven})
    title = "Ari: restrict access to " + ", ".join(f"public.{t}" for t in tables)
    body = [
        "## What changes",
        "",
        "Ari tested each change separately on a temporary database with two accounts. "
        "Your live database is unchanged.",
        "",
        *[_summary(fix, proof) for fix, proof in proven],
        "",
    ]
    skipped = [(f, p) for f, p in fixes if not p.proven]
    if skipped:
        body += ["### Not included", ""]
        body += [
            f"- `public.{f.table}` — {' '.join(p.problems) or 'The test did not pass.'}" for f, p in skipped
        ]
        body.append("")
    review = []
    if any(proof.after["anon_reads"] for _, proof in proven):
        review.append("Confirm that visitors should see the public rows, including any personal fields.")
    if any(isinstance(fix, RlsFix) for fix, _ in proven):
        review.append("Check shared lists and admin screens that need access to other users' rows.")
    else:
        review.append("Check whether teammates need to change each other's rows.")
    body += [
        "**Before merging**",
        "",
        *[f"- {item}" for item in review],
        "",
        "<details>",
        "<summary>See before-and-after tests and migration checksums</summary>",
        "",
        "Counts show rows affected before → after. Each write was rolled back. "
        "Each account owned one test row.",
        "",
    ]
    for fix, proof in proven:
        body += _proof_lines(fix, proof)
    body += [
        f"Checked against commit `{head_sha}`. If the SQL changes, run the proof again.",
        "",
        "</details>",
    ]
    return FixPullRequest(
        branch=f"ari/lock-down-{'-'.join(tables)}"[:100],
        title=title[:120],
        body="\n".join(body),
        files={f.path: f.sql for f, _ in proven},
    )
