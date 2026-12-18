"""A neo4j-graphrag Retriever that only runs the ontology's chunk_search tool.

The package's stock VectorRetriever builds its own Cypher; the README allows the retrieval service only canonical tools,
so this subclass keeps the package's interface (search() -> RetrieverResult, usable by GraphRAG) and delegates the
query to the tool. The access filter (tenant, document scopes, publication cutoff, embedder identity) sits inside the
vector index lookup (Cypher 25 SEARCH ... WHERE), so an unauthorised chunk is never a candidate, not merely dropped
from the top k.
"""

from __future__ import annotations

from typing import Any

from neo4j_graphrag.embeddings.base import Embedder
from neo4j_graphrag.retrievers.base import Retriever
from neo4j_graphrag.types import RawSearchResult, RetrieverResultItem

from services.retrieval.scope import Context


class _Row(dict):
    """A tool row that RawSearchResult accepts in place of a neo4j.Record (both are mappings)."""


class ToolVectorRetriever(Retriever):
    VERIFY_NEO4J_VERSION = False  # the tool pins Cypher 25 and the index; graph.doctor checks the server version

    def __init__(self, driver, database: str, session, ctx: Context, embedder: Embedder):
        super().__init__(driver, database)
        self.session, self.ctx, self.embedder = session, ctx, embedder

    def get_search_results(self, query_text: str, as_of: str, top_k: int = 8, **_: Any) -> RawSearchResult:
        vec = self.embedder.embed_query(query_text)
        rows = self.ctx.run(self.session, "chunk_search", tenant=self.ctx.tenant, scopes=list(self.ctx.scopes),
                            asOf=as_of, embedding=vec, model=self.embedder.embedding_model_name, k=top_k)
        return RawSearchResult.model_construct(records=[_Row(r) for r in rows],
                                               metadata={"embedder": self.embedder.embedding_model_name})

    def default_record_formatter(self, record) -> RetrieverResultItem:
        meta = {k: v for k, v in record.items() if k != "text"}
        return RetrieverResultItem(content=record["text"], metadata=meta)
