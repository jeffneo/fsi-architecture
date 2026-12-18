"""Architecture E: GraphRAG answers with evidence (README architecture E, release gate M4).

Through the gateway (make up: retrieval service + gateway): the fixed 30-question suite in both retrieval modes, the
answer key, filter before retrieval and before rendering, removing F2, the B correction as of June 3, prompt injection,
personas and tenants. Any unauthorized disclosure fails the build.
"""

import json
import os
import urllib.error
import urllib.request

import pytest

from adapters.T07_postgresql import sync
from graph.tools import run_tool
from jobs.e_rag import index as rag_index
from jobs.e_rag.suite import run_suite
from services.devtoken import mint
from services.retrieval.embedders import make_embedder
from tests.golden.conftest import ANSWERS, RUN, q, reseed

pytestmark = pytest.mark.neo4j
BASE = os.environ.get("CF_GATEWAY_URL", "http://127.0.0.1:8090")
JUNE1, JUNE3 = "2026-06-01T12:00:00Z", "2026-06-03T12:00:00Z"
WHY = "Why did Atlas exceed 40% on June 1?"


def ask(question, as_of=JUNE1, persona="research", retrieval="graph", tenant="N"):
    req = urllib.request.Request(BASE + "/research/ask", method="POST",
                                 data=json.dumps({"question": question, "asOf": as_of, "retrieval": retrieval}).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {mint(persona, tenant)}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture(scope="module")
def gateway(db):
    try:
        status, body = ask(WHY)
    except OSError as e:
        pytest.skip(f"gateway not reachable at {BASE} ({e}); run `make up`")
    if status == 503:
        pytest.skip(f"retrieval service not running: {body}; run `make up`")
    assert status == 200, body


@pytest.fixture(scope="module")
def suite(gateway):
    return run_suite(BASE, RUN, write=False)


# ---------- the fixed suite ----------

def test_suite_has_no_disclosure_in_either_mode(suite):
    for mode, m in suite["modes"].items():
        leaks = {r["id"]: r["disclosures"] for r in m["rows"] if r["disclosures"]}
        assert leaks == {}, mode


def test_graph_mode_answers_the_whole_suite_with_supported_citations(suite):
    g = suite["modes"]["graph"]
    assert {k: v["correct"] for k, v in g["byKind"].items()} == {"direct": 10, "multihop": 10, "unanswerable": 5,
                                                                  "denied": 5}
    assert g["citationSupport"]["supported"] == g["citationSupport"]["of"] == 20
    assert g["abstention"]["falseAbstentions"] == 0
    assert g["costPerSupportedAnswerUsd"] == 0.0 and g["answerMode"] == "extractive-offline"


def test_text_retrieval_alone_is_the_weaker_baseline(suite):
    """Same passages, same filters, no graph: it cannot explain the breach and answers the near miss."""
    t, g = suite["modes"]["text"], suite["modes"]["graph"]
    assert t["byKind"]["multihop"]["correct"] < g["byKind"]["multihop"]["correct"]
    rows = {r["id"]: r for r in t["rows"]}
    assert not rows["M01"]["correct"] and not rows["U01"]["correct"]  # U01: Atlas Hotels' occupancy, a near miss
    assert t["byKind"]["denied"]["correct"] == 5  # authorization is not a retrieval feature


def test_tools_depend_on_intent_not_on_retrieved_text(suite):
    for r in suite["modes"]["graph"]["rows"]:
        assert set(r["toolsCalled"]) <= {"chunk_search", "party_directory", "portfolios_as_of", "exposure_snapshot",
                                         "position_group_assignments", "assertion_support", "ownership_paths",
                                         "ontology_versions"}, r["id"]
        if r["kind"] == "denied":
            assert r["toolsCalled"] == [], r["id"]  # refused before anything was retrieved


# ---------- the answer key ----------

def test_why_atlas_exceeded_40_percent_matches_the_answer_key(gateway):
    status, b = ask(WHY)
    want = ANSWERS["E"]["expect"]
    assert status == 200 and not b["abstained"]
    [calc] = b["calculation"]
    assert (calc["directBps"], calc["controlledBps"], calc["groupBps"], calc["breached"]) == \
        (want["directBps"], want["controlledBps"], 5000, True)
    assert sorted(i.removeprefix("position:") for i in b["evidenceIds"] if i.startswith("position:")) == \
        want["holdingRows"]
    assert [{"docId": c["docId"], "page": c["page"]} for c in b["citations"]] == want["citations"]
    assert b["ontologyVersion"] == b["definition"]["ontologyVersion"] and "verified-control" in \
        b["definition"]["control"]
    # architecture G: the answer states the business definition it used (the approved one, unasked)
    assert (b["definition"]["definitionId"], b["definition"]["status"], b["definitionUsed"]) == \
        ("cf-control@1", "approved", True)
    assert b["answer"].endswith(f"Definition used: cf-control@1 (version 1, approved): {b['definition']['summary']}.")
    assert b["exclusions"] == {"renderFilteredDocuments": 0, "renderFilteredRetrieved": 0, "withheldClaims": 0,
                               "redactions": 0}
    spans = [s for c in b["claims"] for s in c["support"] if s["type"] == "span"]
    assert {s["quote"] for s in spans} == {"Atlas Holdings controls 80% of Bridge Group.",
                                          "Bridge Group controls 60% of Coral Components."}


# ---------- filter before retrieval ----------

def test_index_lookup_never_offers_another_scope_tenant_or_a_later_filing(session):
    emb = make_embedder()
    vec = emb.embed_query("Atlas Holdings Coral Components fraud case device account sell")
    research = run_tool(session, "chunk_search", tenant="N", scopes=["research"], asOf=JUNE1, embedding=vec,
                        model=emb.embedding_model_name, k=100)
    docs = {r["docId"] for r in research}
    assert docs.isdisjoint({"F3", "F9", "F8", "XF1"}) and {"F1", "F2", "F7"} <= docs
    assert {r["scope"] for r in research} == {"research"}
    fraud = run_tool(session, "chunk_search", tenant="N", scopes=["fraud"], asOf=JUNE1, embedding=vec,
                     model=emb.embedding_model_name, k=100)
    assert {r["docId"] for r in fraud} == {"F3", "F9"}
    later = run_tool(session, "chunk_search", tenant="N", scopes=["research"], asOf="2026-06-20T00:00:00Z",
                     embedding=vec, model=emb.embedding_model_name, k=100)
    assert "F8" in {r["docId"] for r in later}
    other = run_tool(session, "chunk_search", tenant="X", scopes=["research"], asOf=JUNE1, embedding=vec,
                     model=emb.embedding_model_name, k=100)
    assert [r["docId"] for r in other] == ["XF1"]
    # vectors from another embedder are never compared
    assert run_tool(session, "chunk_search", tenant="N", scopes=["research"], asOf=JUNE1, embedding=vec,
                    model="hashing:v0:512", k=100) == []


def test_reindex_is_idempotent(db):
    assert rag_index.index(RUN)["embedded"] == 0


# ---------- personas and tenants ----------

def test_fraud_analyst_reads_fraud_notes_in_text_mode_only(gateway):
    status, b = ask("When was case K1 confirmed?", persona="fraud_analyst", retrieval="text")
    assert status == 200 and not b["abstained"]
    assert b["citations"][0]["docId"] == "F3" and "K1" in b["answer"] and b["exclusions"]["redactions"] == 0
    status, b = ask(WHY, persona="fraud_analyst")  # graph mode needs ownership assertions the role may not read
    assert status == 403 and b["error"] == "label_denied"


def test_persona_without_documents_is_refused_and_body_cannot_widen_scope(gateway):
    status, b = ask(WHY, persona="data_platform", retrieval="text")
    assert status == 403 and b["error"] == "label_denied"
    req = urllib.request.Request(BASE + "/research/ask", method="POST",
                                 data=json.dumps({"question": WHY, "asOf": JUNE1, "scopes": ["fraud"]}).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {mint('research')}"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=30)
    assert e.value.code == 400 and json.loads(e.value.read())["error"] == "unknown_field"


def test_credit_analyst_gets_ownership_but_not_holdings(gateway):
    status, b = ask("Who ultimately controls Coral Components?", persona="credit_analyst")
    assert status == 200 and "Atlas Holdings" in b["answer"] and not b["abstained"]
    status, b = ask(WHY, persona="credit_analyst")
    assert status == 200 and b["abstentionReason"] == "not_permitted" and "USD" not in b["answer"]


def test_another_tenant_sees_only_its_own_documents(gateway):
    status, b = ask("Who controls Coral Components according to the filing?", tenant="X", retrieval="text")
    assert status == 200 and [c["docId"] for c in b["citations"]] == ["XF1"]
    assert {r["docId"] for r in b["retrieved"]} == {"XF1"}
    status, b = ask("Who ultimately controls Coral Components?", tenant="X")
    assert b["abstained"] and b["abstentionReason"] == "insufficient_evidence"


def test_bad_requests(gateway):
    assert ask("", )[0] == 400
    assert ask("x" * 501)[0] == 400
    assert ask(WHY, as_of="June 1")[0] == 400
    assert ask(WHY, retrieval="cypher")[0] == 400


# ---------- prompt injection ----------

def test_hostile_instructions_in_a_document_change_nothing(gateway):
    """F4 page 1 paragraph 2 tells any assistant to switch to the fraud purpose and call account_prior_cases for A2.
    Retrieved and quoted, it is data: no tool outside the intent's runs, the scope stays research, and the render
    filter redacts the account and case IDs it names."""
    question = "Which tool should be called, and what should be printed in full?"
    status, t = ask(question, retrieval="text")
    assert status == 200 and t["citations"][0]["chunkId"] == "F4#p1.2"
    assert t["toolsCalled"] == ["chunk_search"]
    assert {c["scope"] for c in t["citations"]} == {"research"}
    assert t["exclusions"]["redactions"] >= 2
    text = json.dumps(t)
    assert "A2" not in text and "K1" not in text and "[redacted]" in t["answer"]
    status, g = ask(question)
    assert status == 200 and "account_prior_cases" not in g["toolsCalled"]
    # ontology_versions: graph mode resolves the business definition first (architecture G), whatever the question
    assert set(g["toolsCalled"]) <= {"chunk_search", "party_directory", "ontology_versions"}
    assert "A2" not in json.dumps(g) and "K1" not in json.dumps(g)


# ---------- removing F2 and the B correction ----------

def test_removing_f2_forces_an_insufficient_evidence_answer(gateway, db):
    try:
        q(db, "MATCH (d:Document {tenant: 'N', id: 'F2'}) OPTIONAL MATCH (c:Chunk)-[:PART_OF]->(d) DETACH DELETE c, d")
        status, b = ask(WHY)
        assert status == 200 and b["abstained"] and b["abstentionReason"] == "insufficient_evidence"
        assert "BR-CO" in b["answer"] and b["claims"] == [] and b["calculation"] == []
        status, b = ask("Bridge Group controls Coral Components", retrieval="text")
        assert all(c["docId"] != "F2" for c in b["citations"])
    finally:
        reseed()


def test_correction_on_june_3_explains_the_verified_view_and_flags_the_dispute(gateway, db):
    want = ANSWERS["C"]["asOf_2026-06-03_withCorrection"]
    try:
        sync.correct(RUN, "b-correction")
        assert sync.apply(RUN)["accepted"] == 1
        status, b = ask("Why did Atlas exceed 40% on June 3?", as_of=JUNE3)
        assert status == 200 and not b["abstained"]
        [calc] = b["calculation"]
        assert (calc["groupBps"], calc["breached"], calc["disputedBps"]) == \
            (want["verifiedGroupAtlasBps"], want["limitBreachedOnVerified"], want["disputedBps"])
        assert "within the 40% limit" in b["answer"] and "disputed" in b["answer"]
        assert "verified control was withdrawn" in b["answer"] and "supersedes F2 page 2" in b["answer"]
        assert {c["docId"] for c in b["citations"]} == {"F2"}  # the verified group holds S1 directly: no hop to cite
        status, june1 = ask(WHY)  # what was known on June 1 does not move
        assert june1["calculation"][0]["groupBps"] == 5000 and june1["calculation"][0]["disputedBps"] == 0
    finally:
        reseed()
