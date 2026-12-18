"""Architecture E index: embed every chunk of a run with the configured embedder (CF_EMBEDDER, default the offline hashing
embedder) and store the vectors through the chunk_embeddings_set tool. Idempotent: only chunks with no vector, or a
vector from another embedder, are embedded. Runs as the last step of `make seed`; `make rag-index` reruns it, for
example after switching CF_EMBEDDER.

Usage: python -m jobs.e_rag.index --run demo42
"""

from __future__ import annotations

import argparse
import sys
import time

from graph.connection import driver
from graph.tools import run_tool
from services.retrieval.embedders import make_embedder

BATCH = 256


def index(run: str, embedder=None) -> dict:
    embedder = embedder or make_embedder()
    model = embedder.embedding_model_name
    drv, db = driver(write=True)
    done, dims, t0 = 0, None, time.monotonic()
    with drv, drv.session(database=db) as s:
        while True:
            rows = run_tool(s, "chunk_embed_queue", run=run, model=model, limit=BATCH)
            if not rows:
                break
            vecs = [embedder.embed_query(r["text"]) for r in rows]
            dims = len(vecs[0])
            if any(len(v) != dims for v in vecs):
                raise ValueError(f"embedder {model} returned vectors of different lengths")
            n = run_tool(s, "chunk_embeddings_set", run=run, tenants=[r["tenant"] for r in rows],
                         chunkIds=[r["chunkId"] for r in rows], embeddings=[float(x) for v in vecs for x in v],
                         dimensions=dims, model=model)[0]["updated"]
            if n != len(rows):
                raise RuntimeError(f"stored {n} of {len(rows)} vectors")
            done += n
        s.run("CALL db.awaitIndexes(120)").consume()
    return {"run": run, "embedder": model, "embedded": done, "dimensions": dims,
            "seconds": round(time.monotonic() - t0, 2)}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default="demo42")
    a = ap.parse_args(argv)
    rep = index(a.run)
    print(f"E index: run {rep['run']}: {rep['embedded']} chunks embedded with {rep['embedder']} "
          f"in {rep['seconds']} s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
