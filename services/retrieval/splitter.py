"""seed.chunking as a neo4j-graphrag TextSplitter, so a GraphRAG ingestion pipeline cuts pages exactly as the seed does
(same paragraphs, same offsets, same hashes)."""

from __future__ import annotations

from collections.abc import Iterator

from neo4j_graphrag.components.text_splitters.base import TextSplitter
from neo4j_graphrag.components.types import TextChunk

from seed.chunking import content_hash, paragraphs


class ParagraphSplitter(TextSplitter):
    def iter_chunks(self, text: str) -> Iterator[TextChunk]:
        for i, (start, end, para) in enumerate(paragraphs(text)):
            yield TextChunk(text=para, index=i, uid=f"p{i + 1}:{content_hash(para)[:16]}",
                            metadata={"offsetStart": start, "offsetEnd": end, "contentHash": content_hash(para)})
