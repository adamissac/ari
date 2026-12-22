"""Offline checks on parsed configuration. Only packaged rule modules are loaded."""

from __future__ import annotations

import hashlib
import json
import pkgutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import import_module
from typing import Literal

Config = Mapping[str, object]


@dataclass(frozen=True)
class Rule:
    id: str
    file: str
    severity: Literal["low", "medium", "high"]
    explanation: str
    detects: Callable[[Config], bool]
    fix_template: str
    proof: Callable[[Config], bool]


@dataclass(frozen=True)
class Finding:
    id: str
    rule: Rule


def catalog() -> tuple[Rule, ...]:
    rules: dict[str, Rule] = {}
    for module in pkgutil.iter_modules(__path__, __name__ + "."):
        if module.name.split(".")[-1].startswith("_"):
            continue
        rule = import_module(module.name).RULE
        if not isinstance(rule, Rule) or not rule.id or rule.id in rules:
            raise ValueError(f"Invalid or duplicate rule in {module.name}")
        rules[rule.id] = rule
    return tuple(rules[k] for k in sorted(rules))


def check(project: str, file: str, config: Config) -> list[Finding]:
    """Use a stable project ID and repository-relative file. Never retain values."""
    if not project.strip():
        raise ValueError("project required")
    results = []
    for rule in catalog():
        if rule.file == file and rule.detects(config):
            results.append(Finding(_identity(project, file, rule), rule))
    return results


def _identity(project: str, file: str, rule: Rule) -> str:
    key = json.dumps([project, file, rule.id]).encode()
    return hashlib.sha256(key).hexdigest()


def recheck(previous: Finding, project: str, file: str, config: Config) -> str:
    """An omitted setting or retired rule cannot prove a repair."""
    for rule in catalog():
        if rule.id == previous.rule.id and file == rule.file:
            if previous.id != _identity(project, file, rule):
                raise ValueError("different project or file")
            if rule.detects(config):
                return "still open"
            if rule.proof(config):
                return "fixed"
    return "unknown"
