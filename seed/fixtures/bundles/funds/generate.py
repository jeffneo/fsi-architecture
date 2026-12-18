"""Regenerate this bundle's synthetic fixtures: uv run python seed/fixtures/bundles/funds/generate.py (Phase 8)."""
from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

OUT = Path(__file__).resolve().parent
OUT.mkdir(parents=True, exist_ok=True)
D0 = "2025-01-01"
OBS = "2026-06-05"


def ts(s):
    return None if s is None else datetime.fromisoformat(s if "T" in s else s + "T00:00:00").replace(tzinfo=UTC)


def d(s):
    return None if s is None else date.fromisoformat(s)


TS = pa.timestamp("us", tz="UTC")


def write(name, rows, types):
    """rows: list of dicts; types: column -> pyarrow type. Envelope columns are added: source, observedAt,
    effectiveFrom, effectiveTo (defaults below unless the row sets them)."""
    cols = dict(types)
    cols.setdefault("source", pa.string())
    cols.setdefault("observedAt", TS)
    cols.setdefault("effectiveFrom", TS)
    cols.setdefault("effectiveTo", TS)
    data = {c: [] for c in cols}
    for r in rows:
        r = {"source": name.split(".")[0], "observedAt": OBS, "effectiveFrom": D0, "effectiveTo": None, **r}
        for c, t in cols.items():
            v = r.get(c)
            if t == TS:
                v = ts(v)
            elif t == pa.date32():
                v = d(v)
            data[c].append(v)
    table = pa.table({c: pa.array(v, type=cols[c]) for c, v in data.items()})
    pq.write_table(table, OUT / name, compression="zstd")


S, I, B = pa.string(), pa.int64(), pa.bool_()

# ---------------------------------------------------------------- parties
C, Pn = "Company", "Person"
parties = [
    # S07 guarantee and support chains
    ("FD-P-HALV", "Halvard Holdings plc", C), ("FD-P-HFIN", "Halvard Finance BV", C),
    ("FD-P-HRE", "Halvard Real Estate AB", C), ("FD-P-NORD", "Nordlys Energi AS", C),
    ("FD-P-HSHIP", "Halvard Shipping ASA", C), ("FD-P-VEST", "Vestmark AG", C),
    ("FD-P-ELMS", "Elmstead Utilities plc", C), ("FD-P-GRAU", "Grauberg Chemie GmbH", C),
    ("FD-P-KORA", "Kora Industrier ASA", C), ("FD-P-KPRV", "Kora Private Credit SPV DAC", C),
    # S25 distribution
    ("FD-P-ADV1", "Imogen Pryce", Pn), ("FD-P-ADV2", "Callum Reyes", Pn), ("FD-P-ADV3", "Sana Okafor", Pn),
    ("FD-P-ADV4", "Theo Lindqvist", Pn), ("FD-P-ADV5", "Mira Castell", Pn),
    ("FD-P-FRM1", "Larchmont Wealth LLP", C), ("FD-P-FRM2", "Osprey Advisers Ltd", C),
    ("FD-P-FRM3", "Bastion Institutional Advisory Ltd", C),
    # S26 servicers
    ("FD-P-SVC1", "Carrow Loan Servicing Ltd", C), ("FD-P-SVC2", "Carrow Capital Partners LLP", C),
    ("FD-P-SVC3", "Penhallow Servicing Ltd", C), ("FD-P-SVC4", "Brightwell Servicing plc", C),
    # S34 brokers and clearing
    ("FD-P-ALD", "Aldane Group plc", C), ("FD-P-ALDP", "Aldane Prime Services Ltd", C),
    ("FD-P-ALDC", "Aldane Clearing LLP", C), ("FD-P-PELL", "Pellow Securities Ltd", C),
    ("FD-P-ROOK", "Rookwood Markets Ltd", C), ("FD-P-TESS", "Tessan Clearing AG", C),
    ("FD-P-KESS", "Kessel Bank AG", C),
    # S38 issuers
    ("FD-P-BREN", "Brenmoor Power plc", C), ("FD-P-KEST", "Kestrel Mining Ltd", C),
    ("FD-P-OSTV", "Ostvik Utilities ASA", C), ("FD-P-LUMN", "Lumen Solar SA", C), ("FD-P-TAMS", "Tamsin Rail plc", C),
]
write("parties.parquet", [{"id": i, "name": n, "partyType": t, "source": "lei-registry"} for i, n, t in parties],
      {"id": S, "name": S, "partyType": S})

