"""The adapter contract: what every catalog adapter declares (docs/adr/006).

README: "For each entry, implement a happy-path exchange and the stated edge case. Capture source record, normalized
result, expected graph or operational effect and actual outcome." And: "A mock passing a contract test earns fixture
only. A running product exchanging data under test earns live verified for that exact version."

An adapter directory adapters/Txx_<slug>/ holds:
  contract.py            CONTRACT = Contract(...) and the exchange function
  fixtures/<case>.<ext>  source records in the vendor's own format (FIX tag-value, OTLP JSON, HCL, CSV, ...)
  expected/<case>.json   the answer key: {"normalized": [...], "effect": {...} | null, "outcome": {...}}
  schema/normalized.schema.json   JSON Schema of one normalized record (the manifest's outputSchema)
  live/compose.yml       (services only) the pinned product container(s), loopback ports, healthchecks
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

CASE_NAMES = ("happy", "edge")


def node(label: str, key: dict, **props) -> dict:
    """A node upsert: MERGE on the label's KEY (tenant, id), then SET props (the envelope included)."""
    return {"label": label, "key": dict(key), "props": props}


def rel(type_: str, start: tuple[str, dict], end: tuple[str, dict], key: dict, **props) -> dict:
    """A relationship upsert between two node keys: MERGE on (tenant, source, sourceId, version), then SET props."""
    return {"type": type_, "from": {"label": start[0], "key": dict(start[1])},
            "to": {"label": end[0], "key": dict(end[1])}, "key": dict(key), "props": props}


@dataclass
class Effect:
    """The expected graph effect of one exchange, in the terms of an ontology document (core or a bundle)."""
    nodes: list[dict] = field(default_factory=list)
    rels: list[dict] = field(default_factory=list)

    def to_json(self) -> dict:
        return {"nodes": self.nodes, "rels": self.rels}


@dataclass
class Exchange:
    normalized: list[dict]      # the logical projection the README's "Data and format" names, one dict per record
    effect: Effect | None       # graph effect, or None when the adapter's effect is operational only
    outcome: dict               # the operational effect: accepted, rejected with reasons, alerts, metrics, ...

    def to_json(self) -> dict:
        return {"normalized": self.normalized, "effect": self.effect.to_json() if self.effect else None,
                "outcome": self.outcome}


@dataclass
class Case:
    name: str                   # "happy" and "edge" are required; more are allowed
    fixture: str                # path relative to the adapter directory
    note: str                   # what the case proves; for "edge", the README acceptance check it exercises


@dataclass
class LiveResult:
    version: str                # the product version the check talked to, as the product reports it
    exchange: Exchange          # what the adapter produced from the product's answer (compared to expected/happy)
    detail: dict = field(default_factory=dict)


@dataclass
class Live:
    """How to verify the adapter against the real product. The rule for every live check: send the happy fixture
    through the running product, read back what the product returns, and run the adapter on that. The result must
    equal expected/happy.json (live/round-trip), and the product must report the pinned version."""
    kind: Literal["service", "library", "tool"]   # service: a container from live/compose.yml; library: the pinned
    #                                               package runs in-process; tool: a local CLI (git, openssl, ...)
    version: str                                  # the exact version the check must see
    check: Callable[[Any], LiveResult]            # check(env: adapters.contract.live.LiveEnv) -> LiveResult
    compose: str | None = None                    # live/compose.yml for kind "service"
    compare: Literal["exact", "normalized", "outcome"] = "exact"  # which part of expected/happy.json must match
    note: str = ""


@dataclass
class Contract:
    id: str                                       # T-ID
    source_format: str                            # the vendor format of the fixtures, in words
    ontology: str | None                          # "core", a bundle name, or None (operational effect only)
    cases: list[Case]
    exchange: Callable[[bytes, str], Exchange]    # exchange(raw fixture bytes, case name) -> Exchange; pure
    output_schema: str = "schema/normalized.schema.json"
    live: Live | None = None
    live_blocker: str | None = None               # why no live check runs here (required when live is None)
    activation: str = ""                          # how to point the adapter at a real deployment
    run: str = ""                                 # the synthetic run its effects carry: x-<id lower>, e.g. x-t30
    upstream: str | None = None                   # upstream version the fixtures were written against
    license: str | None = None                    # the product's licence, as its project states it (README: check
    #                                               licensing for each target separately)

    def __post_init__(self):
        self.run = self.run or f"x-{self.id.lower()}"
