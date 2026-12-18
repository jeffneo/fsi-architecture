"""Regenerate this bundle's synthetic fixtures: uv run python seed/fixtures/bundles/research/generate.py (Phase 8)."""
import csv
from pathlib import Path

OUT = Path(__file__).resolve().parent
(OUT / "documents").mkdir(parents=True, exist_ok=True)
OBS, D0 = "2026-06-05T00:00:00Z", "2025-01-01T00:00:00Z"
ENV = ["source", "observedAt", "effectiveFrom", "effectiveTo"]


def z(d):
    return d if d is None or "T" in d else f"{d}T00:00:00Z"


def write(name, cols, recs, source):
    with (OUT / name).open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols + ENV, lineterminator="\n")
        w.writeheader()
        for r in recs:
            r = {"source": source, "observedAt": OBS, "effectiveFrom": D0, "effectiveTo": None, **r}
            r["effectiveFrom"], r["effectiveTo"] = z(r["effectiveFrom"]), z(r["effectiveTo"])
            w.writerow({k: ("" if r.get(k) is None else r[k]) for k in cols + ENV})


C, P = "Company", "Person"
parties = [
    # S06 suppliers and portfolio companies
    ("RS-P-CORV", "Corvane Industries AG", C), ("RS-P-CPLA", "Corvane Plastics GmbH", C),
    ("RS-P-PWS", "Polymerwerk Saale GmbH", C), ("RS-P-CLOG", "Corvane Logistics GmbH", C),
    ("RS-P-CPAS", "Corvan Plastik A.S.", C), ("RS-P-LYMT", "Lyonnaise Moulage SAS", C),
    ("RS-P-PC1", "Ardent Packaging Ltd", C), ("RS-P-PC2", "Bellhaven Foods Ltd", C),
    ("RS-P-PC3", "Calder Medical Ltd", C), ("RS-P-PC4", "Dunmore Tools Ltd", C),
    ("RS-P-PC5", "Eskdale Pharma Ltd", C), ("RS-P-PC6", "Fallow Brewing Ltd", C),
    # S09 issuers and suppliers
    ("RS-P-HELIX", "Helix Wafer Corp", C), ("RS-P-NORV", "Norvale Semiconductor plc", C),
    ("RS-P-QUIN", "Quintar Devices Ltd", C), ("RS-P-SORR", "Sorrel Automotive AG", C),
    ("RS-P-TAV", "Tavish Optics Ltd", C), ("RS-P-HLXB", "Helixa Biotech plc", C), ("RS-P-VARD", "Vardo Sensors AS", C),
    # S21 deal participants, people and covered companies
    ("RS-P-FENW", "Fenwick Capital LLP", C), ("RS-P-LISL", "Lisle & Co LLP", C), ("RS-P-KERR1", "Dr Aine Kerr", P),
    ("RS-P-KERR2", "Aine M. Kerr", P), ("RS-P-TARR", "Tarrant Holdings plc", C), ("RS-P-HALE1", "John Hale", P),
    ("RS-P-HALE2", "Jon Hale", P), ("RS-P-WREN", "Wren Logistics Ltd", C), ("RS-P-BRAN", "Brannock Partners LLP", C),
    ("RS-P-BRDT", "Ola Brandt", P),
    # S35 partners, executives, targets and prior boards
    ("RS-P-GBARR", "Gideon Barr", P), ("RS-P-PCHO", "Priya Cho", P), ("RS-P-MHOLT", "Maren Holt", P),
    ("RS-P-TWREN", "Tobias Wren", P), ("RS-P-ICALL", "Ines Calloway", P), ("RS-P-RDUTT", "Ravi Dutt", P),
    ("RS-P-SVOSS", "Selma Voss", P), ("RS-P-QUILL", "Quill Robotics Ltd", C), ("RS-P-VESP", "Vesper Labs Ltd", C),
    ("RS-P-KILN", "Kilnworth Payments Ltd", C), ("RS-P-ORRIN", "Orrin Systems Ltd", C),
    ("RS-P-LARK", "Lark Medical Ltd", C), ("RS-P-SABLE", "Sable Fintech Ltd", C),
]
write("parties.csv", ["id", "name", "partyType"], [{"id": i, "name": n, "partyType": t} for i, n, t in parties],
      "entity-master")

