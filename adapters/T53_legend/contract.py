"""T53 FINOS Legend: approved model mappings → a field-level lineage graph, compared against the ontology (README T53).

Source: a Legend model in the engine's JSON protocol (PureModelContextData, as grammarToJson and the SDLC/Depot
entities carry it): classes with typed properties, a relational Database store and a Mapping. Each class carries the
project release it belongs to as tagged values of a T53::governance::Release profile (version, releasedOn, status);
only classes with status "approved" are extracted ("approved model mappings from versioned project artifacts").

Normalized: one record per property of an approved class (README "class, property, sourceColumn"): its Legend type,
how it is derived (transform), from which columns, and how it compares with the ontology (the class name is the
label; the property must be declared there with a compatible type).
Transforms, kept apart (README acceptance: "Mark manual and inferred transformations separately"):
  direct    the mapping reads one column as is
  manual    the mapping applies an authored expression (a DynaFunction such as concat or toUpper) or an enumeration
            mapping
  inferred  the class mapping does not map the property; the adapter found a main-table column whose name matches
            (camelCase -> UPPER_SNAKE). Never an approved mapping: a lineage hint to confirm.
  unmapped  neither: listed in the outcome, no lineage edge
Effect (supervision bundle): LegendClass, LegendProperty, LegendSourceColumn nodes, LEGEND_PROPERTY_OF and
LEGEND_DERIVED_FROM {transform, mapping, expression}.

Live: a real Legend Engine (5.6.2) renders the happy model to Pure grammar (jsonToGrammar), parses it back
(grammarToJson) and compiles it; the adapter reads the engine's JSON.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t53"
TENANT = "N"
SOURCE = "legend"
ONTOLOGY = "supervision"
PROFILE = "T53::governance::Release"
ENGINE_VERSION = "5.6.2"
TYPES = {"String": "STRING", "Integer": "INTEGER", "Float": "FLOAT", "Decimal": "FLOAT", "Number": "FLOAT",
         "Boolean": "BOOLEAN", "StrictDate": "DATE", "Date": "DATE", "DateTime": "ZONED DATETIME"}


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).upper()


def _col_id(db: str, schema: str, table: str, column: str) -> str:
    return f"{db}.{schema}.{table}.{column}"


def _render(op: dict, cols: list[str]) -> str:
    """A relational operation as text; collects the column ids it reads."""
    t = op.get("_type")
    if t == "column":
        tb = op["table"]
        cols.append(_col_id(tb["database"], tb["schema"], tb["table"], op["column"]))
        return f"{tb['table']}.{op['column']}"
    if t == "dynaFunc":
        return f"{op['funcName']}({', '.join(_render(p, cols) for p in op.get('parameters', []))})"
    if t == "literal":
        return json.dumps(op.get("value"))
    if t == "elemtWithJoins":
        return "@" + "/".join(j["name"] for j in op.get("joins", [])) + (
            f" | {_render(op['relationalElement'], cols)}" if op.get("relationalElement") else "")
    return f"<{t}>"


def _ontology_index() -> dict[str, dict[str, str]]:
    from adapters.contract import effects
    onto = effects.ontology(ONTOLOGY)
    return {onto.label(nid): {k: v.get("type", "STRING") for k, v in n.get("properties", {}).items()}
            for nid, n in onto.nodes.items()}


def parse(raw: bytes) -> tuple[list[dict], dict]:
    doc = json.loads(raw)
    els = doc.get("elements", [])
    classes = {f"{e['package']}::{e['name']}": e for e in els if e["_type"] == "class"}
    enums = {f"{e['package']}::{e['name']}" for e in els if e["_type"] == "Enumeration"}
    columns: dict[str, str] = {}
    for db in (e for e in els if e["_type"] == "relational"):
        path = f"{db['package']}::{db['name']}"
        for s in db.get("schemas", []):
            for tb in s.get("tables", []):
                for c in tb.get("columns", []):
                    columns[_col_id(path, s["name"], tb["name"], c["name"])] = c["type"]["_type"]
    mapped: dict[str, dict] = {}  # class path -> {mapping, mainTable, props: {name: pm}}
    for m in (e for e in els if e["_type"] == "mapping"):
        mpath = f"{m['package']}::{m['name']}"
        for cm in m.get("classMappings", []):
            mt = cm.get("mainTable") or {}
            mapped[cm["class"]] = {"mapping": mpath, "mainTable": mt,
                                   "props": {pm["property"]["property"]: pm for pm in cm.get("propertyMappings", [])}}
    onto = _ontology_index()
    records, skipped = [], []
    for cpath, c in sorted(classes.items()):
        tags = {tv["tag"]["value"]: tv["value"] for tv in c.get("taggedValues", [])
                if tv["tag"]["profile"] == PROFILE}
        if tags.get("status") != "approved":
            skipped.append({"class": cpath, "status": tags.get("status"), "version": tags.get("version")})
            continue
        label = c["name"] if c["name"] in onto else None
        cm = mapped.get(cpath)
        for p in c.get("properties", []):
            ltype = p["genericType"]["rawType"]["fullPath"]
            mult = p["multiplicity"]
            ub = mult.get("upperBound")
            rec = {"class": cpath, "property": p["name"], "legendType": ltype,
                   "multiplicity": f"{mult['lowerBound']}..{'*' if ub is None else ub}",
                   "release": tags.get("version"), "releasedOn": tags.get("releasedOn"),
                   "mapping": cm["mapping"] if cm else None, "transform": "unmapped", "sourceColumns": [],
                   "expression": None, "ontologyLabel": label, "ontologyType": None, "typeMatch": None}
            pm = cm["props"].get(p["name"]) if cm else None
            if pm:
                cols: list[str] = []
                text = _render(pm["relationalOperation"], cols)
                if pm.get("enumMappingId"):
                    rec["transform"], text = "manual", f"EnumerationMapping {pm['enumMappingId']}({text})"
                else:
                    rec["transform"] = "direct" if pm["relationalOperation"]["_type"] == "column" else "manual"
                rec["sourceColumns"], rec["expression"] = sorted(set(cols)), (None if rec["transform"] == "direct"
                                                                              else text)
            elif cm and cm["mainTable"]:
                mt = cm["mainTable"]
                guess = _col_id(mt["database"], mt["schema"], mt["table"], _snake(p["name"]))
                if guess in columns:
                    rec["transform"], rec["sourceColumns"] = "inferred", [guess]
                    rec["expression"] = f"name match {p['name']} ~ {mt['table']}.{_snake(p['name'])}"
            if label:
                want = TYPES.get(ltype, "STRING" if ltype in enums else None)
                rec["ontologyType"] = onto[label].get(p["name"])
                rec["typeMatch"] = None if rec["ontologyType"] is None else rec["ontologyType"] == want
            records.append(rec)
    records.sort(key=lambda r: (r["class"], r["property"]))
    return records, {"columns": columns, "skipped": skipped}


def build(records: list[dict], columns: dict[str, str], tenant: str = TENANT, run: str = RUN) -> Effect:
    eff = Effect()
    first: dict[str, str] = {}
    for r in records:
        for c in r["sourceColumns"]:
            first[c] = min(first.get(c, r["releasedOn"]), r["releasedOn"])

    def env(sid: str, day: str) -> dict:
        return {"source": SOURCE, "sourceId": sid, "version": 1, "observedAt": f"{day}T00:00:00Z",
                "effectiveFrom": f"{day}T00:00:00Z", "run": run}

    for cpath in sorted({r["class"] for r in records}):
        r0 = next(r for r in records if r["class"] == cpath)
        pkg, _, name = cpath.rpartition("::")
        eff.nodes.append(node("LegendClass", {"tenant": tenant, "id": cpath}, path=cpath, name=name, package=pkg,
                              ontologyLabel=r0["ontologyLabel"], **env(f"{cpath}@{r0['release']}", r0["releasedOn"])))
    for r in records:
        pid = f"{r['class']}.{r['property']}"
        eff.nodes.append(node("LegendProperty", {"tenant": tenant, "id": pid}, name=r["property"],
                              legendType=r["legendType"], multiplicity=r["multiplicity"],
                              ontologyType=r["ontologyType"], **env(f"{pid}@{r['release']}", r["releasedOn"])))
        e = env(f"{pid}@{r['release']}", r["releasedOn"])
        eff.rels.append(rel("LEGEND_PROPERTY_OF", ("LegendProperty", {"tenant": tenant, "id": pid}),
                            ("LegendClass", {"tenant": tenant, "id": r["class"]}),
                            {"tenant": tenant, "source": SOURCE, "sourceId": e["sourceId"], "version": 1},
                            observedAt=e["observedAt"], effectiveFrom=e["effectiveFrom"], run=run))
        for c in r["sourceColumns"]:
            eff.rels.append(rel("LEGEND_DERIVED_FROM", ("LegendProperty", {"tenant": tenant, "id": pid}),
                                ("LegendSourceColumn", {"tenant": tenant, "id": c}),
                                {"tenant": tenant, "source": SOURCE, "sourceId": f"{pid}<{c}@{r['release']}",
                                 "version": 1}, transform=r["transform"], mapping=r["mapping"],
                                expression=r["expression"], observedAt=e["observedAt"],
                                effectiveFrom=e["effectiveFrom"], run=run))
    for c in sorted(first):
        db, schema, table, col = c.rsplit(".", 3)
        eff.nodes.append(node("LegendSourceColumn", {"tenant": tenant, "id": c}, database=db, schemaName=schema,
                              tableName=table, columnName=col, columnType=columns.get(c), **env(c, first[c])))
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels.sort(key=lambda x: (x["type"], x["key"]["sourceId"]))
    return eff


def exchange(raw: bytes, case: str) -> Exchange:
    records, meta = parse(raw)
    by: dict[str, int] = {}
    for r in records:
        by[r["transform"]] = by.get(r["transform"], 0) + 1
    outcome = {
        "classes": len({r["class"] for r in records}), "properties": len(records),
        "byTransform": dict(sorted(by.items())),
        "inferred": [f"{r['class']}.{r['property']}" for r in records if r["transform"] == "inferred"],
        "manual": [f"{r['class']}.{r['property']}" for r in records if r["transform"] == "manual"],
        "unmapped": [f"{r['class']}.{r['property']}" for r in records if r["transform"] == "unmapped"],
        "skippedClasses": meta["skipped"],
        "ontology": {
            "labels": {c: next(r["ontologyLabel"] for r in records if r["class"] == c)
                       for c in sorted({r["class"] for r in records})},
            "notDeclared": [f"{r['class']}.{r['property']}" for r in records
                            if r["ontologyLabel"] and r["ontologyType"] is None],
            "typeMismatches": [{"property": f"{r['class']}.{r['property']}", "legendType": r["legendType"],
                                "ontologyType": r["ontologyType"]} for r in records if r["typeMatch"] is False]},
    }
    return Exchange(normalized=records, effect=build(records, meta["columns"]), outcome=outcome)


def live_check(env) -> LiveResult:
    port = env.port("engine", 6300)
    base = f"http://127.0.0.1:{port}/api/pure/v1"
    model = (HERE / "fixtures/happy.legend.json").read_bytes()
    status, grammar = env.http("POST", f"{base}/grammar/jsonToGrammar/model?renderStyle=STANDARD", model)
    if status != 200:
        raise RuntimeError(f"jsonToGrammar: HTTP {status} {grammar[:300]!r}")
    status, back = env.http("POST", f"{base}/grammar/grammarToJson/model?returnSourceInformation=false", grammar,
                            headers={"Content-Type": "text/plain"})
    if status != 200:
        raise RuntimeError(f"grammarToJson: HTTP {status} {back[:300]!r}")
    status, compiled = env.http("POST", f"{base}/compilation/compile", back)
    if status != 200 or json.loads(compiled).get("message") != "OK":
        raise RuntimeError(f"compile: HTTP {status} {compiled[:500]!r}")
    libs = env.exec("engine", "ls", "/app/libs")
    pat = re.compile(r"^legend-engine-shared-core-([0-9][^-]*?)\.jar$", re.MULTILINE)
    version = next((m.group(1) for m in pat.finditer(libs)), "unknown")
    return LiveResult(version=version, exchange=exchange(back, "happy"),
                      detail={"grammarBytes": len(grammar), "engineJsonBytes": len(back),
                              "compile": json.loads(compiled), "versionFrom": "/app/libs/legend-engine-shared-core-*.jar"})


CONTRACT = Contract(
    id="T53",
    source_format="FINOS Legend PureModelContextData JSON protocol (classes, relational store, mapping), as the "
                  "engine's grammarToJson writes it",
    ontology="supervision",
    cases=[Case("happy", "fixtures/happy.legend.json",
                "Release 1.4.0 (approved) of a supervision model: two classes mapped onto FILING and EXPOSURE. Six "
                "direct column mappings and one manual expression (toUpper on CCY); every property conforms to the "
                "bundle ontology's SupervisoryFiling and FiledExposure labels. Written as Pure grammar and converted "
                "by legend-engine 5.6.2 grammarToJson; compiles."),
           Case("edge", "fixtures/edge.legend.json",
                "README acceptance: manual and inferred transformations are marked separately. uti (concat) and "
                "action (enumeration mapping) are manual; reportDate is direct; submittedAt and reporterLei are not "
                "mapped and are inferred from same-named TRADE_REPORT columns (lineage hints, never approved "
                "mappings); notionalMinor has no column and stays unmapped. Against the ontology: submittedAt is a "
                "StrictDate where TradeReportSubmission declares ZONED DATETIME, reporterLei and notionalMinor are "
                "not declared. The draft class ComplaintCase (2.1.0-SNAPSHOT) is skipped, not extracted.")],
    exchange=exchange,
    live=Live(kind="service", version=ENGINE_VERSION, check=live_check, compose="live/compose.yml",
              note="finos/legend-engine-server-http-server:5.6.2 (amd64, emulated on Apple silicon; ~0.8 GB): "
                   "jsonToGrammar, grammarToJson and compile on the happy model"),
    activation="Read released project versions from Legend Depot (or SDLC project versions), never workspaces: "
               "fetch each version's entities as PureModelContextData and run the adapter; mark the release profile "
               "(T53::governance::Release here) the project uses for status, version and release date.",
    upstream="Legend Engine 5.6.2 protocol (PureModelContextData)",
    license="Apache-2.0",
)
