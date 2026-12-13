"""Run python -m security_agents.checks.config_rules PROJECT from a checkout."""

import json
import sys
import tomllib
from pathlib import Path

from . import catalog, check


def main(project: str) -> int:
    root = Path.cwd()
    status = 0
    for name in sorted({rule.file for rule in catalog()}):
        path = root / name
        try:
            if path.resolve() != path:
                raise ValueError
            with path.open("rb") as stream:
                raw = stream.read(1_048_577)
            if len(raw) > 1_048_576:
                raise ValueError
            config = json.loads(raw) if name.endswith(".json") else tomllib.loads(raw.decode())
            if not isinstance(config, dict):
                raise ValueError
        except FileNotFoundError:
            continue
        except (ValueError, OSError, RuntimeError):
            print(f"Cannot check {name}", file=sys.stderr)
            status = 2
            continue
        for finding in check(project, name, config):
            rule = finding.rule
            print(
                json.dumps(
                    {
                        "id": finding.id,
                        "rule": rule.id,
                        "file": name,
                        "severity": rule.severity,
                        "explanation": rule.explanation,
                        "suggestion": rule.fix_template,
                    }
                )
            )
            status = max(status, 1)
    return status


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