# ---------------------------------------------------------------- instruments
# kind: bond | tranche | fund-share | product | equity
secs = [
    ("FD-S-B1", "bond", "FD-P-HFIN", None, None, None), ("FD-S-B2", "bond", "FD-P-NORD", None, None, None),
    ("FD-S-B3", "bond", "FD-P-HRE", None, None, None), ("FD-S-B4", "bond", "FD-P-HSHIP", None, None, None),
    ("FD-S-B5", "bond", "FD-P-ELMS", None, None, None), ("FD-S-B6", "bond", "FD-P-GRAU", None, None, None),
    ("FD-S-B7", "bond", "FD-P-KPRV", None, None, None), ("FD-S-B8", "bond", "FD-P-KORA", None, None, None),
    ("FD-S-GEMF", "product", None, None, None, "FD-ST-EMEQ"), ("FD-S-USVF", "product", None, None, None, "FD-ST-USVAL"),
    ("FD-S-INSTC", "product", None, None, None, "FD-ST-CRED"), ("FD-S-Q1", "product", None, None, None, "FD-ST-EMEQ"),
    ("FD-S-Q2", "product", None, None, None, "FD-ST-USVAL"), ("FD-S-Q3", "product", None, None, None, "FD-ST-CRED"),
    ("FD-S-D1A", "tranche", None, "FD-D1", None, None), ("FD-S-D1B", "tranche", None, "FD-D1", None, None),
    ("FD-S-D2A", "tranche", None, "FD-D2", None, None), ("FD-S-D3A", "tranche", None, "FD-D3", None, None),
    ("FD-S-D4A", "tranche", None, "FD-D4", None, None), ("FD-S-D5A", "tranche", None, "FD-D5", None, None),
    ("FD-S-X1", "bond", "FD-P-LUMN", None, None, None), ("FD-S-X2", "bond", "FD-P-LUMN", None, None, None),
    ("FD-S-X3", "equity", "FD-P-LUMN", None, None, None), ("FD-S-X4", "bond", "FD-P-LUMN", None, None, None),
    ("FD-S-X5", "bond", "FD-P-LUMN", None, None, None),
    ("FD-S-BREN1", "bond", "FD-P-BREN", None, None, None), ("FD-S-KEST1", "bond", "FD-P-KEST", None, None, None),
    ("FD-S-OSTV1", "bond", "FD-P-OSTV", None, None, None), ("FD-S-LUMN1", "equity", "FD-P-LUMN", None, None, None),
    ("FD-S-TAMS1", "bond", "FD-P-TAMS", None, None, None),
    ("FD-S-VEH1", "fund-share", None, None, "FD-PF-VEH1", None), ("FD-S-VEH2", "fund-share", None, None, "FD-PF-VEH2", None),
]
write("securities.parquet", [{"id": i, "kind": k, "issuerId": iss, "dealId": dl, "vehiclePortfolioId": vp,
                              "strategyId": st, "source": "security-master"} for i, k, iss, dl, vp, st in secs],
      {"id": S, "kind": S, "issuerId": S, "dealId": S, "vehiclePortfolioId": S, "strategyId": S})

