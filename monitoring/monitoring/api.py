"""Public interface of the monitoring package (pure logic; persistence lives in backend)."""

from monitoring.impact import ImpactProvider, correlate, path_only_impact
from monitoring.normalize import GitHubChange, Ignored, normalize_github, repo_full_name
from monitoring.policy import (
    SENSITIVE_GLOBS,
    Action,
    Decision,
    decide,
    matches_any,
    sensitive_paths,
)

__all__ = [
    "Action",
    "SENSITIVE_GLOBS",
    "Decision",
    "GitHubChange",
    "Ignored",
    "ImpactProvider",
    "correlate",
    "decide",
    "sensitive_paths",
    "matches_any",
    "normalize_github",
    "path_only_impact",
    "repo_full_name",
]
