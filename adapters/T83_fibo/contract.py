"""T83 FIBO: FIBO Business Entities ownership and control classes → LinkML-shaped concepts carrying FIBO IRIs (README T83).

Source: FIBO OWL modules (RDF/XML as published, or a Turtle excerpt of them), parsed with rdflib. Only the Business
Entities classes that architectures B and G need are read: legal entity (Party), entity ownership (OwnershipAssertion), entity
owner, entity controlling party, controlled party and global ultimate parent.

Normalized: one record per core concept, the shape an Ossie concept takes after an OWL → LinkML conversion: the FIBO
IRI it carries, label, definition, named superclasses (is_a), slots (restrictions on a named filler: property, range,
cardinality) and the OWL axioms the conversion could not carry. The conversion is done here (linkml is not a project
dependency); its rule is stated so the dropped list can be checked: equivalentClass, disjointWith, hasValue and any
restriction or superclass whose filler is an anonymous class expression (union, intersection, complement, nested
restriction) are dropped and listed in Manchester-like syntax, never silently lost.
Matching: the core's reference IRI must be defined (rdf:type owl:Class) in the loaded modules ("exact"). If it is
not, a class with the same local name elsewhere in the modules is reported as "moved" for a person to confirm; a class
is never matched on label similarity ("none"). Every record carries legalDetermination: false: a FIBO class match
aligns vocabulary; it never decides that someone owns or controls an entity (README acceptance).
Effect: none (operational). The aligned concepts are input for the Ossie documents (architecture G), not graph data.

Live (library): rdflib parses the five published modules at the pinned FIBO release (GitHub edmcouncil/fibo tag
master_2026Q3); the normalized concepts must equal expected/happy.json, whose fixture is an excerpt of those modules.
"""

from __future__ import annotations

import urllib.request

import rdflib
from rdflib import URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, RDF, RDFS, SKOS

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

FIBO = "https://spec.edmcouncil.org/fibo/ontology/"
RELEASE = "master_2026Q3"
MODULES = {  # module path in the FIBO repository → the owl:versionIRI the pinned release declares
    "BE/LegalEntities/LegalPersons.rdf": FIBO + "BE/20251201/LegalEntities/LegalPersons/",
    "BE/OwnershipAndControl/OwnershipParties.rdf": FIBO + "BE/20250301/OwnershipAndControl/OwnershipParties/",
    "BE/OwnershipAndControl/ControlParties.rdf": FIBO + "BE/20250301/OwnershipAndControl/ControlParties/",
    "BE/OwnershipAndControl/CorporateOwnership.rdf": FIBO + "BE/20260701/OwnershipAndControl/CorporateOwnership/",
    "BE/OwnershipAndControl/CorporateControl.rdf": FIBO + "BE/20250301/OwnershipAndControl/CorporateControl/",
}
# Core concept → the FIBO IRI it is aligned to. Party's is the `reference` in contracts/ontology/connected-finance.yaml.
CONCEPTS = {
    "Party": FIBO + "BE/LegalEntities/LegalPersons/LegalEntity",
    "OwnershipAssertion": FIBO + "BE/OwnershipAndControl/OwnershipParties/EntityOwnership",
    "Owner": FIBO + "BE/OwnershipAndControl/OwnershipParties/EntityOwner",
    "ControllingParty": FIBO + "BE/OwnershipAndControl/ControlParties/EntityControllingParty",
    "ControlledParty": FIBO + "BE/OwnershipAndControl/ControlParties/ControlledParty",
    "UltimateParent": FIBO + "BE/OwnershipAndControl/CorporateControl/GlobalUltimateParent",
}
PREFIXES = {
    "fibo-be-le-lp": FIBO + "BE/LegalEntities/LegalPersons/",
    "fibo-be-le-fbo": FIBO + "BE/LegalEntities/FormalBusinessOrganizations/",
    "fibo-be-le-lei": FIBO + "BE/LegalEntities/LEIEntities/",
    "fibo-be-oac-cctl": FIBO + "BE/OwnershipAndControl/CorporateControl/",
    "fibo-be-oac-cown": FIBO + "BE/OwnershipAndControl/CorporateOwnership/",
    "fibo-be-oac-cpty": FIBO + "BE/OwnershipAndControl/ControlParties/",
    "fibo-be-oac-opty": FIBO + "BE/OwnershipAndControl/OwnershipParties/",
    "fibo-fnd-aap-ppl": FIBO + "FND/AgentsAndPeople/People/",
    "fibo-fnd-agr-ctr": FIBO + "FND/Agreements/Contracts/",
    "fibo-fnd-gao-obj": FIBO + "FND/GoalsAndObjectives/Objectives/",
    "fibo-fnd-law-lcap": FIBO + "FND/Law/LegalCapacity/",
    "fibo-fnd-oac-ctl": FIBO + "FND/OwnershipAndControl/Control/",
    "fibo-fnd-oac-own": FIBO + "FND/OwnershipAndControl/Ownership/",
    "fibo-fnd-org-fm": FIBO + "FND/Organizations/FormalOrganizations/",
    "fibo-fnd-rel-rel": FIBO + "FND/Relations/Relations/",
    "cmns-cls": "https://www.omg.org/spec/Commons/Classifiers/",
    "cmns-org": "https://www.omg.org/spec/Commons/Organizations/",
    "cmns-pts": "https://www.omg.org/spec/Commons/PartiesAndSituations/",
    "cmns-rga": "https://www.omg.org/spec/Commons/RegulatoryAgencies/",
    "cmns-rlcmp": "https://www.omg.org/spec/Commons/RolesAndCompositions/",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
}
CARD = {OWL.someValuesFrom: "some", OWL.allValuesFrom: "only"}
NUM = {OWL.minQualifiedCardinality: "min", OWL.maxQualifiedCardinality: "max", OWL.qualifiedCardinality: "exactly",
       OWL.minCardinality: "min", OWL.maxCardinality: "max", OWL.cardinality: "exactly"}
