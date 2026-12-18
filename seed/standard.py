"""Standard-scale generator for architecture D (README "Scale fixtures"): 180 days of payment history in tenant N.

Standard targets 10,000 accounts and 100,000 transfers; `multiplier` scales both (large = 10, tests use 0.1). The
history runs from 2025-12-01 for 180 days, ending before the tiny fixture's day (2026-06-01), so models trained on it can
score P7. IDs carry the run (STD42-A00001, -D, -P, -K), so several histories and demo42 share tenant N without
colliding.

Populations
- ordinary households of 1-4 accounts sharing a home device, each with a personal phone (some with a second device);
  sparse accounts that rarely pay; merchant accounts that receive.
- hub devices: half flagged shared, half unflagged but used by far more than 25 accounts (filtered by degree).
- known rings: young accounts (plus a few recruited older ones) sharing 1-3 ring devices, active for a few weeks in
  bursts of larger payments; some ring members also live in an ordinary household (a near miss for that household).
- lone fraudsters with no device ties to anyone (no graph signal), so a graph feature cannot be the whole answer.
- delayed outcomes: 75% of fraud accounts get a confirmed case, known 2-34 days after their first fraud payment
  (some beyond the 20-day label horizon); a confirmed account stops paying. Corrections: a few payments get a
  reversal version later.

Truth (who is in which ring, which payments were fraudulent, the generator's parameters) is written to
seed/out/<run>/truth/, a separate evaluation store: the loader never reads it and no feature may use it. Labels come
only from confirmed cases in the graph, as a bank would see them.
"""

from __future__ import annotations

import csv
import io
import json
import math
import random
import re
from datetime import UTC, datetime, timedelta

TENANT = "N"
START = datetime(2025, 12, 1, tzinfo=UTC)
DAYS = 180
GENERATOR = "standard-0.1.0"
LABEL_HORIZON_DAYS = 20


