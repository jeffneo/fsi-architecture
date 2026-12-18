"""T63 Mifos: verified, consented household links for the loan officer's view (README T63).

Mifos X (the openMF web app) is an Angular client over Apache Fineract's REST API: it keeps no data of its own. Its
"portal JSON" for a client is what it loads from Fineract: GET /v1/clients/{clientId} and the rows of a registered
client datatable, GET /v1/datatables/cf_household/{clientId} (household reference, verification, consent and
correction columns). The fixture is that pair per client, verbatim, as the web app's backend receives it.

Normalized: one record per client: clientId, verifiedHousehold (the household reference, or null), consent, status
and the other clients sharing its mobile number (the number itself is never kept). Effect (lending bundle): Party per
client, BorrowerHousehold per household and MEMBER_OF_HOUSEHOLD for each consented, verified row; a corrected row
keeps its history with effectiveTo set to the correction date.

README acceptance: "Require consent and a correction path for shared phones." A row without consent is withheld (no
link, counted in the outcome); an unverified row is not loaded; clients sharing a mobile number are reported, never
merged or linked on the phone alone; a link an officer corrected (unlinked) ends at the correction date rather than
being deleted, so the household view stops showing it and the audit trail keeps it.
"""

from __future__ import annotations

import json
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, node, rel

HERE = Path(__file__).parent
RUN = "x-t63"
SOURCE = "mifos"
TENANTS = {"default": "N"}


def _date(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, list):
        return f"{v[0]:04d}-{v[1]:02d}-{v[2]:02d}"
    return str(v)[:10]


def _ts(day: str | None) -> str | None:
    return f"{day}T00:00:00Z" if day else None


def _cid(c: dict, ft: str) -> str:
    return c.get("externalId") or f"T63-{ft}-client-{c['id']}"


def parse(raw: bytes) -> tuple[list[dict], list[dict], dict]:
    doc = json.loads(raw)
    ft = doc["tenantIdentifier"]
    tenant = TENANTS.get(ft)
    if tenant is None:
        raise ValueError(f"Fineract tenant {ft!r} is not mapped to a Connected Finance tenant")
    phones: dict[str, list[str]] = {}
    for e in doc["clients"]:
        if e["client"].get("mobileNo"):
            phones.setdefault(e["client"]["mobileNo"].replace(" ", ""), []).append(_cid(e["client"], ft))
    recs, links, counts = [], [], {"linked": 0, "corrected": 0, "withheldNoConsent": 0, "unverified": 0}
    for e in doc["clients"]:
        c = e["client"]
        cid = _cid(c, ft)
        shared = sorted(x for x in phones.get((c.get("mobileNo") or "").replace(" ", ""), []) if x != cid)
        status, household, consent = "none", None, False
        for row in sorted(e.get("household", []), key=lambda r: (_date(r.get("verified_on")) or "", r["id"])):
            consent = bool(row.get("consent_given"))
            if not consent:
                status, household = "withheld-no-consent", None
                counts["withheldNoConsent"] += 1
                continue
            if not row.get("verified"):
                status, household = "unverified", None
                counts["unverified"] += 1
                continue
            corrected = _date(row.get("corrected_on"))
            links.append({"tenant": tenant, "ft": ft, "client": cid, "internalId": c["id"],
                          "household": row["household_ref"], "rowId": row["id"],
                          "consentRef": row["consent_ref"], "verifiedBy": row.get("verified_by"),
                          "from": _date(row["verified_on"]), "to": corrected})
            if corrected:
                status, household = "corrected", None
                counts["corrected"] += 1
            else:
                status, household = "linked", row["household_ref"]
                counts["linked"] += 1
        recs.append({"tenant": tenant, "clientId": cid, "name": c.get("displayName"),
                     "partyType": "Company" if (c.get("legalForm") or {}).get("id") == 2 else "Person",
                     "activatedOn": _date(c.get("activationDate")), "verifiedHousehold": household,
                     "consent": consent, "status": status, "sharedPhoneWith": shared})
    recs.sort(key=lambda r: r["clientId"])
    links.sort(key=lambda r: (r["household"], r["client"], r["rowId"]))
    shared_groups = sorted({tuple(sorted(v)) for v in phones.values() if len(v) > 1})
    return recs, links, {"exportedAt": doc["exportedAt"], "counts": counts,
                         "sharedPhones": [list(g) for g in shared_groups]}


