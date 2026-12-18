"""Architecture E retrieval service (T69): HTTP behind the gateway, never called by clients directly.

POST /ask   {"context": {...}, "question": str, "asOf": str, "retrieval": "graph"|"text", "definition": "cf-control@2"?}
            context (tenant, persona, scopes, allowedLabels) is built by the gateway from the authenticated token and
            the access matrix. The request must carry X-CF-Internal-Token (RETRIEVAL_SHARED_SECRET); the service has no
            published port in deploy/docker-compose.yml, so only the gateway on the compose network can reach it.
GET  /health embedder identity, answer mode, ontology version.

Usage: python -m services.retrieval.server [--port 8091]
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from graph.connection import driver
from graph.ontology import Ontology
from services.definitions import DefinitionError
from services.retrieval.answer import ask
from services.retrieval.embedders import make_embedder
from services.retrieval.llm import make_explainer
from services.retrieval.scope import Context

MAX_BODY = 16_384


class Service:
    def __init__(self):
        self.secret = os.environ.get("RETRIEVAL_SHARED_SECRET", "")
        if len(self.secret) < 32:
            raise RuntimeError("RETRIEVAL_SHARED_SECRET must be set (make env)")
        self.driver, self.db = driver()
        self.embedder = make_embedder()
        self.explainer = make_explainer()
        self.version = Ontology.load().validate().doc["version"]

    def health(self) -> dict:
        return {"status": "ok", "embedder": self.embedder.embedding_model_name, "ontologyVersion": self.version,
                "answerMode": "extractive-offline" if self.explainer is None else "extractive-offline+explanation"}

    def ask(self, body: dict) -> dict:
        c = body["context"]
        ctx = Context(tenant=c["tenant"], persona=c["persona"], scopes=tuple(c["scopes"]),
                      allowed=frozenset(c["allowedLabels"]))
        with self.driver.session(database=self.db) as s:
            return ask(s, self.driver, self.db, ctx, body["question"], body["asOf"], body.get("retrieval", "graph"),
                       embedder=self.embedder, explainer=self.explainer, definition=body.get("definition"))


def handler(svc: Service):
    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, obj: dict):
            data = json.dumps(obj, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send(200, svc.health()) if self.path == "/health" else self._send(404, {"error": "not_found"})

        def do_POST(self):
            if self.path != "/ask":
                return self._send(404, {"error": "not_found"})
            if not hmac.compare_digest(self.headers.get("X-CF-Internal-Token", ""), svc.secret):
                return self._send(401, {"error": "unauthenticated"})
            n = int(self.headers.get("Content-Length", "0"))
            if n > MAX_BODY:
                return self._send(413, {"error": "too_large"})
            try:
                body = json.loads(self.rfile.read(n))
                return self._send(200, svc.ask(body))
            except DefinitionError as e:
                return self._send(404 if e.code == "unknown_definition" else 400, {"error": e.code, "message": str(e)})
            except (KeyError, ValueError, TypeError) as e:
                return self._send(400, {"error": "bad_request", "message": str(e)})

        def log_message(self, fmt, *args):  # one line per request, no bodies (questions may be sensitive)
            sys.stderr.write(f"retrieval {self.command} {self.path} {args[1] if len(args) > 1 else ''}\n")

    return H


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8091)
    a = ap.parse_args(argv)
    svc = Service()
    print(f"retrieval: {svc.health()}", flush=True)
    ThreadingHTTPServer((a.host, a.port), handler(svc)).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
