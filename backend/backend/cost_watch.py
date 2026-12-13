"""Offline cost watch. Feed a JSON array to python -m backend.cost_watch.

Each row compares equal, complete periods for one project. For example
{"project":"notes","provider":"aws","metric":"usd_cents","previous":500,"current":1800}.
No billing credentials or network required. Set ARI_COST_WATCH=1 to enable.
"""

import json
import os
import sys
from typing import Any

# Minimum increases avoid alerts for noise near zero.
_FLOORS = {
    ("aws", "usd_cents"): 1000,
    ("vercel", "usd_cents"): 1000,
    ("supabase", "egress_bytes"): 1_000_000_000,
    ("supabase", "storage_bytes"): 1_000_000_000,
    ("supabase", "requests"): 10_000,
}


def spikes(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if os.getenv("ARI_COST_WATCH") != "1":
        return []
    alerts = []
    seen = set()
    for row in rows:
        project, provider, metric = row["project"], row["provider"], row["metric"]
        key = (project, provider, metric)
        floor = _FLOORS.get((provider, metric))
        if not isinstance(project, str) or not project.strip() or floor is None or key in seen:
            raise ValueError("Invalid or duplicate usage series")
        seen.add(key)
        previous, current = row["previous"], row["current"]
        if any(type(value) is not int or value < 0 for value in (previous, current)):
            raise ValueError("Expected nonnegative integer amounts")
        if current >= 2 * previous and current - previous >= floor:
            alerts.append(
                {
                    "project": project,
                    "provider": provider,
                    "metric": metric,
                    "previous": previous,
                    "current": current,
                    "increase": current - previous,
                }
            )
    return alerts


def main() -> int:
    if os.getenv("ARI_COST_WATCH") != "1":
        return 0
    try:
        rows = json.load(sys.stdin)
        if not isinstance(rows, list):
            raise ValueError
        print(json.dumps(spikes(rows)))
    except (ValueError, KeyError, TypeError):
        print("Invalid usage report", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
