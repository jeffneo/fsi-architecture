"""Configurable embedders for architecture E, all behind the neo4j-graphrag Embedder interface.

CF_EMBEDDER selects the provider (default hashing):
  hashing               offline, deterministic feature hashing (no model download, no network). The default.
  sentence-transformers local model through neo4j-graphrag's SentenceTransformerEmbeddings (CF_EMBED_MODEL);
                        needs the sentence-transformers package and a model already on disk.
  ollama                local Ollama server through neo4j-graphrag's OllamaEmbeddings (CF_EMBED_MODEL).
  openai                external endpoint through neo4j-graphrag's OpenAIEmbeddings. Refused unless
                        CF_ALLOW_EXTERNAL_INFERENCE=true, because chunk text would leave the machine.

Every embedder has an identity "provider:model:dimensions", stored on each chunk (embeddingModel) and used as a filter
inside the vector index lookup, so vectors from two embedders are never compared.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import os
import re

from neo4j_graphrag.embeddings.base import Embedder

EXTERNAL = {"openai"}
_WORD = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*")


def stem(word: str) -> str:
    """Crude suffix stripping, shared with the extractive planner so a question and a passage meet on the same form."""
    for suf in ("ing", "ed", "es", "s", "e"):
        if word.endswith(suf) and len(word) - len(suf) >= 3:
            return word[: -len(suf)]
    return word


def tokens(text: str) -> list[str]:
    return [stem(w) for w in _WORD.findall(text.lower())]


class HashingEmbedder(Embedder):
    """Signed feature hashing of word stems and adjacent stem pairs into a fixed-size, L2-normalised vector.

    Lexical, not semantic: it finds passages that share words with the question. That is the honest offline baseline
    for text retrieval, and it is deterministic, so golden tests can pin retrieval results."""

    def __init__(self, dimensions: int = 512):
        super().__init__()
        self.dimensions = dimensions

    @property
    def embedding_model_name(self) -> str:
        return f"hashing:v1:{self.dimensions}"

    def _add(self, vec: list[float], feature: str, weight: float) -> None:
        h = hashlib.sha256(feature.encode()).digest()
        i = int.from_bytes(h[:4], "big") % self.dimensions
        vec[i] += weight if h[4] & 1 else -weight

    def embed_query(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        toks = tokens(text)
        for t in toks:
            self._add(vec, "w:" + t, 1.0)
        for a, b in itertools.pairwise(toks):
            self._add(vec, f"b:{a}_{b}", 0.5)
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]


class _Named(Embedder):
    """Wraps a neo4j-graphrag embedder with the identity stored on chunks."""

    def __init__(self, inner: Embedder, identity: str):
        super().__init__()
        self.inner, self.identity = inner, identity

    @property
    def embedding_model_name(self) -> str:
        return self.identity

    def embed_query(self, text: str) -> list[float]:
        return self.inner.embed_query(text)


class ExternalInferenceRefused(RuntimeError):
    pass


def make_embedder(provider: str | None = None, model: str | None = None) -> Embedder:
    provider = provider or os.environ.get("CF_EMBEDDER", "hashing")
    model = model or os.environ.get("CF_EMBED_MODEL", "")
    if provider in EXTERNAL and os.environ.get("CF_ALLOW_EXTERNAL_INFERENCE", "").lower() != "true":
        raise ExternalInferenceRefused(
            f"embedder {provider!r} sends chunk text to an external endpoint; set CF_ALLOW_EXTERNAL_INFERENCE=true "
            "only for approved endpoints and synthetic or approved data")
    if provider == "hashing":
        return HashingEmbedder(int(model) if model else 512)
    if provider == "sentence-transformers":
        from neo4j_graphrag.embeddings import SentenceTransformerEmbeddings

        name = model or "all-MiniLM-L6-v2"
        inner = SentenceTransformerEmbeddings(model=name)
    elif provider == "ollama":
        from neo4j_graphrag.embeddings import OllamaEmbeddings

        name = model or "nomic-embed-text"
        inner = OllamaEmbeddings(model=name)
    elif provider == "openai":
        from neo4j_graphrag.embeddings import OpenAIEmbeddings

        name = model or "text-embedding-3-small"
        inner = OpenAIEmbeddings(model=name)
    else:
        raise ValueError(f"CF_EMBEDDER {provider!r}: choose hashing, sentence-transformers, ollama or openai")
    dims = len(inner.embed_query("dimension probe"))
    return _Named(inner, f"{provider}:{name}:{dims}")