CAVEAT = ("A FIBO class match aligns vocabulary only. It is never a legal determination that a party owns or controls "
          "an entity; that needs the source documents and a person (scene B).")


def short(iri) -> str:
    s = str(iri)
    for p, ns in sorted(PREFIXES.items(), key=lambda kv: -len(kv[1])):
        if s.startswith(ns):
            return f"{p}:{s[len(ns):]}"
    return s


def render(g: rdflib.Graph, x) -> str:
    """A class expression in Manchester-like syntax."""
    if isinstance(x, URIRef):
        return short(x)
    for op, word in ((OWL.unionOf, " or "), (OWL.intersectionOf, " and ")):
        lst = g.value(x, op)
        if lst is not None:
            return "(" + word.join(sorted(render(g, m) for m in Collection(g, lst))) + ")"
    if (c := g.value(x, OWL.complementOf)) is not None:
        return f"not {render(g, c)}"
    if (lst := g.value(x, OWL.oneOf)) is not None:
        return "{" + ", ".join(sorted(render(g, m) for m in Collection(g, lst))) + "}"
    prop = g.value(x, OWL.onProperty)
    if prop is not None:
        for p, w in CARD.items():
            if (f := g.value(x, p)) is not None:
                return f"{short(prop)} {w} {render(g, f)}"
        if (v := g.value(x, OWL.hasValue)) is not None:
            return f"{short(prop)} value {render(g, v) if not isinstance(v, rdflib.Literal) else repr(str(v))}"
        for p, w in NUM.items():
            if (n := g.value(x, p)) is not None:
                f = g.value(x, OWL.onClass) or g.value(x, OWL.onDataRange)
                return f"{short(prop)} {w} {int(n)}" + (f" {render(g, f)}" if f is not None else "")
    return "<unrecognized class expression>"


def _slot(g: rdflib.Graph, r) -> dict | None:
    """A restriction LinkML can carry as a slot: a named (or absent) filler. None when it must be dropped."""
    prop = g.value(r, OWL.onProperty)
    if prop is None or g.value(r, OWL.hasValue) is not None:
        return None
    for p, w in CARD.items():
        f = g.value(r, p)
        if f is not None:
            return {"property": short(prop), "range": short(f), "cardinality": w} if isinstance(f, URIRef) else None
    for p, w in NUM.items():
        n = g.value(r, p)
        if n is not None:
            f = g.value(r, OWL.onClass) or g.value(r, OWL.onDataRange)
            if f is not None and not isinstance(f, URIRef):
                return None
            return {"property": short(prop), "range": short(f) if f is not None else None,
                    "cardinality": f"{w} {int(n)}"}
    return None


