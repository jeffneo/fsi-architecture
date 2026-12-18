"""Paragraph chunking with exact offsets (architecture E). Pure and dependency-free, so the seed generator and the retrieval
service (services/retrieval/splitter.py wraps it as a neo4j-graphrag TextSplitter) cut text identically.

A page's text is split on blank lines. Each chunk is one paragraph of one page: offsets index into the page text
(end exclusive), so page_text[start:end] == chunk text, and the content hash is SHA-256 of that text. Chunk IDs are
<docId>#p<page>.<paragraph>, both from 1.
"""

from __future__ import annotations

import hashlib
import re

_BREAK = re.compile(r"\n[ \t]*\n+")


def paragraphs(page_text: str) -> list[tuple[int, int, str]]:
    """(start, end, text) for each non-blank paragraph, leading and trailing whitespace excluded."""
    out, pos = [], 0
    for m in [*_BREAK.finditer(page_text), None]:
        end = m.start() if m else len(page_text)
        seg = page_text[pos:end]
        if seg.strip():
            lead = len(seg) - len(seg.lstrip())
            s, e = pos + lead, pos + len(seg.rstrip())
            out.append((s, e, page_text[s:e]))
        if m:
            pos = m.end()
    return out


def chunk_id(doc_id: str, page: int, paragraph: int) -> str:
    return f"{doc_id}#p{page}.{paragraph}"


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def sentences(text: str) -> list[tuple[int, int, str]]:
    """(start, end, text) of each sentence in a chunk, for exact source spans. A sentence ends at . ! or ? followed
    by whitespace and an upper-case letter or the end; decimals (4.2) and thousands (1,850) stay whole."""
    out, start = [], 0
    for m in re.finditer(r"[.!?](?=\s+[A-Z]|\s*$)", text):
        seg = text[start:m.end()]
        lead = len(seg) - len(seg.lstrip())
        out.append((start + lead, m.end(), text[start + lead:m.end()]))
        start = m.end()
    if text[start:].strip():
        seg = text[start:]
        lead = len(seg) - len(seg.lstrip())
        out.append((start + lead, len(text.rstrip()), text[start + lead:].rstrip()))
    return out


def mentions(text: str, parties: dict[str, str]) -> list[str]:
    """Party IDs whose registered name appears in the text as whole words (exact, case-sensitive)."""
    return sorted(pid for pid, name in parties.items() if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text))
