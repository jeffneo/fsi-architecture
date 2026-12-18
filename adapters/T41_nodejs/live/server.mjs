// T41 live check: a minimal Node.js backend for "permitted paths of a selected customer".
// POST /paths {party, scopes, depth, limit} -> {party, depth, limit, paths, truncated}
// Bounds are enforced server-side (depth <= 3, limit <= 50); credentials stay in the process (they are never logged
// or returned). The graph is a synthetic in-memory fixture (graph.json) so the check needs no database.
import { createServer } from "node:http";
import { readFileSync } from "node:fs";

const MAX_DEPTH = 3, MAX_LIMIT = 50;
const graph = JSON.parse(readFileSync(new URL("./graph.json", import.meta.url)));
const secret = process.env.CF_GRAPH_PASSWORD; // server-side only
const scopeOf = Object.fromEntries(graph.nodes.map((n) => [n.id, n.scope]));
const adj = {};
for (const [a, b] of graph.edges) { (adj[a] ??= []).push(b); (adj[b] ??= []).push(a); }

function paths(party, scopes, depth) {
  const visible = (id) => scopeOf[id] === null || scopes.includes(scopeOf[id]);
  const out = [];
  const walk = (p) => {
    if (p.length > 1) out.push([...p]);
    if (p.length - 1 === depth) return;
    for (const n of (adj[p.at(-1)] ?? []).toSorted()) if (!p.includes(n) && visible(n)) walk([...p, n]);
  };
  if (party in scopeOf && visible(party)) walk([party]);
  return out.sort((x, y) => x.join(">").localeCompare(y.join(">")));
}

const server = createServer((req, res) => {
  let body = "";
  req.on("data", (c) => (body += c));
  req.on("end", () => {
    if (req.method !== "POST" || req.url !== "/paths" || !secret) { res.writeHead(404).end(); return; }
    const q = JSON.parse(body || "{}");
    if (!q.party) { res.writeHead(400, { "content-type": "application/json" }).end('{"error":"party required"}'); return; }
    const depth = Math.min(Math.max(1, q.depth ?? 2), MAX_DEPTH);
    const limit = Math.min(Math.max(1, q.limit ?? 20), MAX_LIMIT);
    const all = paths(q.party, q.scopes ?? [], depth);
    const out = { party: q.party, depth, limit, paths: all.slice(0, limit), truncated: all.length > limit };
    res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" }).end(JSON.stringify(out));
  });
});
server.listen(0, "127.0.0.1", () => console.log(JSON.stringify({ port: server.address().port, node: process.version })));