def concept(g: rdflib.Graph, name: str, ref: str) -> dict:
    classes = set(g.subjects(RDF.type, OWL.Class))
    iri, match = URIRef(ref), "exact"
    if iri not in classes:
        local = ref.rsplit("/", 1)[-1]
        moved = sorted(c for c in classes if isinstance(c, URIRef) and str(c).rsplit("/", 1)[-1] == local)
        iri, match = (moved[0], "moved") if len(moved) == 1 else (None, "none")
    rec = {"concept": name, "referenceIri": ref, "fiboIri": str(iri) if iri else None, "match": match,
           "label": None, "definition": None, "isA": [], "slots": [], "dropped": [], "legalDetermination": False}
    if iri is None:
        return rec
    lab, dfn = g.value(iri, RDFS.label), g.value(iri, SKOS.definition)
    rec["label"], rec["definition"] = (str(lab) if lab is not None else None), (str(dfn) if dfn is not None else None)
    for sup in g.objects(iri, RDFS.subClassOf):
        if isinstance(sup, URIRef):
            rec["isA"].append(short(sup))
        elif (s := _slot(g, sup)) is not None:
            rec["slots"].append(s)
        else:
            rec["dropped"].append(f"SubClassOf: {render(g, sup)}")
    rec["dropped"] += [f"EquivalentTo: {render(g, e)}" for e in g.objects(iri, OWL.equivalentClass)]
    rec["dropped"] += [f"DisjointWith: {render(g, e)}" for e in g.objects(iri, OWL.disjointWith)]
    rec["isA"].sort()
    rec["slots"].sort(key=lambda s: (s["property"], s["range"] or "", s["cardinality"]))
    rec["dropped"].sort()
    return rec


def normalize(g: rdflib.Graph) -> tuple[list[dict], dict]:
    recs = [concept(g, n, ref) for n, ref in sorted(CONCEPTS.items())]
    modules = sorted(({"ontology": str(o), "versionIri": str(g.value(o, OWL.versionIRI))}
                      for o in g.subjects(RDF.type, OWL.Ontology)), key=lambda m: m["ontology"])
    outcome = {"modules": modules, "concepts": len(recs),
               "matched": {k: sum(r["match"] == k for r in recs) for k in ("exact", "moved", "none")},
               "droppedAxioms": sum(len(r["dropped"]) for r in recs),
               "needsReview": [{"concept": r["concept"], "match": r["match"], "from": r["referenceIri"],
                                "to": r["fiboIri"]} for r in recs if r["match"] != "exact"],
               "caveat": CAVEAT}
    return recs, outcome


def exchange(raw: bytes, case: str) -> Exchange:
    g = rdflib.Graph().parse(data=raw.decode(), format="turtle")
    recs, outcome = normalize(g)
    return Exchange(normalized=recs, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    """rdflib parses the published modules at the pinned release; the release is confirmed by each module's own
    owl:versionIRI. Fetched from the public FIBO repository (read-only GET of the published ontology files)."""
    g = rdflib.Graph()
    seen = {}
    for path in MODULES:
        url = f"https://raw.githubusercontent.com/edmcouncil/fibo/{RELEASE}/{path}"
        with urllib.request.urlopen(url, timeout=60) as r:  # fixed public https URL of the pinned release
            data = r.read()
        m = rdflib.Graph().parse(data=data, format="xml")
        onto = next(m.subjects(RDF.type, OWL.Ontology))
        seen[path] = str(m.value(onto, OWL.versionIRI))
        g += m
    version = RELEASE if all(seen[p] == v for p, v in MODULES.items()) else f"unexpected versionIRIs {seen}"
    recs, outcome = normalize(g)
    return LiveResult(version=version, exchange=Exchange(normalized=recs, effect=None, outcome=outcome),
                      detail={"versionIris": seen, "triples": len(g), "rdflib": rdflib.__version__})


CONTRACT = Contract(
    id="T83",
    source_format="FIBO OWL ontology modules (RDF/XML as published; Turtle excerpt for the fixtures), Business "
                  "Entities: LegalPersons, OwnershipParties, ControlParties, CorporateOwnership, CorporateControl",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.ttl",
                "An excerpt of the five pinned FIBO modules (master_2026Q3): five concepts align exactly; Party's "
                "reference IRI (fibo-be-le-lp:LegalEntity, in the core ontology) is no longer defined there and "
                "resolves to cmns-org:LegalEntity, reported as moved for review. Dropped axioms are listed."),
           Case("edge", "fixtures/edge.ttl",
                "README acceptance: an equivalentClass definition, a disjointWith and a restriction with a union "
                "filler are dropped and listed; a lookalike class (controlling alliance) is not matched to the "
                "controlling-party concept on its label; two concepts stay unmatched; every record says "
                "legalDetermination false. Whether internal definitions should change is a modelling decision.")],
    exchange=exchange,
    live=Live(kind="library", version=RELEASE, check=live_check, compare="normalized",
              note="rdflib 7.6.0 parses the published FIBO BE modules fetched from GitHub edmcouncil/fibo at tag "
                   "master_2026Q3; each module's owl:versionIRI is checked"),
    activation="Point the adapter at a FIBO release (tag or spec.edmcouncil.org versioned IRIs), review the moved "
               "and unmatched concepts and the dropped axioms, then record the FIBO IRIs on the Ossie concepts.",
    upstream=f"FIBO {RELEASE} (BE modules with versionIRIs 20250301, 20251201, 20260701)",
    license="MIT",
)
