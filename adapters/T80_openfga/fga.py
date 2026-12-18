"""Architecture F entitlements through OpenFGA (T80), over its HTTP API.

OpenFGA owns effective permissions. This adapter:
1. writes the authorization model (contracts/authz/openfga-model.json) to a store per run and tenant, only when it
   differs from the latest model there;
2. publishes the run's grants (the f-pricing fixture, standing in for the customer's existing entitlements) as tuples
   with an in_window condition: the time the grant took effect and the time it was revoked;
3. reads every tuple back through the API and copies it into Neo4j (feed `openfga`, the shared sink statements) with
   the store and model ID, so the graph can propose candidate paths;
4. closes copies whose tuple OpenFGA no longer holds, at the deletion time its change log reports.

The graph never decides access. The gateway confirms each candidate with a Check against the recorded model ID; check()
here is the same call for jobs and tests.

Usage: python -m adapters.T80_openfga.fga sync --run demo42
       python -m adapters.T80_openfga.fga check --run demo42 --user U1 --object portfolio:FUND2 --at 2026-06-02T12:00:00Z
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse

from graph.connection import _env_file, assert_run_id, driver
from graph.load import LoadError, read_run
from graph.ontology import Ontology
from graph.sink import apply_events, event_from_row
from graph.tools import run_tool

ROOT = Path(__file__).resolve().parents[2]
MODEL_FILE = ROOT / "contracts/authz/openfga-model.json"
FEED = "openfga"
TABLES = ("fga_tuples_principal", "fga_tuples_portfolio")
OPEN = "9999-12-31T23:59:59Z"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "openfga"}


class FgaError(RuntimeError):
    pass


def settings() -> dict[str, str]:
    file = _env_file()
    port = os.environ.get("OPENFGA_PORT") or file.get("OPENFGA_PORT") or "8095"
    url = os.environ.get("CF_OPENFGA_URL", f"http://127.0.0.1:{port}")
    host = urlparse(url).hostname or ""
    if host not in LOCAL_HOSTS:
        raise FgaError(f"refusing non-local OpenFGA endpoint {host!r}; allowed: {sorted(LOCAL_HOSTS)}")
    return {"url": url.rstrip("/"),
            "key": os.environ.get("OPENFGA_PRESHARED_KEY") or file.get("OPENFGA_PRESHARED_KEY", "")}


class Fga:
    def __init__(self, url: str | None = None, key: str | None = None, timeout: float = 10.0):
        cfg = settings()
        self.url, self.key, self.timeout = url or cfg["url"], key if key is not None else cfg["key"], timeout

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(self.url + path, method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Bearer {self.key}"} if self.key else {})})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raise FgaError(f"{method} {path}: HTTP {e.code} {e.read()[:300].decode(errors='replace')}") from e
        except (OSError, http.client.HTTPException) as e:  # refused, reset, timed out, or not an HTTP server
            raise FgaError(f"{method} {path}: OpenFGA unreachable at {self.url} ({getattr(e, 'reason', e)}); run make up") from e
        return json.loads(raw) if raw else {}

    # stores and models -------------------------------------------------------------------------------------------
    def stores(self) -> list[dict]:
        out, token = [], ""
        while True:
            r = self.call("GET", "/stores?" + urlencode({"page_size": 100, "continuation_token": token}))
            out += r.get("stores", [])
            token = r.get("continuation_token", "")
            if not token:
                return out

    def ensure_store(self, name: str) -> str:
        for st in self.stores():
            if st["name"] == name:
                return st["id"]
        return self.call("POST", "/stores", {"name": name})["id"]

    def latest_model(self, store: str) -> dict | None:
        r = self.call("GET", f"/stores/{store}/authorization-models?page_size=1")
        models = r.get("authorization_models", [])
        return models[0] if models else None

    def ensure_model(self, store: str) -> str:
        want = model_doc()
        have = self.latest_model(store)
        if have and _norm({k: have.get(k) for k in want}) == _norm(want):
            return have["id"]
        return self.call("POST", f"/stores/{store}/authorization-models", want)["authorization_model_id"]

    # tuples ------------------------------------------------------------------------------------------------------
    def write(self, store: str, model: str, writes: list[dict] = (), deletes: list[dict] = ()) -> None:
        for i in range(0, max(len(writes), len(deletes)), 100):
            body: dict = {"authorization_model_id": model}
            if writes[i:i + 100]:
                body["writes"] = {"tuple_keys": list(writes[i:i + 100]), "on_duplicate": "ignore"}
            if deletes[i:i + 100]:
                body["deletes"] = {"tuple_keys": list(deletes[i:i + 100]), "on_missing": "ignore"}
            self.call("POST", f"/stores/{store}/write", body)

    def read_all(self, store: str) -> list[dict]:
        out, token = [], ""
        while True:
            r = self.call("POST", f"/stores/{store}/read", {"page_size": 100, "continuation_token": token})
            out += r.get("tuples", [])
            token = r.get("continuation_token", "")
            if not token:
                return out

    def changes(self, store: str) -> list[dict]:
        out, token = [], ""
        while True:
            r = self.call("GET", f"/stores/{store}/changes?" + urlencode({"page_size": 100,
                                                                         "continuation_token": token}))
            batch = r.get("changes", [])
            out += batch
            nxt = r.get("continuation_token", "")
            if not batch or not nxt or nxt == token:
                return out
            token = nxt

    def check(self, store: str, model: str, user: str, relation: str, obj: str, at: str) -> bool:
        r = self.call("POST", f"/stores/{store}/check",
                      {"authorization_model_id": model, "tuple_key": {"user": user, "relation": relation, "object": obj},
                       "context": {"at": at}})
        return bool(r.get("allowed"))

    def list_users(self, store: str, model: str, obj: str, relation: str, at: str) -> list[str]:
        otype, oid = obj.split(":", 1)
        r = self.call("POST", f"/stores/{store}/list-users",
                      {"authorization_model_id": model, "object": {"type": otype, "id": oid}, "relation": relation,
                       "user_filters": [{"type": "user"}], "context": {"at": at}})
        return sorted(u["object"]["id"] for u in r.get("users", []) if "object" in u)


def model_doc() -> dict:
    doc = json.loads(MODEL_FILE.read_text())
    return {k: v for k, v in doc.items() if not k.startswith("_")}


def _norm(v):
    """Drop empty values, so a model read back (which fills defaults) compares equal to the one written."""
    if isinstance(v, dict):
        out = {k: _norm(x) for k, x in v.items()}
        return {k: x for k, x in out.items() if x not in ("", None, {}, [])}
    if isinstance(v, list):
        return [_norm(x) for x in v]
    return v


def store_name(run: str, tenant: str) -> str:
    return f"cf-{run}-{tenant}"


# rows <-> tuples -------------------------------------------------------------------------------------------------
def tuple_from_row(r: dict) -> dict:
    user, relation, obj = r["sourceId"].split("|")
    return {"user": user, "relation": relation, "object": obj,
            "condition": {"name": "in_window",
                          "context": {"from": r["writtenAt"], "until": r.get("deletedAt") or OPEN}}}


def _ts(v: str) -> str:
    """OpenFGA returns RFC 3339 with fractional seconds; the graph keeps second precision, UTC, with Z."""
    return datetime.fromisoformat(v).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def row_from_tuple(t: dict, *, tenant: str, run: str, store: str, model: str, delegated: dict[str, str]) -> tuple:
    k = t["key"]
    user, relation, obj = k["user"], k["relation"], k["object"]
    ctx = (k.get("condition") or {}).get("context") or {}
    subj, _, subj_rel = user.partition("#")
    otype, oid = obj.split(":", 1)
    sid = f"{user}|{relation}|{obj}"
    frm = _ts(ctx["from"]) if "from" in ctx else _ts(t["timestamp"])
    until = _ts(ctx["until"]) if ctx.get("until") and _ts(ctx["until"]) != OPEN else None
    row = {"tenant": tenant, "source": "openfga", "sourceId": sid, "version": "1", "observedAt": frm,
           "effectiveFrom": frm, "effectiveTo": until, "run": run, "subjectId": subj.split(":", 1)[1],
           "objectId": oid, "relation": relation, "subjectRelation": subj_rel or None, "modelId": model,
           "writtenAt": frm, "deletedAt": until, "delegatedBy": delegated.get(sid), "storeId": store}
    return ("fga_tuples_portfolio" if otype == "portfolio" else "fga_tuples_principal"), row


def publish(run: str, fga: Fga | None = None) -> dict:
    """Write the run's grants to OpenFGA. Returns {tenant: {store, model, tuples}}."""
    assert_run_id(run)
    fga = fga or Fga()
    _, rows = read_run(run)
    by_tenant: dict[str, list[dict]] = {}
    for t in TABLES:
        for r in rows.get(t, []):
            by_tenant.setdefault(r["tenant"], []).append(r)
    out = {}
    for tenant, rs in sorted(by_tenant.items()):
        store = fga.ensure_store(store_name(run, tenant))
        model = fga.ensure_model(store)
        fga.write(store, model, [tuple_from_row(r) for r in sorted(rs, key=lambda r: r["sourceId"])])
        out[tenant] = {"store": store, "model": model, "tuples": len(rs)}
    return out