def exchange(raw: bytes, case: str) -> Exchange:
    recs, links, meta = parse(raw)
    obs = meta["exportedAt"]
    eff = Effect()
    linked_clients = {lk["client"] for lk in links}
    for r in recs:
        if r["clientId"] in linked_clients:
            eff.nodes.append(node("Party", {"tenant": r["tenant"], "id": r["clientId"]}, name=r["name"],
                                  partyType=r["partyType"], source=SOURCE, sourceId=f"client:{r['clientId']}",
                                  version=1, observedAt=obs, effectiveFrom=_ts(r["activatedOn"]), run=RUN))
    for hh in sorted({(lk["tenant"], lk["household"]) for lk in links}):
        first = min(lk["from"] for lk in links if (lk["tenant"], lk["household"]) == hh)
        eff.nodes.append(node("BorrowerHousehold", {"tenant": hh[0], "id": hh[1]}, source=SOURCE,
                              sourceId=f"household:{hh[1]}", version=1, observedAt=obs, effectiveFrom=_ts(first),
                              run=RUN))
    for lk in links:
        props = {"consentRef": lk["consentRef"], "verifiedBy": lk["verifiedBy"], "observedAt": obs,
                 "effectiveFrom": _ts(lk["from"]), "run": RUN}
        if lk["to"]:
            props["effectiveTo"] = _ts(lk["to"])
        eff.rels.append(rel("MEMBER_OF_HOUSEHOLD", ("Party", {"tenant": lk["tenant"], "id": lk["client"]}),
                            ("BorrowerHousehold", {"tenant": lk["tenant"], "id": lk["household"]}),
                            {"tenant": lk["tenant"], "source": SOURCE,
                             "sourceId": f"cf_household:{lk['internalId']}:{lk['rowId']}", "version": 1}, **props))
    outcome = {"clients": len(recs), **meta["counts"], "sharedPhones": meta["sharedPhones"],
               "mergedOnPhone": 0}
    return Exchange(normalized=[{k: v for k, v in r.items() if k not in ("name", "partyType", "activatedOn")}
                                for r in recs], effect=eff, outcome=outcome)


CONTRACT = Contract(
    id="T63",
    source_format="Mifos X portal JSON: Fineract GET /v1/clients/{clientId} plus the client's rows of the registered "
                  "datatable cf_household (GET /v1/datatables/cf_household/{clientId}), per client",
    ontology="lending",
    cases=[Case("happy", "fixtures/happy.json",
                "Two consented, verified clients form household T63-HH1; a third client has no household rows and "
                "gets no link."),
           Case("edge", "fixtures/edge.json",
                "README acceptance: consent and a correction path for shared phones. Three clients share one family "
                "phone: one is a verified, consented member of T63-HH2; one has no household row and stays separate "
                "(reported as sharing the phone, never merged or linked on it); one was linked to T63-HH2 by mistake "
                "and corrected by the officer, so the link keeps its history with effectiveTo at the correction "
                "date. A client who withheld consent gets no link, and an unverified row is not loaded. What the "
                "fixture cannot show: the officer-facing correction screen itself (a Mifos UI flow).")],
    exchange=exchange,
    live=None,
    live_blocker="Not meaningful as a separate check. Mifos X (openMF web-app) is a static Angular client with no "
                 "data store and no API of its own: every record it shows comes from Fineract's REST API, which T62 "
                 "verifies live (Fineract 1.15.0 container). Running the web-app container here would prove only "
                 "that static files are served, not a data exchange. The parts specific to T63 (the cf_household "
                 "datatable and its consent and correction columns) are a deployment's own Fineract datatable, "
                 "not shipped by Mifos, so there is no upstream product version to verify them against.",
    activation="Register the cf_household datatable on m_client in the bank's Fineract (household_ref, verified, "
               "verified_by, verified_on, consent_given, consent_ref, corrected_on) and have the Mifos backend "
               "export GET /clients/{id} with the datatable rows per client, as in fixtures/happy.json.",
    upstream="Mifos X web-app over Apache Fineract 1.15.0 REST API v1 (clients, datatables)",
    license="MPL-2.0 (Mifos X web-app); Apache-2.0 (Fineract)",
)
