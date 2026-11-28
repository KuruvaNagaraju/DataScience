"""Playbook contract. A playbook = declared requirements + slot filler + pure compute function."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

from ..datastore import DataStore


@dataclass
class Step:
    label: str
    formula: str
    values: str
    result: str


@dataclass
class Result:
    playbook_id: str
    title: str
    headline: str
    steps: list[Step] = field(default_factory=list)
    tables: list[tuple[str, pd.DataFrame]] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    data_used: dict[str, list[str]] = field(default_factory=dict)
    payload: dict = field(default_factory=dict)   # machine-readable numbers (used by tests)
    status: str = "ok"                            # ok | needs_clarification | unsupported


@dataclass
class SlotOutcome:
    slots: dict
    missing: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class Playbook:
    id: str
    kind: str                      # analytical | what_if
    title: str
    description: str
    examples: list[str]
    keywords: list[str]
    requires: dict[str, list[str]]
    fill_slots: Callable[[str, DataStore], SlotOutcome]
    run: Callable[[dict, DataStore], Result]


REGISTRY: dict[str, Playbook] = {}


def register(pb: Playbook) -> Playbook:
    if pb.id in REGISTRY:
        raise ValueError(f"duplicate playbook id {pb.id}")
    REGISTRY[pb.id] = pb
    return pb