def sync(run: str, fga: Fga | None = None, stores: dict | None = None) -> dict:
    """Copy every tuple of the run's stores into Neo4j, then close copies OpenFGA no longer holds."""
    assert_run_id(run)
    fga = fga or Fga()
    onto = Ontology.load().validate()
    _, rows = read_run(run)
    delegated = {r["sourceId"]: r["delegatedBy"] for t in TABLES for r in rows.get(t, []) if r.get("delegatedBy")}
    if stores is None:
        prefix = f"cf-{run}-"
        stores = {st["name"][len(prefix):]: {"store": st["id"]} for st in fga.stores() if st["name"].startswith(prefix)}
    stmts = statements()
    report = {}
    drv, db = driver(write=True)
    with drv, drv.session(database=db) as s:
        for tenant, info in sorted(stores.items()):
            store = info["store"]
            model = info.get("model") or fga.latest_model(store)["id"]
            tuples = fga.read_all(store)
            events = []
            for t in sorted(tuples, key=lambda t: (t["key"]["user"], t["key"]["relation"], t["key"]["object"])):
                table, row = row_from_tuple(t, tenant=tenant, run=run, store=store, model=model, delegated=delegated)
                events.append(event_from_row(onto, table, {k: ("" if v is None else v) for k, v in row.items()}))
            events.sort(key=lambda e: (0 if e["table"] == "fga_tuples_principal" else 1, e["sourceId"]))
            res = apply_events(s, events, stmts)
            if res.rejected or res.pending:
                raise LoadError(f"OpenFGA copy left rejected/pending rows: {res.rejected or res.pending}")
            present = {e["sourceId"] for e in events}
            open_ids = {r["sourceId"] for r in run_tool(s, "fga_tuples_open", tenant=tenant, storeId=store)}
            gone = sorted(open_ids - present)
            closed = 0
            if gone:
                deleted_at = _deleted_at(fga.changes(store))
                for sid in gone:
                    at = deleted_at.get(sid) or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                    closed += run_tool(s, "fga_tuples_close", tenant=tenant, sourceIds=[sid],
                                       deletedAt=at)[0]["closed"]
            report[tenant] = {"store": store, "model": model, "tuples": len(tuples), "accepted": res.accepted,
                              "duplicate": res.duplicate, "closed": closed}
    return report