# ---------------------------------------------------------------- S06 procurement extracts (vendor, invoice)
write("portfolio_companies.csv", ["portfolioId", "companyId", "ownerTeam"], [
    {"portfolioId": "RS-PF-FUND3", "companyId": c, "ownerTeam": t} for c, t in (
        ("RS-P-PC1", "ops-industrials"), ("RS-P-PC2", "ops-consumer"), ("RS-P-PC3", "ops-healthcare"),
        ("RS-P-PC4", "ops-industrials"), ("RS-P-PC5", "ops-healthcare"), ("RS-P-PC6", "ops-consumer"))],
    "fund-admin")


def inv(i, co, vendor, minor, day, scope=None):
    return {"invoiceId": i, "companyId": co, "vendorName": vendor, "amountMinor": minor, "currency": "EUR",
            "invoiceDate": day, "scope": scope, "effectiveFrom": day}


write("invoices.csv", ["invoiceId", "companyId", "vendorName", "amountMinor", "currency", "invoiceDate", "scope"], [
    inv("RS-INV-101", "RS-P-PC1", "CORVANE PLASTICS GMBH", 12_500_000, "2025-03-10"),
    inv("RS-INV-102", "RS-P-PC1", "CORVANE PLASTICS GMBH", 9_800_000, "2025-09-12"),
    inv("RS-INV-201", "RS-P-PC2", "Corvane Plastics", 4_400_000, "2025-04-02"),
    inv("RS-INV-301", "RS-P-PC3", "Polymerwerk Saale", 7_150_000, "2025-06-01"),
    inv("RS-INV-401", "RS-P-PC4", "Corvane Logistics GmbH", 2_300_000, "2025-05-20"),
    inv("RS-INV-501", "RS-P-PC5", "Corvane Plastics GmbH", 6_600_000, "2025-07-07", "deal-eskdale"),
    inv("RS-INV-502", "RS-P-PC5", "Lyonnaise Moulage", 3_100_000, "2025-08-19", "deal-eskdale"),
    inv("RS-INV-601", "RS-P-PC6", "Corvan Plastik A.S.", 1_900_000, "2025-02-14"),
], "procurement-extract")
write("vendor_aliases.csv", ["vendorName", "partyId", "method"], [
    {"vendorName": v, "partyId": p, "method": m} for v, p, m in (
        ("CORVANE PLASTICS GMBH", "RS-P-CPLA", "exact"), ("Corvane Plastics", "RS-P-CPLA", "alias-table"),
        ("Polymerwerk Saale", "RS-P-PWS", "alias-table"), ("Corvane Logistics GmbH", "RS-P-CLOG", "exact"),
        ("Corvane Plastics GmbH", "RS-P-CPLA", "exact"), ("Corvan Plastik A.S.", "RS-P-CPAS", "exact"),
        ("Lyonnaise Moulage", "RS-P-LYMT", "alias-table"))], "vendor-master")
