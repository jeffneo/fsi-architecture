import csv
import json
import re
from pathlib import Path

import jsonschema
import pytest
import yaml

from graph.ontology import Ontology

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text()
TINY = ROOT / "seed/fixtures/tiny"
SCHEMAS = ROOT / "contracts/schemas"


def readme_blocks(lang: str) -> list[str]:
    section = README[README.index("## Shared data contract"):README.index("### Graph and API contracts")]
    return [b.strip() for b in re.findall(rf"```{lang}\n(.*?)```", section, re.DOTALL)]


@pytest.mark.parametrize("i,name", list(enumerate(["parties.csv", "ownership.csv", "holdings.csv",
                                                    "device_observations.csv"])))
def test_csv_fixtures_match_readme_verbatim(i, name):
    assert (TINY / name).read_text().strip() == readme_blocks("csv")[i]


def test_payment_and_documents_match_readme_verbatim():
    assert json.loads((TINY / "payment_e7.json").read_text()) == json.loads(readme_blocks("json")[0])
    assert (TINY / "documents.jsonl").read_text().strip() == readme_blocks("jsonl")[0]


def _rows(name):
    with (TINY / name).open(newline="") as f:
        return list(csv.DictReader(f))


def _schema(name):
    return json.loads((SCHEMAS / "fixtures" / name).read_text())


def _typed(row, ints=(), bools=()):
    out = dict(row)
    for k in ints:
        out[k] = int(out[k])
    for k in bools:
        out[k] = out[k] == "true"
    return out


@pytest.mark.parametrize("file,schema,ints,bools", [
    ("parties.csv", "party.schema.json", (), ()),
    ("ownership.csv", "ownership.schema.json", ("stakeBps",), ("verifiedControl",)),
    ("holdings.csv", "holding.schema.json", ("marketValueMinor",), ()),
    ("device_observations.csv", "device_observation.schema.json", (), ("shared",)),
])
def test_fixture_rows_validate(file, schema, ints, bools):
    for row in _rows(file):
        jsonschema.validate(_typed(row, ints, bools), _schema(schema))


def test_payment_and_document_rows_validate():
    jsonschema.validate(json.loads((TINY / "payment_e7.json").read_text()), _schema("payment_event.schema.json"))
    for line in (TINY / "documents.jsonl").read_text().splitlines():
        jsonschema.validate(json.loads(line), _schema("document_page.schema.json"))


def test_all_json_schemas_are_valid_schemas():
    for p in SCHEMAS.rglob("*.json"):
        jsonschema.Draft202012Validator.check_schema(json.loads(p.read_text()))


def test_access_matrix_covers_every_label_once_per_persona():
    labels = {Ontology.load().validate().label(n) for n in Ontology.load().nodes}
    matrix = yaml.safe_load((ROOT / "contracts/access/matrix.yaml").read_text())
    for persona, p in matrix["personas"].items():
        allow, deny = set(p["allow"]), set(p["deny"])
        assert not allow & deny, persona
        assert allow | deny == labels, f"{persona}: missing {labels - allow - deny}, unknown {(allow | deny) - labels}"


def test_research_persona_cannot_see_fraud_documents_or_accounts():
    research = yaml.safe_load((ROOT / "contracts/access/matrix.yaml").read_text())["personas"]["research"]
    assert research["documentScopes"] == ["research"]
    assert {"Account", "Case", "Device"} <= set(research["deny"])


def test_avro_placeholder_matches_payment_fields():
    avsc = json.loads((ROOT / "contracts/avro/payments.v1.avsc").read_text())
    payment = json.loads((TINY / "payment_e7.json").read_text())
    assert {f["name"] for f in avsc["fields"]} == set(payment)
