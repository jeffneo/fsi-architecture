"""The Apache Ossie documents of architecture G: load, validate against the pinned schemas, resolve references, hash.

Pinned spec: Ossie 0.3.0.dev0 as of apache/ossie@42f87adc (the submodule of apache/ossie-converters@a94596d9, whose
dbt converter architecture G uses). The schemas are vendored in contracts/ossie/schema; their cross-file references to the
moving `main` branch are resolved to the vendored copies, so validation never reads the network. The `ossie` extra
adds a second check with the Ossie SDK's own models (validate_with_sdk).

Each version is three documents: ontology, semantic model and the mapping between them (contracts/ossie/README.md).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import jsonschema
import yaml
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "contracts/ossie"
SCHEMA_DIR = DIR / "schema"
SPEC_VERSION = "0.3.0.dev0"
PIN = {"spec": SPEC_VERSION, "ossie": "apache/ossie@42f87adcb25d1d45417c55c31ff4f464035860f3",
       "converters": "apache/ossie-converters@a94596d9cb781982a703653e147dc1af58a6fcb5",
       "converter": "apache-ossie-dbt 0.2.0.dev0 (MetricFlow 0.214)"}
ONTOLOGY_ID = "cf-control"
KINDS = ("ontology", "semantic_model", "mapping")
SCHEMAS = {"ontology": "ontology.json", "semantic_model": "ossie-schema.json", "mapping": "mapping.json"}
# The vendored schemas refer to each other through the main branch; resolve those to the pinned copies.
_ALIASES = {
    "https://raw.githubusercontent.com/apache/ossie/main/core-spec/ossie-schema.json": "ossie-schema.json",
    "https://raw.githubusercontent.com/apache/ossie/main/ontology/ontology.json": "ontology.json",
    "https://raw.githubusercontent.com/apache/ossie/main/ontology/mapping.json": "mapping.json",
}


class OssieError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


def path(version: str, kind: str) -> Path:
    stem = {"ontology": f"cf-control.v{version}.ontology", "semantic_model": f"cf-holdings.v{version}.semantic_model",
            "mapping": f"cf-control.v{version}.mapping"}[kind]
    return DIR / f"{stem}.yaml"


def versions() -> list[str]:
    """Versions with an ontology document, in numeric order."""
    return sorted((p.name.split(".")[1][1:] for p in DIR.glob("cf-control.v*.ontology.yaml")), key=int)


@cache
def _registry() -> Registry:
    resources = []
    for f in SCHEMA_DIR.glob("*.json"):
        doc = json.loads(f.read_text())
        resources.append((doc["$id"], Resource.from_contents(doc)))
    for alias, name in _ALIASES.items():
        resources.append((alias, Resource.from_contents(json.loads((SCHEMA_DIR / name).read_text()))))
    return Registry().with_resources(resources)


def schema_problems(doc: dict, kind: str) -> list[str]:
    schema = json.loads((SCHEMA_DIR / SCHEMAS[kind]).read_text())
    v = jsonschema.Draft202012Validator(schema, registry=_registry())
    return [f"{kind}: {'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message[:200]}"
            for e in sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path))]


@dataclass(frozen=True)
class Version:
    """One version of the business definition: its three Ossie documents, as parsed YAML."""

    version: str
    ontology: dict
    semantic_model: dict
    mapping: dict
    texts: tuple[str, str, str]

    @property
    def definition_id(self) -> str:
        return f"{ONTOLOGY_ID}@{self.version}"

    @property
    def annotations(self) -> dict:
        return self.ontology.get("annotations", {})

    @property
    def content_hash(self) -> str:
        """sha256 over the three documents' bytes, in KINDS order: what the graph records as loaded."""
        h = hashlib.sha256()
        for t in self.texts:
            h.update(hashlib.sha256(t.encode()).digest())
        return "sha256:" + h.hexdigest()

    def concept(self, name: str) -> dict:
        for c in self.ontology["ontology"]:
            if c["concept"] == name:
                return c
        raise KeyError(name)

    def relationship(self, qualified: str) -> dict:
        concept, rel = qualified.split(".", 1)
        for r in self.concept(concept).get("relationships", []):
            if r["name"] == rel:
                return r
        raise KeyError(qualified)

    def dataset(self, name: str) -> dict:
        for d in self.semantic_model["datasets"]:
            if d["name"] == name:
                return d
        raise KeyError(name)

    def field(self, dataset: str, name: str) -> dict:
        for f in self.dataset(dataset)["fields"]:
            if f["name"] == name:
                return f
        raise KeyError(f"{dataset}.{name}")


def load(version: str) -> Version:
    texts = tuple(path(version, k).read_text() for k in KINDS)
    docs = [yaml.safe_load(t) for t in texts]
    return Version(version, *docs, texts=texts)