def _deleted_at(changes: list[dict]) -> dict[str, str]:
    out = {}
    for c in changes:
        k = c["tuple_key"]
        sid = f"{k['user']}|{k['relation']}|{k['object']}"
        if c["operation"] == "TUPLE_OPERATION_DELETE":
            out[sid] = _ts(c["timestamp"])
        else:
            out.pop(sid, None)
    return out


def statements() -> dict[str, str]:
    gen = json.loads((ROOT / "graph/generated/sink.json").read_text())
    return {t: spec["statement"] for t, spec in gen["tables"].items() if spec["feed"] == FEED}


def apply(run: str) -> dict:
    """Seed step: start the run's stores afresh, publish the grants, then copy them back. Returns the per-tenant sync
    report."""
    reset(run)
    fga = Fga()
    pub = publish(run, fga)
    return sync(run, fga, pub)


def reset(run: str) -> dict:
    assert_run_id(run)
    fga = Fga()
    gone = []
    for st in fga.stores():
        if st["name"].startswith(f"cf-{run}-"):
            fga.call("DELETE", f"/stores/{quote(st['id'])}")
            gone.append(st["name"])
    return {"deletedStores": gone}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["apply", "sync", "check", "reset"])
    ap.add_argument("--run", default="demo42")
    ap.add_argument("--tenant", default="N")
    ap.add_argument("--user")
    ap.add_argument("--relation", default="viewer")
    ap.add_argument("--object")
    ap.add_argument("--at")
    a = ap.parse_args(argv)
    if a.command == "apply":
        out = apply(a.run)
    elif a.command == "sync":
        out = sync(a.run)
    elif a.command == "reset":
        out = reset(a.run)
    else:
        fga = Fga()
        store = fga.ensure_store(store_name(a.run, a.tenant))
        model = fga.latest_model(store)["id"]
        out = {"allowed": fga.check(store, model, f"user:{a.user}", a.relation, a.object, a.at), "model": model}
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