write("facilities.csv", ["id", "name", "country", "scope"], [
    {"id": "RS-SITE-HALLE", "name": "Halle (Saale) extrusion plant", "country": "DE"},
    {"id": "RS-SITE-BREMEN", "name": "Bremen distribution centre", "country": "DE"},
    {"id": "RS-SITE-IZMIR", "name": "Izmir moulding plant", "country": "TR"},
    {"id": "RS-SITE-LYON", "name": "Lyon moulding plant", "country": "FR"},
    {"id": "RS-SITE-TAINAN", "name": "Tainan fab 2", "country": "TW"},
    {"id": "RS-SITE-MALMO", "name": "Malmo biologics plant", "country": "SE"},
    {"id": "RS-SITE-OSLO", "name": "Oslo sensor line", "country": "NO"},
], "supplier-master")
write("facility_operators.csv", ["companyId", "siteId"], [
    {"companyId": "RS-P-CPLA", "siteId": "RS-SITE-HALLE", "effectiveFrom": "2020-01-01"},
    {"companyId": "RS-P-PWS", "siteId": "RS-SITE-HALLE", "effectiveFrom": "2026-03-01"},
    {"companyId": "RS-P-CLOG", "siteId": "RS-SITE-BREMEN"}, {"companyId": "RS-P-CPAS", "siteId": "RS-SITE-IZMIR"},
    {"companyId": "RS-P-LYMT", "siteId": "RS-SITE-LYON"}, {"companyId": "RS-P-HELIX", "siteId": "RS-SITE-TAINAN"},
    {"companyId": "RS-P-HLXB", "siteId": "RS-SITE-MALMO"}, {"companyId": "RS-P-VARD", "siteId": "RS-SITE-OSLO"},
], "supplier-master")
write("corporate_parents.csv", ["childId", "parentId", "stakeBps", "controlVerified", "basis"], [
    {"childId": "RS-P-CPLA", "parentId": "RS-P-CORV", "stakeBps": 10000, "controlVerified": "true",
     "basis": "registry", "effectiveFrom": "2018-01-01"},
    {"childId": "RS-P-PWS", "parentId": "RS-P-CORV", "stakeBps": 10000, "controlVerified": "true",
     "basis": "filing", "effectiveFrom": "2026-02-01"},
    {"childId": "RS-P-CLOG", "parentId": "RS-P-CORV", "stakeBps": 10000, "controlVerified": "true",
     "basis": "registry"},
], "registry")

# ---------------------------------------------------------------- S09 holdings, supply links (scoped documents)
write("holdings.csv", ["portfolioId", "positionId", "securityId", "issuerId", "marketValueMinor", "currency"], [
    {"portfolioId": "RS-PF-EVT", "positionId": f"RS-POS-{n}", "securityId": s, "issuerId": i,
     "marketValueMinor": mv, "currency": "USD"} for n, s, i, mv in (
        (1, "RS-S-HELX", "RS-P-HELIX", 400_000_000), (2, "RS-S-NORV", "RS-P-NORV", 650_000_000),
        (3, "RS-S-QUIN", "RS-P-QUIN", 300_000_000), (4, "RS-S-SORR", "RS-P-SORR", 280_000_000),
        (5, "RS-S-TAV", "RS-P-TAV", 150_000_000), (6, "RS-S-HLXB", "RS-P-HLXB", 220_000_000))],
    "fund-accounting")
write("supply_links.csv", ["id", "buyerId", "sellerId", "product", "published", "docId", "paragraph", "scope"], [
    {"id": "RS-L1", "buyerId": "RS-P-NORV", "sellerId": "RS-P-HELIX", "product": "300mm wafers",
     "published": "2026-02-10", "docId": "RS-DOC-1", "paragraph": 2, "effectiveFrom": "2026-02-10"},
    {"id": "RS-L2", "buyerId": "RS-P-QUIN", "sellerId": "RS-P-NORV", "product": "power management ICs",
     "published": "2025-11-03", "docId": "RS-DOC-2", "paragraph": 1, "effectiveFrom": "2025-11-03"},
    {"id": "RS-L3", "buyerId": "RS-P-SORR", "sellerId": "RS-P-HELIX", "product": "sensor wafers",
     "published": "2026-06-02", "docId": "RS-DOC-3", "paragraph": 1, "effectiveFrom": "2026-06-02"},
    {"id": "RS-L4", "buyerId": "RS-P-TAV", "sellerId": "RS-P-HELIX", "product": "optical wafers",
     "published": "2026-01-20", "docId": None, "paragraph": None, "scope": "mnpi", "effectiveFrom": "2026-01-20"},
    {"id": "RS-L5", "buyerId": "RS-P-TAV", "sellerId": "RS-P-VARD", "product": "image sensors",
     "published": "2026-03-01", "docId": None, "paragraph": None, "scope": "mnpi", "effectiveFrom": "2026-03-01"},
], "research-linking")
docs = {
    "RS-DOC-1": ("Norvale Semiconductor plc: annual report 2025 (extract)", "2026-02-10", [
        "Norvale designs mixed-signal and power devices for industrial and automotive customers.",
        ("Our wafer supply is concentrated: Helix Wafer Corp supplies the majority of our 300mm wafers from its "
         "Tainan fab 2 under a multi-year agreement."),
        "We continue to qualify a second source and expect it to contribute from 2027."]),
    "RS-DOC-2": ("Quintar Devices Ltd: supplier day notes", "2025-11-03", [
        "Quintar sources its power management ICs from Norvale Semiconductor under a framework agreement.",
        "Management described inventory of roughly eight weeks for those parts."]),
    "RS-DOC-3": ("Sorrel Automotive AG: press release", "2026-06-02", [
        ("Sorrel Automotive confirms that sensor wafers for its driver-assistance modules come from Helix Wafer Corp; "
         "it is assessing the effect of the Tainan fire on deliveries.")]),
}
for did, (title, pub, paras) in docs.items():
    head = f"id: {did}\ntitle: {title}\nscope: research\npublished: {pub}\nformat: text (stands in for a scoped PDF)\n"
    (OUT / "documents" / f"{did}.txt").write_text(head + "---\n" + "\n\n".join(paras) + "\n")

