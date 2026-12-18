"""T65 FINOS Cloud Service Certification (Common Cloud Controls): control catalogs and the evidence register →
which assessment requirements are demonstrated for which cloud service (README T65).

Sources: a CCC catalog in its YAML layout (metadata, control-families, controls, assessment-requirements), and the
evidence register CSV (controlId, requirementId, service, evidenceId, owner, evidenceKind, assessor, signedOffAt,
expiresAt) with a '# ... as-of: <date>' header giving the evaluation date.
Normalized: one record per assessment requirement (catalog) or per evidence row (register): controlId, requirementId,
service, evidenceId, owner and status (no-evidence, demonstrated, document-only, expired).
Effect: none (operational).
Acceptance (README: "Require assessor sign-off. A linked document alone cannot demonstrate effectiveness."): a row
counts as demonstrated only with an assessor and a sign-off date and evidence not expired at the as-of date; a linked
document without sign-off is 'document-only' and expired evidence is 'expired'; both are reported as not demonstrated.
"""

from __future__ import annotations

import csv
import io
import re

import yaml

from adapters.contract import Case, Contract, Exchange


def from_catalog(doc: dict) -> list[dict]:
    service = doc["metadata"]["id"]
    out = []
    for fam in doc.get("control-families", []):
        for c in fam.get("controls", []):
            for ar in c.get("assessment-requirements", []):
                out.append({"controlId": c["id"], "requirementId": ar["id"], "service": service, "evidenceId": None,
                            "owner": None, "status": "no-evidence"})
    return out


def from_register(text: str) -> list[dict]:
    m = re.search(r"as-of:\s*(\d{4}-\d{2}-\d{2})", text)
    as_of = m.group(1) if m else None
    rows = csv.DictReader(io.StringIO("\n".join(ln for ln in text.splitlines() if not ln.startswith("#"))))
    out = []
    for r in rows:
        if not (r["assessor"] and r["signedOffAt"]):
            status = "document-only"
        elif r["expiresAt"] and as_of and r["expiresAt"] <= as_of:
            status = "expired"
        else:
            status = "demonstrated"
        out.append({"controlId": r["controlId"], "requirementId": r["requirementId"], "service": r["service"],
                    "evidenceId": r["evidenceId"], "owner": r["owner"], "status": status})
    return out


def exchange(raw: bytes, case: str) -> Exchange:
    text = raw.decode()
    first = next(ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#"))
    recs = from_register(text) if first.startswith("controlId,") else from_catalog(yaml.safe_load(text))
    recs.sort(key=lambda r: (r["service"], r["requirementId"], r["evidenceId"] or ""))
    reasons = {"no-evidence": "no evidence linked", "document-only": "linked document without assessor sign-off",
               "expired": "evidence expired"}
    outcome = {"controls": len({r["controlId"] for r in recs}), "requirements": len(recs),
               "demonstrated": sum(r["status"] == "demonstrated" for r in recs),
               "notDemonstrated": [{"requirementId": r["requirementId"], "reason": reasons[r["status"]],
                                    "owner": r["owner"]} for r in recs if r["status"] != "demonstrated"]}
    return Exchange(normalized=recs, effect=None, outcome=outcome)


CONTRACT = Contract(
    id="T65",
    source_format="FINOS Common Cloud Controls catalog YAML; control evidence register CSV "
                  "(controlId, service, evidenceId, owner, assessor sign-off)",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.catalog.yaml",
                "A synthetic object-storage catalog in the CCC layout: two families, three controls, four assessment "
                "requirements, imported with no evidence yet (nothing is demonstrated by a catalog alone)."),
           Case("edge", "fixtures/edge.evidence.csv",
                "README acceptance: of four evidence rows as of 2026-06-05, a config scan and a document both "
                "signed off by an assessor are demonstrated; a linked document with no assessor and a signed-off "
                "scan that expired on 2026-05-20 are not. Whether the evidence is genuine needs the real cloud "
                "account and assessor.")],
    exchange=exchange,
    live=None,
    live_blocker="Not run, and it cannot run here. CCC is a control catalog, not a running product. Live evidence "
                 "means running CCC assessment requirements against a real cloud object-storage service (for "
                 "example through a CCC-aligned scanner), and that needs a cloud provider account with credentials. "
                 "No such account exists in this environment, and the rules forbid sending data off the machine. "
                 "The catalog layout was checked against the upstream structure by reading it only. It was not "
                 "validated with an upstream schema tool, because no pinned CCC validator is published as a "
                 "package here.",
    activation="Import the CCC catalogs for the services in use (versioned), map them to the firm's cloud services, "
               "and feed the evidence register export (with assessor sign-off fields) to the adapter on each "
               "assessment cycle.",
    upstream="FINOS Common Cloud Controls catalog layout (2025 releases)",
    license="Apache-2.0",
)