# ---------------------------------------------------------------- group structure (S07, S34)
write("corporate_parents.parquet", [
    {"childId": "FD-P-HFIN", "parentId": "FD-P-HALV", "stakeBps": 10000, "controlVerified": True, "basis": "registry",
     "effectiveFrom": "2020-01-01"},
    {"childId": "FD-P-HRE", "parentId": "FD-P-HALV", "stakeBps": 6000, "controlVerified": True, "basis": "filing",
     "effectiveFrom": "2026-04-01"},
    {"childId": "FD-P-GRAU", "parentId": "FD-P-VEST", "stakeBps": 1500, "controlVerified": False, "basis": "inferred",
     "effectiveFrom": "2024-06-01"},
    {"childId": "FD-P-ALDP", "parentId": "FD-P-ALD", "stakeBps": 10000, "controlVerified": True, "basis": "registry"},
    {"childId": "FD-P-ALDC", "parentId": "FD-P-ALD", "stakeBps": 10000, "controlVerified": True, "basis": "registry"},
], {"childId": S, "parentId": S, "stakeBps": I, "controlVerified": B, "basis": S})

# ---------------------------------------------------------------- S07 guarantees and the manual watchlist
write("guarantees.parquet", [
    {"id": "FD-G1", "issueId": "FD-S-B1", "guarantorId": "FD-P-HALV", "guaranteeType": "full", "coverageBps": 10000,
     "termsRef": "Offering circular 2020, condition 7 (Guarantee)", "scope": None, "effectiveFrom": "2020-01-01"},
    {"id": "FD-G2", "issueId": "FD-S-B2", "guarantorId": "FD-P-HALV", "guaranteeType": "full", "coverageBps": 10000,
     "termsRef": "Supplemental trust deed 2026-03-15, clause 2", "scope": None, "effectiveFrom": "2026-03-15"},
    {"id": "FD-G3", "issueId": "FD-S-B5", "guarantorId": "FD-P-VEST", "guaranteeType": "keepwell", "coverageBps": 10000,
     "termsRef": "Keepwell deed 2023, clause 3", "scope": None, "effectiveFrom": "2023-05-01"},
    {"id": "FD-G4", "issueId": "FD-S-B7", "guarantorId": "FD-P-KORA", "guaranteeType": "full", "coverageBps": 10000,
     "termsRef": "Private placement note agreement, schedule 4", "scope": "private-side", "effectiveFrom": "2025-09-01"},
], {"id": S, "issueId": S, "guarantorId": S, "guaranteeType": S, "coverageBps": I, "termsRef": S, "scope": S})
write("watchlist.parquet", [
    {"guarantorId": "FD-P-HALV", "issueId": "FD-S-B1", "addedOn": "2020-02-01", "analyst": "credit-research-1"},
    {"guarantorId": "FD-P-HALV", "issueId": "FD-S-B3", "addedOn": "2026-04-10", "analyst": "credit-research-1"},
    {"guarantorId": "FD-P-HALV", "issueId": "FD-S-B4", "addedOn": "2025-06-01", "analyst": "credit-research-2"},
    {"guarantorId": "FD-P-VEST", "issueId": "FD-S-B5", "addedOn": "2023-05-15", "analyst": "credit-research-2"},
    {"guarantorId": "FD-P-VEST", "issueId": "FD-S-B6", "addedOn": "2024-06-15", "analyst": "credit-research-2"},
    {"guarantorId": "FD-P-KORA", "issueId": "FD-S-B7", "addedOn": "2025-09-10", "analyst": "private-side-1",
     "scope": "private-side"},
    {"guarantorId": "FD-P-KORA", "issueId": "FD-S-B8", "addedOn": "2024-01-10", "analyst": "credit-research-1"},
], {"guarantorId": S, "issueId": S, "addedOn": pa.date32(), "analyst": S, "scope": S})