# ---------------------------------------------------------------- S21 deals, directors, mandates
write("deals.csv", ["id", "name", "scope"], [
    {"id": "RS-DEAL-ORCA", "name": "Project Orca (Morrow Analytics)", "scope": "deal-orca"},
    {"id": "RS-DEAL-PIKE", "name": "Project Pike", "scope": "deal-pike"},
    {"id": "RS-DEAL-SKATE", "name": "Project Skate", "scope": "deal-skate"},
], "deal-room")
write("deal_participants.csv", ["dealId", "partyId", "role"], [
    {"dealId": d, "partyId": p, "role": r} for d, p, r in (
        ("RS-DEAL-ORCA", "RS-P-FENW", "co-investor"), ("RS-DEAL-ORCA", "RS-P-LISL", "adviser"),
        ("RS-DEAL-ORCA", "RS-P-KERR1", "director"), ("RS-DEAL-PIKE", "RS-P-HALE1", "director"),
        ("RS-DEAL-PIKE", "RS-P-LISL", "adviser"), ("RS-DEAL-SKATE", "RS-P-BRAN", "co-investor"),
        ("RS-DEAL-SKATE", "RS-P-BRDT", "director"))], "deal-room")
write("identities.csv", ["fromId", "toId", "verified", "method"], [
    {"fromId": "RS-P-KERR1", "toId": "RS-P-KERR2", "verified": "true", "method": "registry match on passport"},
    {"fromId": "RS-P-HALE1", "toId": "RS-P-HALE2", "verified": "false", "method": "name similarity only"},
], "identity-resolution")
write("mandates.csv", ["id", "name", "restrictionType", "memoRef", "scope"], [
    {"id": "RS-M-1", "name": "Sell-side mandate: Tarrant Holdings", "restrictionType": "sell-side-advisory",
     "memoRef": "CNS-2026-014", "scope": "counsel", "effectiveFrom": "2025-11-01"},
    {"id": "RS-M-2", "name": "Fenwick Capital: litigation hold", "restrictionType": "litigation",
     "memoRef": "CNS-2025-031", "scope": "counsel", "effectiveFrom": "2025-06-01"},
    {"id": "RS-M-3", "name": "Wren Logistics refinancing", "restrictionType": "lender-side",
     "memoRef": "CNS-2025-002", "scope": "counsel"},
    {"id": "RS-M-4", "name": "Brannock Partners fund raise", "restrictionType": "placement-agent",
     "memoRef": "CNS-2026-020", "scope": "counsel", "effectiveFrom": "2026-04-15"},
], "conflicts-register")
write("mandate_coverage.csv", ["mandateId", "partyId"], [
    {"mandateId": m, "partyId": p, "effectiveFrom": f} for m, p, f in (
        ("RS-M-1", "RS-P-TARR", "2025-11-01"), ("RS-M-2", "RS-P-FENW", "2025-06-01"),
        ("RS-M-3", "RS-P-WREN", "2025-01-01"), ("RS-M-4", "RS-P-BRAN", "2026-04-15"))], "conflicts-register")

