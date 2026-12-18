import csv
import io
import json
from pathlib import Path

import pytest

from adapters.tools import manifest
from graph.connection import UnsafeTarget, assert_local_write_target, assert_run_id
from graph.ontology import Ontology
from seed import generate

ROOT = Path(__file__).resolve().parents[2]
CHECKSUMS = ROOT / "seed/checksums/tiny-demo42.json"


def test_generator_is_deterministic():
    a = generate.generate("demo42", write=False)
    b = generate.generate("demo42", write=False)
    assert a == b


def test_generator_matches_committed_checksums():
    """Regenerate and compare with the committed checksums. Update deliberately with `make checksums`."""
    expected = json.loads(CHECKSUMS.read_text())
    assert generate.generate("demo42", write=False) == expected


def test_generated_headers_equal_ontology_columns():
    onto = Ontology.load().validate()
    files = generate.render(generate.build("demo42", generate.DEFAULT_FIXTURES))
    for name, data in files.items():
        header = next(csv.reader(io.StringIO(data.decode())))
        assert header == [c["name"] for c in onto.tables[name.removesuffix(".csv")]["columns"]]


def test_every_seeded_row_carries_run_and_tenant():
    t = generate.build("demo42", generate.ALL_FIXTURES)
    for table, rows in t.rows.items():
        for r in rows:
            assert r["run"] == "demo42" and r["tenant"] in {"N", "X", "T"}, table


def test_b_adverse_stays_in_its_own_tenant():
    t = generate.build("btest", ("b-adverse",))
    assert {r["tenant"] for rows in t.rows.values() for r in rows} == {"T"}


def test_b_correction_is_opt_in_and_needs_tiny():
    base = generate.build("demo42", generate.DEFAULT_FIXTURES)
    corr = generate.build("demo42", (*generate.DEFAULT_FIXTURES, "b-correction"))
    assert len(corr.rows["ownership"]) == len(base.rows["ownership"]) + 1
    with pytest.raises(ValueError):
        generate.build("demo42", ("b-correction",))


def test_scales_and_the_standard_truth_store():
    with pytest.raises(ValueError):
        generate.generate("demo42", scale="huge", write=False)
    man = generate.generate("utest", scale="standard", fixtures=(), write=False, multiplier=0.05)
    assert man["scale"] == "standard" and man["rows"]["payments.csv"] > 0
    assert man["history"] == {"tenant": "N", "start": "2025-12-01T00:00:00Z", "days": 180, "labelHorizonDays": 20}
    assert set(man["truth"]["sha256"]) == {"accounts.csv", "payments.csv", "generator.json"}
    assert not any(name.startswith("truth") for name in man["sha256"])  # truth is never a loadable table
    again = generate.generate("utest", scale="standard", fixtures=(), write=False, multiplier=0.05)
    assert again["combinedSha256"] == man["combinedSha256"]


@pytest.mark.parametrize("bad", ["", "*", "demo42; MATCH (n)", "DEMO42", "x", "a" * 40])
def test_run_ids_must_be_exact(bad):
    with pytest.raises(ValueError):
        assert_run_id(bad)


@pytest.mark.parametrize("uri,db", [("neo4j+s://prod.example.com:7687", "neo4j"), ("neo4j://127.0.0.1", "system"),
                                    ("bolt://localhost", "tools-storage")])
def test_writes_refuse_non_local_or_protected_targets(uri, db):
    with pytest.raises(UnsafeTarget):
        assert_local_write_target(uri, db)


def test_manifest_matches_readme():
    assert manifest.check() == []
    ids = [e["id"] for e in manifest.parse_readme()]
    assert ids == [f"T{i:02d}" for i in range(1, 84)]


def test_manifest_status_rules():
    m = manifest.load_manifest()
    for r in m["adapters"]:
        if r["status"] in ("blocked", "failed"):
            assert r["statusNote"], r["id"]
        if r["status"] == "live verified":  # ADR-006: only from passing live evidence for the pinned version
            live = r.get("live") or {}
            assert live.get("kind") in ("service", "library", "tool"), r["id"]
            assert live.get("version") == r["upstreamVersion"] and live.get("verifiedAt") and live.get("commit"), r["id"]
            assert list(manifest.ROOT.glob(f"adapters/{r['id']}_*/contract.py")), r["id"]
        if (r.get("live") or {}).get("kind") is None and r.get("live"):
            assert r["live"]["blocker"], f"{r['id']}: a contract without a live check states its blocker"