# ---------------------------------------------------------------- S25 distribution
write("platforms.parquet", [
    {"id": "FD-PL-1", "name": "Meridian Wrap", "scope": None},
    {"id": "FD-PL-2", "name": "Cobalt Fund Supermarket", "scope": None},
    {"id": "FD-PL-3", "name": "Keystone Institutional Portal", "scope": "institutional"},
], {"id": S, "name": S, "scope": S})
write("strategies.parquet", [
    {"id": "FD-ST-EMEQ", "name": "Emerging markets equity"}, {"id": "FD-ST-USVAL", "name": "US value equity"},
    {"id": "FD-ST-CRED", "name": "Investment-grade credit"},
], {"id": S, "name": S})
write("advisers.parquet", [
    {"adviserId": "FD-P-ADV1", "firmId": "FD-P-FRM1", "segment": "professional"},
    {"adviserId": "FD-P-ADV2", "firmId": "FD-P-FRM1", "segment": "retail"},
    {"adviserId": "FD-P-ADV3", "firmId": "FD-P-FRM2", "segment": "professional"},
    {"adviserId": "FD-P-ADV4", "firmId": "FD-P-FRM1", "segment": "professional"},
    {"adviserId": "FD-P-ADV5", "firmId": "FD-P-FRM3", "segment": "professional"},
], {"adviserId": S, "firmId": S, "segment": S})
write("firm_platforms.parquet", [
    {"firmId": "FD-P-FRM1", "platformId": "FD-PL-1"}, {"firmId": "FD-P-FRM2", "platformId": "FD-PL-2"},
    {"firmId": "FD-P-FRM3", "platformId": "FD-PL-3"},
], {"firmId": S, "platformId": S})
write("permits.parquet", [
    {"productId": "FD-S-GEMF", "platformId": "FD-PL-1", "segment": "professional", "effectiveFrom": "2026-04-01"},
    {"productId": "FD-S-USVF", "platformId": "FD-PL-1", "segment": "retail"},
    {"productId": "FD-S-INSTC", "platformId": "FD-PL-3", "segment": "professional"},
], {"productId": S, "platformId": S, "segment": S})
write("listings.parquet", [
    {"productId": "FD-S-Q1", "platformId": "FD-PL-1"}, {"productId": "FD-S-Q1", "platformId": "FD-PL-2"},
    {"productId": "FD-S-Q2", "platformId": "FD-PL-1"}, {"productId": "FD-S-Q3", "platformId": "FD-PL-3"},
], {"productId": S, "platformId": S})
write("adviser_usage.parquet", [
    {"adviserId": "FD-P-ADV1", "productId": "FD-S-Q1", "source": "crm"},
    {"adviserId": "FD-P-ADV2", "productId": "FD-S-Q1", "source": "crm"},
    {"adviserId": "FD-P-ADV3", "productId": "FD-S-Q1", "source": "crm"},
    {"adviserId": "FD-P-ADV4", "productId": "FD-S-Q2", "source": "crm"},
    {"adviserId": "FD-P-ADV5", "productId": "FD-S-Q3", "source": "platform-feed"},
], {"adviserId": S, "productId": S})

# ---------------------------------------------------------------- S26 structured finance
write("deals.parquet", [
    {"id": "FD-D1", "name": "Albion CMBS 2025-1", "primaryServicerName": "Carrow Loan Servicing Ltd",
     "poolId": "FD-POOL-D1", "scope": None, "effectiveFrom": "2025-10-01", "source": "trustee"},
    {"id": "FD-D2", "name": "Thamesbridge Auto 2025-2", "primaryServicerName": "Brightwell Servicing plc",
     "poolId": "FD-POOL-D2", "scope": None, "effectiveFrom": "2025-11-01", "source": "trustee"},
    {"id": "FD-D3", "name": "Kestrel CMBS 2026-1", "primaryServicerName": "Brightwell Servicing plc",
     "poolId": "FD-POOL-D3", "scope": None, "effectiveFrom": "2026-02-15", "source": "trustee"},
    {"id": "FD-D4", "name": "Harrier SME 2025-1", "primaryServicerName": "Carrow Capital Partners LLP",
     "poolId": "FD-POOL-D4", "scope": None, "effectiveFrom": "2025-12-01", "source": "trustee"},
    {"id": "FD-D5", "name": "Lowther Private ABS 2025", "primaryServicerName": "Penhallow Servicing Ltd",
     "poolId": "FD-POOL-D5", "scope": "private-abs", "effectiveFrom": "2025-12-01", "source": "trustee"},
], {"id": S, "name": S, "primaryServicerName": S, "poolId": S, "scope": S})
M = 100  # minor units per currency unit