# ---------------------------------------------------------------- board seats (S21 directors, S35 prior boards)
def seat(i, holder, co, role, start, end, firm, scope=None):
    return {"id": i, "holderId": holder, "companyId": co, "role": role, "startDate": start, "endDate": end,
            "nominatedByFirm": "true" if firm else "false", "scope": scope}


write("board_seats.csv", ["id", "holderId", "companyId", "role", "startDate", "endDate", "nominatedByFirm", "scope"], [
    seat("RS-SEAT-1", "RS-P-GBARR", "RS-P-ORRIN", "non-executive director", "2020-01-15", "2023-01-31", True),
    seat("RS-SEAT-2", "RS-P-MHOLT", "RS-P-ORRIN", "independent director", "2019-03-01", "2022-06-30", False),
    seat("RS-SEAT-3", "RS-P-TWREN", "RS-P-LARK", "independent director", "2015-01-05", "2016-01-29", False),
    seat("RS-SEAT-4", "RS-P-PCHO", "RS-P-LARK", "non-executive director", "2016-06-01", "2019-05-31", True),
    seat("RS-SEAT-5", "RS-P-ICALL", "RS-P-ORRIN", "independent director", "2021-01-04", None, False),
    seat("RS-SEAT-6", "RS-P-RDUTT", "RS-P-SABLE", "independent director", "2018-02-01", "2024-02-29", False),
    seat("RS-SEAT-7", "RS-P-PCHO", "RS-P-SABLE", "non-executive director", "2019-01-01", "2023-12-31", True,
         "fund-iv-confidential"),
    seat("RS-SEAT-8", "RS-P-SVOSS", "RS-P-ORRIN", "independent director", "2022-12-01", "2023-03-31", False),
    seat("RS-SEAT-21", "RS-P-KERR2", "RS-P-TARR", "non-executive director", "2024-03-01", None, False),
    seat("RS-SEAT-22", "RS-P-HALE2", "RS-P-WREN", "non-executive director", "2023-01-01", None, False),
    seat("RS-SEAT-23", "RS-P-BRDT", "RS-P-WREN", "non-executive director", "2022-05-01", "2026-01-31", False),
], "board-registry")

# ---------------------------------------------------------------- S35 executives and consent
write("executives.csv", ["personId", "companyId", "title"], [
    {"personId": p, "companyId": c, "title": t, "effectiveFrom": f} for p, c, t, f in (
        ("RS-P-MHOLT", "RS-P-QUILL", "Chief Executive Officer", "2025-09-01"),
        ("RS-P-TWREN", "RS-P-QUILL", "Chief Financial Officer", "2024-01-01"),
        ("RS-P-ICALL", "RS-P-QUILL", "Chief Technology Officer", "2023-06-01"),
        ("RS-P-RDUTT", "RS-P-KILN", "Chief Operating Officer", "2025-01-01"),
        ("RS-P-SVOSS", "RS-P-VESP", "Chief Executive Officer", "2024-05-01"))], "crm")
write("consents.csv", ["id", "personId", "status"], [
    {"id": "RS-CC-1", "personId": "RS-P-MHOLT", "status": "granted", "effectiveFrom": "2025-10-01"},
    {"id": "RS-CC-2", "personId": "RS-P-TWREN", "status": "granted", "effectiveFrom": "2024-02-01"},
    {"id": "RS-CC-3", "personId": "RS-P-ICALL", "status": "granted", "effectiveFrom": "2023-07-01",
     "effectiveTo": "2026-03-01"},
    {"id": "RS-CC-4", "personId": "RS-P-ICALL", "status": "withdrawn", "effectiveFrom": "2026-03-01"},
    {"id": "RS-CC-5", "personId": "RS-P-RDUTT", "status": "granted", "effectiveFrom": "2025-02-01"},
    {"id": "RS-CC-6", "personId": "RS-P-SVOSS", "status": "granted", "effectiveFrom": "2024-06-01"},
], "consent-register")
print("written", sorted(p.name for p in OUT.rglob("*.*")))
