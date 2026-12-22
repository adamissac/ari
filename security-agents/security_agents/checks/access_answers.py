"""Render a two-row repair experiment. Predictions only select a display row."""

from typing import Any

FIELDS = {
    "guest_read": ("anon_reads", "A signed-out visitor", "read"),
    "guest_edit": ("anon_updates", "A signed-out visitor", "could update"),
    "own_read": ("alice_reads_owners", "The signed-in tester", "read their own row"),
    "own_edit": ("alice_updates_own_rows", "The signed-in tester", "could update their own row"),
    "other_read": ("alice_reads_owners", "The signed-in tester", "read the other user's row"),
    "other_edit": ("alice_updates_bobs_rows", "The signed-in tester", "could update the other user's row"),
}


def count(snapshot: dict[str, Any], intent: str) -> int | None:
    value = snapshot.get(FIELDS[intent][0])
    if intent in ("own_read", "other_read"):
        if not isinstance(value, list) or value not in ([], ["alice"], ["bob"], ["alice", "bob"]):
            return None
        return int(("alice" if intent == "own_read" else "bob") in value)
    limit = 2 if intent.startswith("guest") else 1
    return value if type(value) is int and 0 <= value <= limit else None


def evidence(before: dict[str, Any], after: dict[str, Any]) -> dict[str, str]:
    rows = {}
    for intent, (_, actor, action) in FIELDS.items():
        old, new = count(before, intent), count(after, intent)
        if old is None or new is None:
            continue
        if intent.startswith("guest"):
            unit = "row" if old == 1 else "rows"
            rows[intent] = f"{actor} {action} **{old}** {unit} before, **{new}** after."
        elif intent == "own_edit" and old == new == 1:
            rows[intent] = "The row's owner still can change their own row."
        else:
            rows[intent] = (
                f"{actor} {action}: {'yes' if old else 'no'} before, {'yes' if new else 'no'} after."
            )
    return rows


def _verified(proof: dict[str, Any]) -> bool:
    """The worker owns the verdict. Suppress it if the saved observations conflict."""
    if proof.get("proven") is not True or proof.get("problems") != []:
        return False
    before, after = proof.get("before"), proof.get("after")
    if not isinstance(before, dict) or not isinstance(after, dict):
        return False
    if before.keys() != after.keys() or len(evidence(before, after)) != len(FIELDS):
        return False
    # A write-only repair may intentionally leave public reads in place.
    # A read repair must leave only the owner's row visible.
    expanded = "bob_reads_owners" in after
    expected_reads: dict[str, Any] = {"anon_reads": 0, "alice_reads_owners": ["alice"]}
    if expanded:
        expected_reads["bob_reads_owners"] = ["bob"]
        for state in (before, after):
            if state["bob_reads_owners"] not in ([], ["alice"], ["bob"], ["alice", "bob"]):
                return False
    changed_reads = any(before[k] != after[k] for k in expected_reads)
    if changed_reads and (before["anon_reads"] != 2 or any(after[k] != v for k, v in expected_reads.items())):
        return False
    if not expanded:
        return (
            set(after) == {field[0] for field in FIELDS.values()}
            and after["anon_updates"] == after["alice_updates_bobs_rows"] == 0
            and before["alice_updates_own_rows"] == after["alice_updates_own_rows"] == 1
        )
    # The expanded worker measures both users and all three write operations.
    for verb in ("inserts", "updates", "deletes"):
        for key in (
            f"anon_{verb}",
            f"alice_{verb}_bobs_rows",
            f"bob_{verb}_alices_rows",
            f"alice_{verb}_own_rows",
            f"bob_{verb}_own_rows",
        ):
            old, new = before.get(key), after.get(key)
            limit = 2 if key.startswith("anon_") else 1
            if type(old) is not int or type(new) is not int or not 0 <= old <= limit:
                return False
            if new != (old if key.endswith("_own_rows") else 0):
                return False
    return True


def explain(proof: dict[str, Any], focus: str | None = None) -> str:
    """Always include the entire measured matrix, even if a model ranks one row first."""
    before, after = proof.get("before"), proof.get("after")
    if not isinstance(before, dict) or not isinstance(after, dict):
        return "No comparable test results available."
    rows = evidence(before, after)
    if not rows:
        return "No comparable test results available."
    status = "Repair test passed." if _verified(proof) else "Repair unverified."
    lines = [status + " Results refer only to the two test rows."]
    if focus in rows:
        lines.append("Suggested match: " + rows.pop(focus))
    elif focus is not None:
        lines.append("No reliable match. Here are the available measurements.")
    return "\n".join([*lines, *rows.values()])


def compare(previous: dict[str, Any], current: dict[str, Any]) -> str:
    """Compare saved test outcomes, never infer live database state."""
    keys = ("project_id", "repo_id", "finding_key")
    if not all(
        isinstance(current.get(k), str) and current[k] and previous.get(k) == current[k] for k in keys
    ):
        raise ValueError("History requires the same project, repository and finding.")
    snapshots = []
    for row in (previous, current):
        proof = row.get("proof")
        if not isinstance(proof, dict) or not _verified(proof):
            raise ValueError("Both repair tests must be complete and verified.")
        snapshots.append(proof["after"])
    rows = evidence(*snapshots)
    if len(rows) != len(FIELDS):
        raise ValueError("Cannot compare incomplete repair tests.")
    return "Previous test vs current test (after each proposed repair):\n" + "\n".join(rows.values())