def rep(pool, day, asset, kind, bal, svc):
    return {"poolId": pool, "reportDate": day, "assetId": asset, "assetType": kind, "balanceMinor": bal * M,
            "servicerName": svc, "source": "trustee-report", "effectiveFrom": day}


CLS, CLSA, CLSU = "Carrow Loan Servicing Ltd", "Carrow LS", "CARROW LOAN SERVICING LIMITED"
write("trustee_reports.parquet", [
    rep("FD-POOL-D1", "2025-12-31", "FD-A-77", "commercial-mortgage", 40_000_000, CLS),
    rep("FD-POOL-D1", "2025-12-31", "FD-A-78", "commercial-mortgage", 25_000_000, CLS),
    rep("FD-POOL-D1", "2026-03-31", "FD-A-77", "commercial-mortgage", 39_500_000, CLS),
    rep("FD-POOL-D1", "2026-03-31", "FD-A-78", "commercial-mortgage", 24_800_000, CLS),
    rep("FD-POOL-D2", "2025-12-31", "FD-A-201", "auto-loan", 1_200_000, "Brightwell Servicing plc"),
    rep("FD-POOL-D2", "2025-12-31", "FD-A-202", "auto-loan", 1_100_000, "Brightwell Servicing plc"),
    rep("FD-POOL-D2", "2026-03-31", "FD-A-201", "auto-loan", 1_150_000, "Brightwell Servicing plc"),
    rep("FD-POOL-D2", "2026-03-31", "FD-A-202", "auto-loan", 1_040_000, "Brightwell Servicing plc"),
    rep("FD-POOL-D2", "2026-03-31", "FD-A-203", "auto-loan", 900_000, CLSA),
    rep("FD-POOL-D2", "2026-03-31", "FD-A-204", "auto-loan", 750_000, CLSU),
    rep("FD-POOL-D3", "2026-02-28", "FD-A-77", "commercial-mortgage", 15_000_000, CLS),
    rep("FD-POOL-D3", "2026-02-28", "FD-A-301", "commercial-mortgage", 30_000_000, "Brightwell Servicing plc"),
    rep("FD-POOL-D4", "2026-03-31", "FD-A-401", "sme-loan", 2_000_000, "Carrow Capital Partners LLP"),
    rep("FD-POOL-D4", "2026-03-31", "FD-A-402", "sme-loan", 1_500_000, "Carrow Capital Partners LLP"),
    rep("FD-POOL-D5", "2026-03-31", "FD-A-501", "lease-receivable", 5_000_000, "Penhallow Servicing Ltd"),
], {"poolId": S, "reportDate": pa.date32(), "assetId": S, "assetType": S, "balanceMinor": I, "servicerName": S})
write("servicer_aliases.parquet", [
    {"name": CLS, "servicerId": "FD-P-SVC1"}, {"name": CLSA, "servicerId": "FD-P-SVC1"},
    {"name": CLSU, "servicerId": "FD-P-SVC1"}, {"name": "Carrow Capital Partners LLP", "servicerId": "FD-P-SVC2"},
    {"name": "Penhallow Servicing Ltd", "servicerId": "FD-P-SVC3"},
    {"name": "Brightwell Servicing plc", "servicerId": "FD-P-SVC4"},
], {"name": S, "servicerId": S})

# ---------------------------------------------------------------- holdings (S34, S38): fund, underlying, weight
EUR = "EUR"


def hold(pf, pos, sec, mv, weight, snap=None, frm=D0):
    return {"portfolioId": pf, "positionId": pos, "securityId": sec, "marketValueMinor": mv * M, "currency": EUR,
            "weightBps": weight, "snapshotId": snap, "effectiveFrom": frm, "source": "fund-accounting"}