def ts(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def day_of(t: datetime) -> int:
    """1-based day of the history."""
    return (t - START).days + 1


class _Sim:
    def __init__(self, seed: int, multiplier: float):
        self.r = random.Random(seed)
        self.m = multiplier
        self.accounts: dict[str, dict] = {}  # id -> {openedAt, role, ringId, household}
        self.devices: dict[str, bool] = {}  # id -> shared flag
        self.payments: list[dict] = []
        self.uses: list[dict] = []
        self.cases: list[dict] = []
        self.truth_payments: dict[str, bool] = {}

    def n(self, base: float, floor: int = 1) -> int:
        return max(floor, round(base * self.m))

    def at(self, day: float) -> datetime:
        return START + timedelta(days=day)

    def run(self) -> None:
        r = self.r
        n_acc = self.n(10_000, 50)
        n_merchants = self.n(300, 5)
        n_hubs = self.n(24, 2)
        n_rings = self.n(30, 3)
        n_lone = self.n(60, 3)
        target_payments = self.n(100_000, 500)

        # merchants receive only
        merchants = [f"SM{i:05d}" for i in range(1, n_merchants + 1)]
        for m in merchants:
            self.accounts[m] = {"openedAt": START - timedelta(days=r.uniform(400, 3000)), "role": "merchant",
                                "ringId": None, "household": None}
        hubs = [f"SDX{i:04d}" for i in range(1, n_hubs + 1)]
        for i, h in enumerate(hubs):
            self.devices[h] = i % 2 == 0  # even hubs are flagged shared; odd ones are caught only by degree

        # ring sizes first, so ordinary accounts fill the rest of the target
        rings = []
        for k in range(1, n_rings + 1):
            size = r.randint(5, 12)
            start = r.uniform(4, DAYS - 12)
            rings.append({"ringId": f"R{k:03d}", "size": size, "start": start, "length": r.uniform(15, 40),
                          "devices": [f"SDR{k:03d}{j}" for j in range(r.randint(1, 3))]})
        n_ring_accounts = sum(x["size"] for x in rings)
        n_ordinary = n_acc - n_merchants - n_ring_accounts - n_lone

        seq = iter(range(1, 10**7))
        ordinary = []
        while len(ordinary) < n_ordinary:  # households of 1-4 sharing a home device
            hh = f"H{len(ordinary):05d}"
            size = min(r.choice([1, 1, 2, 2, 2, 3, 3, 4]), n_ordinary - len(ordinary))
            home = f"SDH{len(ordinary):05d}"
            self.devices[home] = False
            for _ in range(size):
                a = f"SA{next(seq):05d}"
                opened = (START - timedelta(days=r.uniform(30, 2500)) if r.random() < 0.75
                          else self.at(r.uniform(0, DAYS - 10)))
                self.accounts[a] = {"openedAt": opened, "role": "ordinary", "ringId": None, "household": hh,
                                    "home": home}
                ordinary.append(a)
        for a in ordinary:
            acc = self.accounts[a]
            acc["phones"] = [f"SDP{a[2:]}"] + ([f"SDQ{a[2:]}"] if r.random() < 0.2 else [])
            for d in acc["phones"]:
                self.devices[d] = False
            acc["hub"] = r.choice(hubs) if r.random() < 0.15 else None
            acc["rate"] = (r.lognormvariate(-3.2, 0.8) if r.random() < 0.3 else r.lognormvariate(-0.9, 0.6))

        # rings: young accounts plus some recruited ordinary-looking older ones; some members live in a household
        for ring in rings:
            for d in ring["devices"]:
                self.devices[d] = False
            ring["members"] = []
            for _ in range(ring["size"]):
                a = f"SA{next(seq):05d}"
                recruited = r.random() < 0.2
                opened = (START - timedelta(days=r.uniform(60, 1500)) if recruited
                          else self.at(max(-30.0, ring["start"] - r.uniform(0, 20))))
                home = None
                if r.random() < 0.25:  # near miss: a legitimate household shares this member's home device
                    host = self.accounts[r.choice(ordinary)]
                    home = host["home"]
                self.accounts[a] = {"openedAt": opened, "role": "ring", "ringId": ring["ringId"], "household": None,
                                    "home": home, "phones": [f"SDP{a[2:]}"], "hub": None,
                                    "rate": r.lognormvariate(-1.5, 0.5)}
                self.devices[f"SDP{a[2:]}"] = False
                ring["members"].append(a)
        lone = []
        for _ in range(n_lone):
            a = f"SA{next(seq):05d}"
            start = r.uniform(4, DAYS - 10)
            self.accounts[a] = {"openedAt": self.at(max(-60.0, start - r.uniform(0, 40))), "role": "lone",
                                "ringId": None, "household": None, "home": None, "phones": [f"SDP{a[2:]}"],
                                "hub": r.choice(hubs) if r.random() < 0.3 else None,
                                "rate": r.lognormvariate(-1.5, 0.5), "fraudStart": start,
                                "fraudLength": r.uniform(5, 25)}
            self.devices[f"SDP{a[2:]}"] = False
            lone.append(a)

        # outcomes: 75% of fraud accounts are confirmed 2-34 days after their first fraud payment
        fraud_windows: dict[str, tuple[float, float]] = {}
        for ring in rings:
            for a in ring["members"]:
                s = ring["start"] + r.uniform(0, 4)
                fraud_windows[a] = (s, min(DAYS, ring["start"] + ring["length"]))
        for a in lone:
            acc = self.accounts[a]
            fraud_windows[a] = (acc["fraudStart"], min(DAYS, acc["fraudStart"] + acc["fraudLength"]))
        known: dict[str, datetime] = {}
        for a, (s, _) in sorted(fraud_windows.items()):
            if r.random() < 0.75:
                known[a] = self.at(s) + timedelta(days=r.uniform(2, 34))

        # legitimate volume: scale ordinary rates so the total lands near the target
        fraud_estimate = sum((e - s) * 1.6 for s, e in fraud_windows.values())
        legit_days = {a: DAYS - max(0.0, (self.accounts[a]["openedAt"] - START).total_seconds() / 86400)
                      for a in ordinary}
        raw = sum(self.accounts[a]["rate"] * legit_days[a] for a in ordinary)
        scale = max(0.1, (target_payments - fraud_estimate) / raw)

        pay_seq = iter(range(1, 10**8))

        def pay(a: str, t: datetime, amount: int, payee: str, fraud: bool, device: str) -> None:
            stop = known.get(a)
            if stop is not None and t >= stop:  # a confirmed account is closed
                return
            if t >= self.at(DAYS):
                return
            pid = f"SP{next(pay_seq):07d}"
            self.payments.append({"id": pid, "t": t, "payer": a, "payee": payee, "amount": amount, "version": 1,
                                  "type": "payment.posted"})
            self.truth_payments[pid] = fraud
            seen = t - timedelta(seconds=r.randint(30, 600))
            self.uses.append({"account": a, "device": device, "t": seen})
            if r.random() < 0.005:  # a correction arrives later as a new version
                self.payments.append({"id": pid, "t": t + timedelta(hours=r.uniform(2, 72)), "payer": a,
                                      "payee": payee, "amount": amount, "version": 2, "type": "payment.reversed"})

        def legit_amount() -> int:
            return max(100, int(r.lognormvariate(math.log(6000), 1.0)))

        def fraud_amount() -> int:
            return max(100, int(r.lognormvariate(math.log(45000), 0.9)))

        def device_for(acc: dict) -> str:
            x = r.random()
            if acc.get("hub") and x < 0.1:
                return acc["hub"]
            if acc.get("home") and x < 0.3:
                return acc["home"]
            return r.choice(acc["phones"])

        for a in ordinary:
            acc = self.accounts[a]
            open_day = max(0.0, (acc["openedAt"] - START).total_seconds() / 86400)
            lam = acc["rate"] * scale * (DAYS - open_day)
            count = _poisson(r, lam)
            for _ in range(count):
                t = self.at(r.uniform(open_day, DAYS))
                payee = r.choice(merchants) if r.random() < 0.7 else r.choice(ordinary)
                pay(a, t, legit_amount(), payee, False, device_for(acc))
                if r.random() < 0.08:  # an ordinary quick follow-up payment
                    pay(a, t + timedelta(minutes=r.uniform(1, 50)), legit_amount(), r.choice(merchants), False,
                        device_for(acc))

        for ring in rings:
            for a in ring["members"]:
                acc = self.accounts[a]
                s, e = fraud_windows[a]
                # a little normal-looking activity before the fraud starts
                open_day = max(0.0, (acc["openedAt"] - START).total_seconds() / 86400)
                for _ in range(_poisson(r, max(0.0, s - open_day) * 0.2)):
                    t = self.at(r.uniform(open_day, s))
                    pay(a, t, legit_amount(), r.choice(merchants), False, r.choice(acc["phones"]))
                day = s
                while day < e:  # bursts of 1-4 quick payments every 1-3 days
                    t = self.at(day)
                    for _ in range(r.randint(1, 4)):
                        mates = [m for m in ring["members"] if m != a]
                        payee = r.choice(mates) if r.random() < 0.4 else r.choice(merchants)
                        dev = r.choice(ring["devices"]) if r.random() < 0.6 else (
                            acc["home"] if acc["home"] and r.random() < 0.3 else acc["phones"][0])
                        pay(a, t, fraud_amount(), payee, True, dev)
                        t += timedelta(minutes=r.uniform(2, 25))
                    day += r.uniform(1, 3)

        for a in lone:
            acc = self.accounts[a]
            s, e = fraud_windows[a]
            open_day = max(0.0, (acc["openedAt"] - START).total_seconds() / 86400)
            for _ in range(_poisson(r, max(0.0, s - open_day) * 0.3)):
                pay(a, self.at(r.uniform(open_day, s)), legit_amount(), r.choice(merchants), False, device_for(acc))
            day = s
            while day < e:
                t = self.at(day)
                for _ in range(r.randint(1, 3)):
                    pay(a, t, fraud_amount(), r.choice(merchants), True, device_for(acc))
                    t += timedelta(minutes=r.uniform(2, 40))
                day += r.uniform(1, 4)

        first_fraud: dict[str, datetime] = {}
        for p in self.payments:
            if p["version"] == 1 and self.truth_payments[p["id"]]:
                first_fraud[p["payer"]] = min(first_fraud.get(p["payer"], p["t"]), p["t"])
        for i, (a, k) in enumerate(sorted(known.items())):
            # only outcomes of fraud that happened, and only those known by the end of the history
            if a in first_fraud and k < self.at(DAYS):
                self.cases.append({"id": f"SK{i + 1:05d}", "account": a, "knownAt": k})
        self.fraud_windows = fraud_windows


def _neutral_ids(sim: _Sim, run: str) -> None:
    """Generator metadata must not hide in identifiers: accounts were created population by population and devices
    are named by kind, so both are renumbered in a seeded shuffle; payments and cases are numbered in time order
    (payment IDs also break ranking ties, so they must say nothing about fraud)."""
    r = random.Random(f"ids:{sim.r.random()}")
    pre = re.sub(r"[^A-Z0-9]", "", run.upper())  # run-scoped, so several histories can share tenant N
    acc_old = sorted(sim.accounts)
    acc_new = [f"{pre}-A{i:05d}" for i in range(1, len(acc_old) + 1)]
    r.shuffle(acc_new)
    amap = dict(zip(acc_old, acc_new))
    dev_old = sorted(sim.devices)
    dev_new = [f"{pre}-D{i:05d}" for i in range(1, len(dev_old) + 1)]
    r.shuffle(dev_new)
    dmap = dict(zip(dev_old, dev_new))
    first = {}
    for p in sim.payments:
        if p["version"] == 1:
            first[p["id"]] = (p["t"], p["id"])
    pmap = {old: f"{pre}-P{i:07d}" for i, old in enumerate(sorted(first, key=first.get), start=1)}
    sim.accounts = {amap[a]: v for a, v in sim.accounts.items()}
    sim.devices = {dmap[d]: v for d, v in sim.devices.items()}
    for p in sim.payments:
        p.update(id=pmap[p["id"]], payer=amap[p["payer"]], payee=amap[p["payee"]])
    for u in sim.uses:
        u.update(account=amap[u["account"]], device=dmap[u["device"]])
    sim.truth_payments = {pmap[k]: v for k, v in sim.truth_payments.items()}
    sim.fraud_windows = {amap[k]: v for k, v in sim.fraud_windows.items()}
    cases = sorted(sim.cases, key=lambda c: (c["knownAt"], amap[c["account"]]))
    sim.cases = [{"id": f"{pre}-K{i:05d}", "account": amap[c["account"]], "knownAt": c["knownAt"]}
                 for i, c in enumerate(cases, start=1)]


def _poisson(r: random.Random, lam: float) -> int:
    if lam <= 0:
        return 0
    if lam > 50:  # normal approximation keeps big rates fast
        return max(0, round(r.gauss(lam, math.sqrt(lam))))
    k, p, limit = 0, 1.0, math.exp(-lam)
    while True:
        p *= r.random()
        if p <= limit:
            return k
        k += 1


def build_standard(t, seed: int, multiplier: float) -> dict:
    """Fill a seed.generate.Tables with the standard history; returns the truth tables (never loaded)."""
    sim = _Sim(seed, multiplier)
    sim.run()
    _neutral_ids(sim, t.run)
    acc_ids = sorted(sim.accounts)
    for a in acc_ids:
        at = ts(sim.accounts[a]["openedAt"])
        t.add("accounts", tenant=TENANT, source="ledger", sourceId=a, observedAt=at, effectiveFrom=at, id=a)
    for d, shared in sorted(sim.devices.items()):
        t.add("devices", tenant=TENANT, source="device-intel", sourceId=d, observedAt=ts(START - timedelta(days=400)),
              effectiveFrom=ts(START - timedelta(days=400)), id=d, shared=shared)
    seen_ids = set()
    for u in sorted(sim.uses, key=lambda u: (u["t"], u["account"], u["device"])):
        sid = f"{u['account']}:{u['device']}:{ts(u['t'])}"
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        t.add("device_use", tenant=TENANT, source="device-intel", sourceId=sid, observedAt=ts(u["t"]),
              effectiveFrom=ts(u["t"]), accountId=u["account"], deviceId=u["device"], seenAt=ts(u["t"]))
    for p in sorted(sim.payments, key=lambda p: (p["t"], p["id"], p["version"])):
        at = ts(p["t"])
        t.add("payments", tenant=TENANT, source="ledger", sourceId=p["id"], version=p["version"], observedAt=at,
              effectiveFrom=at, id=p["id"], eventId=f"{p['id']}-v{p['version']}", type=p["type"],
              amountMinor=p["amount"], currency="USD", payerId=p["payer"], payeeId=p["payee"],
              prevVersion=p["version"] - 1 if p["version"] > 1 else None)
    for c in sim.cases:
        at = ts(c["knownAt"])
        t.add("cases", tenant=TENANT, source="case-mgmt", sourceId=c["id"], observedAt=at, effectiveFrom=at,
              id=c["id"], confirmedAt=at)
        t.add("confirmations", tenant=TENANT, source="case-mgmt", sourceId=c["id"], observedAt=at, effectiveFrom=at,
              accountId=c["account"], caseId=c["id"], knownAt=at)
    truth_accounts = [{"accountId": a, "role": sim.accounts[a]["role"], "ringId": sim.accounts[a]["ringId"] or "",
                       "household": sim.accounts[a].get("household") or "",
                       "fraudFrom": ts(sim.at(sim.fraud_windows[a][0])) if a in sim.fraud_windows else "",
                       "fraudTo": ts(sim.at(sim.fraud_windows[a][1])) if a in sim.fraud_windows else ""}
                      for a in acc_ids]
    truth_payments = [{"paymentId": pid, "fraud": "true" if f else "false"}
                      for pid, f in sorted(sim.truth_payments.items())]
    params = {"generator": GENERATOR, "seed": seed, "multiplier": multiplier, "tenant": TENANT, "start": ts(START),
              "days": DAYS, "labelHorizonDays": LABEL_HORIZON_DAYS,
              "counts": {"accounts": len(acc_ids), "devices": len(sim.devices),
                         "payments": sum(1 for p in sim.payments if p["version"] == 1),
                         "corrections": sum(1 for p in sim.payments if p["version"] > 1),
                         "deviceObservations": len(seen_ids), "cases": len(sim.cases),
                         "fraudPayments": sum(sim.truth_payments.values()),
                         "rings": len({a["ringId"] for a in sim.accounts.values() if a["ringId"]}),
                         "loneFraudAccounts": sum(1 for a in sim.accounts.values() if a["role"] == "lone")}}
    return {"accounts.csv": _csv(truth_accounts), "payments.csv": _csv(truth_payments),
            "generator.json": (json.dumps(params, indent=2) + "\n").encode()}


def _csv(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode()
