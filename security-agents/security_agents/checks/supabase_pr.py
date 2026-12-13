"""The pull request Ari opens for proven Supabase fixes: one new migration per fix, and a body a
non-expert can read in a minute: what was open, what the fix does, and what the proof showed.

Only proven fixes go in. A fix whose proof failed is listed under "not included" with the
reason, so nothing unproven reaches the repository as if it were checked.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace

from .supabase_fix import PolicyFix, RlsFix, RlsProof


@dataclass(frozen=True)
class FixPullRequest:
    branch: str
    title: str
    body: str
    files: dict[str, str] = field(default_factory=dict)  # path -> new file content


def _proof_lines(proof: RlsProof) -> list[str]:
    b, a = proof.before, proof.after
    lines = []
    if "anon_reads" in b:
        lines.append(
            f"- A visitor without an account read **{b['anon_reads']}** rows before, "
            f"**{a.get('anon_reads')}** after."
        )
    if "anon_updates" in b:
        lines.append(
            f"- They updated **{b['anon_updates']}** rows before, **{a.get('anon_updates')}** after."
        )
    if b.get("alice_updates_bobs_rows"):
        lines.append(
            "- A signed-in user changed another user's row before "
            f"({b['alice_updates_bobs_rows']}), not after ({a.get('alice_updates_bobs_rows')})."
        )
    if b.get("alice_updates_own_rows"):
        kept = "still can" if a["alice_updates_own_rows"] == 1 else "can no longer"
        lines.append(f"- The row's owner {kept} change their own row.")
    if "bob_reads_owners" in a:
        lines.extend(
            ["", "| User | Rows visible before → after | Own updates | Other updates |", "|---|---|---|---|"]
        )
        for name, other in (("alice", "bob"), ("bob", "alice")):
            reads = f"{name}_reads_owners"
            own = f"{name}_updates_own_rows"
            cross = f"{name}_updates_{other}s_rows"
            lines.append(
                f"| {name} | {', '.join(b[reads]) or 'none'} → {', '.join(a[reads]) or 'none'} "
                f"| {b[own]} → {a[own]} | {b[cross]} → {a[cross]} |"
            )
        lines.append("")
    if "anon_inserts" in a:
        lines.extend(
            [
                "Rows created and deleted in separate tests (before → after). Each test was rolled back.",
                "",
                "| Who | Created | Deleted |",
                "|---|---|---|",
            ]
        )
        for label, name, suffix in (
            ("Stranger", "anon", ""),
            ("Alice, own row", "alice", "_own_rows"),
            ("Alice, Bob's row", "alice", "_bobs_rows"),
            ("Bob, own row", "bob", "_own_rows"),
            ("Bob, Alice's row", "bob", "_alices_rows"),
        ):
            created = f"{name}_inserts{suffix}"
            deleted = f"{name}_deletes{suffix}"
            lines.append(f"| {label} | {b[created]} → {a[created]} | {b[deleted]} → {a[deleted]} |")
        lines.append("")
    return lines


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
    for i, (fix, proof) in enumerate(proven):
        m = re.match(r"^(supabase/migrations/)(\d{14})(_.*)$", fix.path)
        if m:
            fix = replace(fix, path=f"{m.group(1)}{int(m.group(2)) + i}{m.group(3)}")
        renumbered.append((fix, proof))
    if len({fix.path for fix, _ in renumbered}) != len(renumbered):
        raise ValueError("Two migrations would overwrite the same file.")
    proven = renumbered
    tables = sorted({f.table for f, _ in proven})
    title = "Ari: lock down " + ", ".join(f"public.{t}" for t in tables)
    body = [
        "Ari found data in this app that strangers could read or change, and wrote these "
        "fixes. Each one was applied to a throwaway copy of your database (your migrations, "
        "two test users) and checked before this pull request was opened.",
        "",
    ]
    for fix, proof in proven:
        what = (
            f"Turn on row-level security for `public.{fix.table}` with owner-only policies"
            if isinstance(fix, RlsFix)
            else f"Replace the open write policies on `public.{fix.table}` with owner-only ones"
        )
        body += [f"### {what}", "", f"New migration: `{fix.path}`", "", "What the check showed:"]
        body += _proof_lines(proof)
        checksum = hashlib.sha256(fix.sql.encode("utf-8")).hexdigest()
        body += ["", f"Tested SQL (SHA-256): `{checksum}`"]
        body.append("")
    skipped = [(f, p) for f, p in fixes if not p.proven]
    if skipped:
        body.append("### Not included")
        body += [f"- `public.{f.table}`: {'; '.join(p.problems)}" for f, p in skipped]
        body.append("")
    body += [
        "Before merging: if any screen should show other users' rows (an admin page, a shared "
        "list), it needs its own policy or a server function; this change blocks it.",
        "",
        f"Checked against commit `{head_sha}`. If the SQL changes, run the proof again.",
    ]
    return FixPullRequest(
        branch=f"ari/lock-down-{'-'.join(tables)}"[:100],
        title=title[:120],
        body="\n".join(body),
        files={f.path: f.sql for f, _ in proven},
    )