def validate(v: Version) -> Version:
    """Schema validation plus the rules the schemas cannot express: references between the three documents, version
    annotations, mapped concepts and relationships that exist, and dataset fields the mapping names."""
    p: list[str] = []
    for kind in KINDS:
        doc = getattr(v, kind)
        p += schema_problems(doc, kind)
        if doc.get("version") != SPEC_VERSION:
            p.append(f"{kind}: version {doc.get('version')!r} is not the pinned spec {SPEC_VERSION}")
    if p:
        raise OssieError(p)
    ann = v.annotations
    if ann.get("cf:ontologyId") != ONTOLOGY_ID or ann.get("cf:version") != v.version:
        p.append(f"ontology annotations must name {ONTOLOGY_ID} version {v.version}, got {ann}")
    if ann.get("cf:status") not in ("approved", "proposed"):
        p.append(f"ontology cf:status must be approved or proposed, got {ann.get('cf:status')!r}")
    m = v.mapping
    for ref, doc, f in (("ontology_ref", v.ontology, path(v.version, "ontology")),
                        ("semantic_model_ref", v.semantic_model, path(v.version, "semantic_model"))):
        if m[ref]["name"] != doc["name"]:
            p.append(f"mapping {ref} names {m[ref]['name']!r}, the document is {doc['name']!r}")
        if (path(v.version, "mapping").parent / m[ref].get("iri", "")).resolve() != f.resolve():
            p.append(f"mapping {ref} iri {m[ref].get('iri')!r} does not resolve to {f.name}")
    concepts = {c["concept"]: c for c in v.ontology["ontology"]}
    datasets = {d["name"]: {f["name"] for f in d["fields"]} for d in v.semantic_model["datasets"]}

    def check_expr(expr: str, where: str) -> None:
        ref = expr.split(" WHERE ", 1)[0].strip()
        ds, _, fld = ref.partition(".")
        if fld not in datasets.get(ds, set()):
            p.append(f"mapping {where}: {ref!r} is not a field of the semantic model")

    def rels(concept: str) -> dict:
        return {r["name"]: r for r in concepts[concept].get("relationships", [])}

    def walk_object(om: dict, concept: str | None, where: str) -> None:
        concept = om.get("concept", concept)
        if concept not in concepts:
            p.append(f"mapping {where}: unknown concept {concept!r}")
            return
        if "expression" in om:
            check_expr(om["expression"], where)
        for rm in om.get("referent_mappings", []):
            if rm["relationship"] not in concepts[concept].get("identify_by", []):
                p.append(f"mapping {where}: {concept}.{rm['relationship']} is not an identifying relationship")
            if "expression" in rm:
                check_expr(rm["expression"], where)

    def walk_links(lms: list, concept: str, where: str, depth: int = 1) -> None:
        """A level-1 link mapping maps objects of the concept itself; a child maps the player of the next role of
        the relationship it names (Ossie link mapping trees)."""
        for i, lm in enumerate(lms):
            w = f"{where}[{i}]"
            rel = lm.get("relationship")
            if rel and rel not in rels(concept):
                p.append(f"mapping {w}: {concept}.{rel} is not in the ontology")
                continue
            if rel and rels(concept)[rel].get("derived_by"):
                p.append(f"mapping {w}: {concept}.{rel} is derived and must not be mapped")
            roles = rels(concept)[rel].get("roles", []) if rel else []
            if rel and len(roles) != depth - 1:
                p.append(f"mapping {w}: {concept}.{rel} has {len(roles) + 1} roles, mapped at level {depth}")
            player = concept if depth == 1 else (roles[-1]["concept"] if roles else None)
            walk_object(lm["object_mapping"], player, w)
            walk_links(lm.get("children", []), concept, w, depth + 1)

    for cm in m["concept_mappings"]:
        c = cm["concept"]
        if c not in concepts:
            p.append(f"mapping: unknown concept {c!r}")
            continue
        for i, om in enumerate(cm.get("object_mappings", [])):
            walk_object(om, c, f"{c}.object_mappings[{i}]")
        walk_links(cm.get("link_mappings", []), c, f"{c}.link_mappings")
    for r in v.semantic_model.get("relationships", []):
        for side, cols in (("from", "from_columns"), ("to", "to_columns")):
            if not set(r[cols]) <= datasets.get(r[side], set()):
                p.append(f"semantic model relationship {r['name']}: {r[side]}.{r[cols]} not declared")
    if p:
        raise OssieError(p)
    return v


@cache
def all_versions() -> dict[str, Version]:
    return {ver: validate(load(ver)) for ver in versions()}


def validate_with_sdk(v: Version) -> None:
    """Second opinion from the pinned Ossie SDK's Pydantic models (needs the ossie extra). The pinned SDK predates its
    standalone mapping-document model, so each concept mapping is checked with OssieConceptMapping; the document
    envelope is covered by the vendored mapping.json."""
    from ossie.models import OssieConceptMapping, OssieOntologyModel, OssieSemanticModel

    OssieOntologyModel.from_ossie_yaml(v.texts[0])
    OssieSemanticModel.from_ossie_yaml(v.texts[1])
    for cm in v.mapping["concept_mappings"]:
        OssieConceptMapping.model_validate(cm)


def main(argv: list[str]) -> int:
    """Validate every version against the vendored schemas and the rules above; with --sdk, also against the pinned
    Ossie SDK (needs the ossie extra)."""
    for v in all_versions().values():
        if "--sdk" in argv:
            validate_with_sdk(v)
        print(f"ossie: {v.definition_id} valid ({v.ontology['name']}, {v.semantic_model['name']}, {v.mapping['name']}; "
              f"{v.content_hash[:19]}…){' and accepted by the Ossie SDK' if '--sdk' in argv else ''}")
    print(f"ossie: spec {SPEC_VERSION} pinned at {PIN['ossie']}")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main(sys.argv[1:]))