write("holdings.parquet", [
    # S34 hedge funds (weights within each fund)
    hold("FD-PF-ALPHA", "FD-POS-A1", "FD-S-X1", 5_000_000, 8333), hold("FD-PF-ALPHA", "FD-POS-A2", "FD-S-X4", 1_000_000, 1667),
    hold("FD-PF-BETA", "FD-POS-B1", "FD-S-X2", 2_000_000, 3077), hold("FD-PF-BETA", "FD-POS-B2", "FD-S-X3", 3_000_000, 4615),
    hold("FD-PF-BETA", "FD-POS-B3", "FD-S-X5", 1_500_000, 2308),
    # S38 mandate portfolios
    hold("FD-PF-CLIM", "FD-POS-C1", "FD-S-BREN1", 3_000_000, 3000), hold("FD-PF-CLIM", "FD-POS-C2", "FD-S-OSTV1", 2_000_000, 2000),
    hold("FD-PF-CLIM", "FD-POS-C3", "FD-S-VEH1", 4_000_000, 4000), hold("FD-PF-CLIM", "FD-POS-C4", "FD-S-LUMN1", 1_000_000, 1000),
    hold("FD-PF-CORE", "FD-POS-K1", "FD-S-TAMS1", 5_000_000, 7143), hold("FD-PF-CORE", "FD-POS-K2", "FD-S-VEH2", 2_000_000, 2857),
    hold("FD-PF-SOVR", "FD-POS-S1", "FD-S-KEST1", 1_000_000, 10000),
    # pooled vehicles' disclosed holdings (look-through)
    hold("FD-PF-VEH1", "FD-POS-V1", "FD-S-KEST1", 2_500_000, 2500, "FD-SNAP-VEH1-20260131", "2026-01-31"),
    hold("FD-PF-VEH1", "FD-POS-V2", "FD-S-LUMN1", 7_500_000, 7500, "FD-SNAP-VEH1-20260131", "2026-01-31"),
    hold("FD-PF-VEH2", "FD-POS-W1", "FD-S-LUMN1", 6_000_000, 6000, "FD-SNAP-VEH2-20260430", "2026-04-30"),
    hold("FD-PF-VEH2", "FD-POS-W2", "FD-S-TAMS1", 4_000_000, 4000, "FD-SNAP-VEH2-20260430", "2026-04-30"),
], {"portfolioId": S, "positionId": S, "securityId": S, "marketValueMinor": I, "currency": S, "weightBps": I,
    "snapshotId": S})
write("disclosures.parquet", [
    {"id": "FD-SNAP-VEH1-20260131", "portfolioId": "FD-PF-VEH1", "publishedAt": "2026-01-31",
     "effectiveFrom": "2026-01-31", "source": "fund-disclosure"},
    {"id": "FD-SNAP-VEH2-20260430", "portfolioId": "FD-PF-VEH2", "publishedAt": "2026-04-30",
     "effectiveFrom": "2026-04-30", "source": "fund-disclosure"},
], {"id": S, "portfolioId": S, "publishedAt": TS})

# ---------------------------------------------------------------- S34 daily financing file and clearing
def fin(ag, typ, fund, pos, broker, bname, group, mv, frm="2026-01-01", scope=None):
    return {"agreementId": ag, "agreementType": typ, "fundId": fund, "positionId": pos, "brokerId": broker,
            "brokerName": bname, "brokerGroup": group, "marketValueMinor": mv * M, "scope": scope,
            "effectiveFrom": frm, "source": "treasury-financing"}


write("financing.parquet", [
    fin("FD-AGR1", "prime-brokerage", "FD-PF-ALPHA", "FD-POS-A1", "FD-P-ALDP", "Aldane Prime Services Ltd",
        "Aldane Group plc", 5_000_000),
    fin("FD-AGR2", "repo", "FD-PF-ALPHA", "FD-POS-A1", "FD-P-PELL", "Pellow Securities Ltd", "Pellow Securities Ltd",
        5_000_000),
    fin("FD-AGR3", "repo", "FD-PF-BETA", "FD-POS-B1", "FD-P-PELL", "Pellow Securities Ltd", "Pellow Securities Ltd",
        2_000_000),
    fin("FD-AGR4", "prime-brokerage", "FD-PF-BETA", "FD-POS-B2", "FD-P-ROOK", "Rookwood Markets Ltd",
        "Rookwood Markets Ltd", 3_000_000),
    fin("FD-AGR5", "prime-brokerage", "FD-PF-ALPHA", "FD-POS-A2", "FD-P-ALDP", "Aldane Prime Services Ltd",
        "Aldane Group plc", 1_000_000, frm="2026-07-01"),
    fin("FD-AGR6", "securities-lending", "FD-PF-BETA", "FD-POS-B3", "FD-P-KESS", "Kessel Bank AG", "Kessel Bank AG",
        1_500_000, scope="treasury-restricted"),
], {"agreementId": S, "agreementType": S, "fundId": S, "positionId": S, "brokerId": S, "brokerName": S,
    "brokerGroup": S, "marketValueMinor": I, "scope": S})
