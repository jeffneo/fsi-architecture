"""Architecture E pieces that need no database: chunking, the neo4j-graphrag splitter, the embedder, entity linking, the
planner's label refusal and the guard on the optional generative explanation."""

import asyncio
import json
from pathlib import Path

import pytest

from seed.chunking import content_hash, paragraphs, sentences
from services.retrieval.answer import about, implied_labels, link
from services.retrieval.embedders import ExternalInferenceRefused, HashingEmbedder, make_embedder
from services.retrieval.llm import guard, make_explainer
from services.retrieval.scope import Context, NotPermitted
from services.retrieval.splitter import ParagraphSplitter

ROOT = Path(__file__).resolve().parents[2]
PARTIES = {"AT": "Atlas Holdings", "BR": "Bridge Group", "CO": "Coral Components", "ZZ": "Zenith Tools"}


def pages():
    for f in ("tiny/documents.jsonl", "e-research/documents.jsonl"):
        for line in (ROOT / "seed/fixtures" / f).read_text().splitlines():
            if line.strip():
                yield json.loads(line)


def test_chunks_are_paragraphs_with_exact_offsets():
    for pg in pages():
        for s, e, text in paragraphs(pg["text"]):
            assert pg["text"][s:e] == text and text == text.strip() and "\n\n" not in text
            for ss, se, st in sentences(text):
                assert text[ss:se] == st
    assert [t for _, _, t in paragraphs("One.\n\n  Two.\n \n\nThree.")] == ["One.", "Two.", "Three."]
    assert [t for _, _, t in sentences("Revenue was USD 4.2 billion. It employs 1,850 people.")] == \
        ["Revenue was USD 4.2 billion.", "It employs 1,850 people."]


def test_graphrag_splitter_cuts_exactly_like_the_seed():
    text = next(p for p in pages() if p["docId"] == "F4")["text"]
    chunks = asyncio.run(ParagraphSplitter().run(text)).chunks
    assert [(c.metadata["offsetStart"], c.metadata["offsetEnd"], c.text) for c in chunks] == paragraphs(text)
    assert [c.metadata["contentHash"] for c in chunks] == [content_hash(t) for _, _, t in paragraphs(text)]


def test_hashing_embedder_is_deterministic_normalised_and_lexical():
    e = HashingEmbedder()
    a, b = e.embed_query("Bridge Group revenue"), e.embed_query("Bridge Group revenue")
    assert a == b and len(a) == 512 and abs(sum(x * x for x in a) - 1) < 1e-9
    dot = sum(x * y for x, y in zip(e.embed_query("revenue of Bridge Group"),
                                    e.embed_query("Bridge Group reported revenue"), strict=True))
    far = sum(x * y for x, y in zip(e.embed_query("revenue of Bridge Group"),
                                    e.embed_query("occupancy rate of hotels"), strict=True))
    assert dot > far
    assert e.embedding_model_name == "hashing:v1:512"


def test_external_inference_is_refused_by_default(monkeypatch):
    monkeypatch.delenv("CF_ALLOW_EXTERNAL_INFERENCE", raising=False)
    with pytest.raises(ExternalInferenceRefused):
        make_embedder("openai")
    monkeypatch.setenv("CF_LLM_PROVIDER", "anthropic")
    with pytest.raises(ExternalInferenceRefused):
        make_explainer()
    monkeypatch.setenv("CF_LLM_PROVIDER", "none")
    assert make_explainer() is None


def test_entity_linking_rejects_the_near_miss():
    assert link("Why did Atlas exceed 40% on June 1?", PARTIES) == ["AT"]
    assert link("What occupancy rate did Atlas Hotels report?", PARTIES) == []
    assert link("How much of FUND1's Atlas exposure comes from Coral Components?", PARTIES) == ["AT", "CO"]
    assert not about("Atlas Hotels Ltd, which is unrelated to Atlas Holdings, reported 71%.", "Atlas Holdings")
    assert about("The chair of Atlas Holdings is Ingrid Solberg.", "Atlas Holdings")


def test_planner_finds_labels_a_question_needs():
    assert implied_labels("How many fraud cases were confirmed on accounts linked to device D9?") == \
        {"Case", "Account", "Device"}
    assert implied_labels("When was K1 confirmed?") == {"Case"}
    assert implied_labels("Why did Atlas exceed 40% on June 1?") == set()


def test_context_refuses_tools_outside_the_persona_and_other_tenants():
    ctx = Context.for_persona("research")
    assert ctx.scopes == ("research",) and "Account" not in ctx.allowed
    with pytest.raises(NotPermitted):
        ctx.run(None, "account_prior_cases", tenant="N", accountId="A2", asOf="2026-06-01T12:00:00Z", limit=5)
    with pytest.raises(NotPermitted):
        ctx.run(None, "party_directory", tenant="X", limit=5)
    assert ctx.calls == []


def test_explanation_guard_keeps_numbers_to_the_claims():
    claims = [{"id": "c1", "text": "FUND1 holds USD 50,000.00 in the Atlas Holdings group: 50%."}]
    assert guard("The Atlas group is 50% of FUND1 [c1].", claims) is None
    assert guard("The Atlas group is 55% of FUND1 [c1].", claims).startswith("numbers not in the claims")
    assert guard("The Atlas group is 50% of FUND1.", claims) == "cites no claim"
