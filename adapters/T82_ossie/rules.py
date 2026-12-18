"""The definition of control, translated from Ossie into Cypher and SQL, and back.

Ossie states control as the derivation of the relationship Party.controls. The bridge supports exactly the forms the
README's ontology fixture needs and refuses anything else, so an unsupported definition can never be applied silently:

  EXISTS ( OwnershipAssertion.owner(Party) AND OwnershipAssertion.owned(controlled)
           AND OwnershipAssertion.verified_control )                   -> verified_control_each_hop
  EXISTS ( OwnershipAssertion.owner(Party) AND OwnershipAssertion.owned(controlled)
           AND OwnershipAssertion.stake > N )                          -> stake_above_threshold_each_hop, N bps

"Each hop" comes from Party.ultimately_controls, which chains Party.controls; the bridge checks that rule is the
same chain in every version. Cypher predicates apply to one OwnershipAssertion variable; SQL predicates to one row of
the semantic model's ownership dataset.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

VERIFIED = "verified_control_each_hop"
STAKE = "stake_above_threshold_each_hop"
RULES = (VERIFIED, STAKE)
_HOP = r"EXISTS \( OwnershipAssertion\.owner\(Party\) AND OwnershipAssertion\.owned\(controlled\) AND {cond} \)"
_PATTERNS = {
    VERIFIED: re.compile("^" + _HOP.format(cond=r"OwnershipAssertion\.verified_control") + "$"),
    STAKE: re.compile("^" + _HOP.format(cond=r"OwnershipAssertion\.stake > (?P<n>\d{1,5})") + "$"),
}
CHAIN = ["Party.controls(controlled)", "Party.ultimately_controls.controls(controlled)"]


class UnsupportedRule(ValueError):
    pass


def _canon(expr: str) -> str:
    return re.sub(r"\s+", " ", expr).strip()


@dataclass(frozen=True)
class Rule:
    rule: str
    threshold_bps: int | None
    expression: str  # the Ossie derived_by, whitespace-normalized

    def cypher(self, var: str) -> str:
        """Literal predicate on one OwnershipAssertion: what the per-version graph document's query uses."""
        return f"{var}.verifiedControl" if self.rule == VERIFIED else f"{var}.stakeBps > {self.threshold_bps}"

    def sql(self) -> str:
        """Predicate on one row of the semantic model's ownership dataset."""
        return "verified_control" if self.rule == VERIFIED else f"stake_bps > {self.threshold_bps}"

    @property
    def summary(self) -> str:
        return ("a verified-control assertion on every hop" if self.rule == VERIFIED else
                f"a stake above {self.threshold_bps} bps on every hop, verified or not")


def parse(expression: str) -> Rule:
    e = _canon(expression)
    for rule, pat in _PATTERNS.items():
        m = pat.match(e)
        if m:
            n = int(m.group("n")) if "n" in pat.groupindex else None
            if n is not None and not 0 <= n < 10000:
                raise UnsupportedRule(f"threshold {n} bps is outside 0..9999")
            return Rule(rule, n, e)
    raise UnsupportedRule(f"Party.controls derived_by is not a supported definition of control: {e!r}")


def from_version(v) -> Rule:
    """The control rule of one Ossie version (documents.Version)."""
    rel = v.relationship("Party.controls")
    if len(rel.get("derived_by", [])) != 1:
        raise UnsupportedRule("Party.controls must have exactly one derived_by expression")
    chain = [_canon(x) for x in v.relationship("Party.ultimately_controls").get("derived_by", [])]
    if chain != CHAIN:
        raise UnsupportedRule(f"Party.ultimately_controls must chain Party.controls: {CHAIN}, got {chain}")
    return parse(rel["derived_by"][0])


def dispatch(var: str, ov: str = "ov") -> str:
    """The predicate the main graph contract's tools use: the rule is read from the loaded OntologyVersion node, so
    one canonical query serves every version and the caller cannot pass a rule the graph has not loaded."""
    return (f"CASE {ov}.controlRule WHEN '{VERIFIED}' THEN {var}.verifiedControl "
            f"WHEN '{STAKE}' THEN {var}.stakeBps > {ov}.thresholdBps END")


def from_cypher(predicate: str, var: str) -> Rule:
    """Reverse of Rule.cypher: the round trip from a generated graph document back to the Ossie expression."""
    p = _canon(predicate)
    hop = "EXISTS ( OwnershipAssertion.owner(Party) AND OwnershipAssertion.owned(controlled) AND {} )"
    if p == f"{var}.verifiedControl":
        return Rule(VERIFIED, None, hop.format("OwnershipAssertion.verified_control"))
    m = re.fullmatch(rf"{re.escape(var)}\.stakeBps > (\d{{1,5}})", p)
    if m:
        return Rule(STAKE, int(m.group(1)), hop.format(f"OwnershipAssertion.stake > {m.group(1)}"))
    raise UnsupportedRule(f"not a generated control predicate: {p!r}")