write("clearing.parquet", [
    {"brokerId": "FD-P-ALDP", "clearingMemberId": "FD-P-ALDC"},
    {"brokerId": "FD-P-PELL", "clearingMemberId": "FD-P-TESS", "effectiveTo": "2026-04-01"},
    {"brokerId": "FD-P-PELL", "clearingMemberId": "FD-P-ALDC", "effectiveFrom": "2026-04-01"},
    {"brokerId": "FD-P-ROOK", "clearingMemberId": "FD-P-TESS"},
], {"brokerId": S, "clearingMemberId": S})

# ---------------------------------------------------------------- S38 mandates, rules, exceptions
write("mandates.parquet", [
    {"id": "FD-M-CLIM", "name": "Climate Transition Equity", "portfolioId": "FD-PF-CLIM", "scope": None},
    {"id": "FD-M-CORE", "name": "Core Multi-Asset", "portfolioId": "FD-PF-CORE", "scope": None},
    {"id": "FD-M-SOVR", "name": "Segregated Sovereign Client", "portfolioId": "FD-PF-SOVR",
     "scope": "segregated-client"},
], {"id": S, "name": S, "portfolioId": S, "scope": S})
write("mandate_rules.parquet", [
    {"mandateId": m, "ruleId": "FD-R-COAL"} for m in ("FD-M-CLIM", "FD-M-CORE", "FD-M-SOVR")
], {"mandateId": S, "ruleId": S})
write("exclusion_rules.parquet", [
    {"id": "FD-R-COAL-1", "ruleId": "FD-R-COAL", "ruleVersion": 1, "activityId": "FD-ACT-COAL",
     "activityName": "Thermal coal", "thresholdBps": 3000, "effectiveTo": "2026-05-01", "source": "exclusion-list"},
    {"id": "FD-R-COAL-2", "ruleId": "FD-R-COAL", "ruleVersion": 2, "activityId": "FD-ACT-COAL",
     "activityName": "Thermal coal", "thresholdBps": 1000, "effectiveFrom": "2026-05-01", "source": "exclusion-list"},
], {"id": S, "ruleId": S, "ruleVersion": I, "activityId": S, "activityName": S, "thresholdBps": I})
write("activity_exposure.parquet", [
    {"issuerId": "FD-P-BREN", "activityId": "FD-ACT-COAL", "revenueBps": 2500},
    {"issuerId": "FD-P-KEST", "activityId": "FD-ACT-COAL", "revenueBps": 4000},
    {"issuerId": "FD-P-OSTV", "activityId": "FD-ACT-COAL", "revenueBps": 1500},
    {"issuerId": "FD-P-TAMS", "activityId": "FD-ACT-COAL", "revenueBps": 800},
], {"issuerId": S, "activityId": S, "revenueBps": I})
write("exceptions.parquet", [
    {"id": "FD-X-1", "mandateId": "FD-M-CLIM", "issuerId": "FD-P-OSTV", "ruleVersionId": "FD-R-COAL-2",
     "reason": "Approved transition plan; review 2026-12", "approvedBy": "Investment Risk Committee",
     "effectiveFrom": "2026-05-10", "scope": None},
], {"id": S, "mandateId": S, "issuerId": S, "ruleVersionId": S, "reason": S, "approvedBy": S, "scope": S})
print("written", sorted(p.name for p in OUT.glob("*.parquet")))
