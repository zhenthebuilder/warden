"""Contract model and loader.

A contract is a declarative list of *checks*. Each check has a `name`, a
`type` (dispatched to a built-in implementation), arbitrary type-specific
params, and a `required` flag. The deliverable is accepted only if every
required check passes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

import yaml


@dataclass
class Check:
    name: str
    type: str
    params: Dict[str, Any] = field(default_factory=dict)
    required: bool = True

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Check":
        d = dict(d)
        name = d.pop("name", None)
        ctype = d.pop("type", None)
        required = bool(d.pop("required", True))
        if not name or not ctype:
            raise ValueError(f"check missing 'name' or 'type': {d}")
        # everything else is type-specific params
        return cls(name=name, type=ctype, params=d, required=required)


@dataclass
class Contract:
    name: str
    checks: List[Check] = field(default_factory=list)
    version: str = "1"
    description: str = ""

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Contract":
        checks = [Check.from_dict(c) for c in d.get("checks", [])]
        return cls(
            name=d.get("name", "unnamed"),
            checks=checks,
            version=str(d.get("version", "1")),
            description=d.get("description", ""),
        )


def load_contract(path: str) -> Contract:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"contract file {path} must be a YAML mapping")
    return Contract.from_dict(data)
