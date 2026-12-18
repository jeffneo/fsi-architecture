"""T14 Apache Tomcat: servlet JSON customerId → relatedAccounts[] for a legacy operations screen (README T14).

Source: the portal's exchanges with the servlet (customerId, HTTP status, the servlet's JSON body: relatedAccounts[]
and its driver-session accounting for the request) plus Tomcat's catalina log for the context, where Tomcat reports
redeploys and the threads a web application started and failed to stop (a driver pool not closed on undeploy).
Normalized: one record per (customer, related account): customerId, accountId, relation, openCases. Duplicate rows a
servlet returns are reported, not repeated.
Effect: operational only (the related-account facts are core Party/Account data that the graph already holds).
Outcome: customers answered and not found, related accounts, requests whose driver sessions were not all closed
(README: "close sessions per request"), redeploys and the threads still running after them ("release the pool on
redeploy").

Live (service): Tomcat 11.0.30 on JRE 21 serves live/webapp/ops/related.jsp, a stand-in for the legacy servlet that
answers from synthetic data files (it does not use a Neo4j driver). The check calls it for each happy customer,
triggers a context reload (touching WEB-INF/web.xml) and reads Tomcat's catalina log; the adapter on those answers
and that log must give expected/happy.json.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
LEAK = re.compile(r"The web application \[(?P<app>[^\]]*)\] appears to have started a thread named "
                  r"\[(?P<thread>[^\]]+)\] but has failed to stop it")
RELOAD = re.compile(r"Reloading Context with name \[(?P<ctx>[^\]]+)\] has started|Undeploying context \[(?P<u>[^\]]+)\]")


def exchange(raw: bytes, case: str) -> Exchange:
    doc = json.loads(raw)
    rows, dupes, not_found, open_sessions, answered = {}, [], [], [], 0
    for r in doc["responses"]:
        body = r["body"]
        if r["status"] == 404:
            not_found.append(r["customerId"])
            continue
        if r["status"] != 200:
            continue
        answered += 1
        for a in body["relatedAccounts"]:
            key = (body["customerId"], a["accountId"], a["relation"])
            if key in rows:
                dupes.append(f"{key[0]}->{key[1]}")
                continue
            rows[key] = {"customerId": body["customerId"], "accountId": a["accountId"], "relation": a["relation"],
                         "openCases": a["openCases"]}
        s = body.get("driverSessions") or {}
        if s.get("opened", 0) != s.get("closed", 0):
            open_sessions.append({"customerId": body["customerId"], "opened": s.get("opened"),
                                  "closed": s.get("closed")})
    log = doc.get("catalinaLog", "")
    ctx = doc["app"]
    reloads = sum(1 for m in RELOAD.finditer(log) if (m.group("ctx") or m.group("u")) == ctx)
    leaks = sorted({m.group("thread") for m in LEAK.finditer(log) if m.group("app") == ctx.lstrip("/")})
    outcome = {"app": ctx, "requests": len(doc["responses"]), "answered": answered, "notFound": sorted(not_found),
               "relatedAccounts": len(rows), "duplicateRows": sorted(dupes),
               "sessionsLeftOpen": sorted(open_sessions, key=lambda s: s["customerId"]),
               "redeploys": reloads, "threadsLeftAfterRedeploy": leaks,
               "poolReleasedOnRedeploy": None if reloads == 0 else not leaks}
    return Exchange(normalized=[rows[k] for k in sorted(rows)], effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    fixture = json.loads((HERE / "fixtures/happy.servlet.json").read_text())
    port = env.port("tomcat", 8080)
    responses = []
    for r in fixture["responses"]:
        status, body = env.http("GET", f"http://127.0.0.1:{port}{fixture['app']}/related.jsp?customerId="
                                       f"{r['customerId']}")
        responses.append({"customerId": r["customerId"], "status": status, "body": json.loads(body)})
    env.exec("tomcat", "sh", "-c", "sleep 1 && touch webapps/ops/WEB-INF/web.xml")

    def reloaded():
        log = env.exec("tomcat", "sh", "-c", "cat logs/catalina.*.log")
        return log if f"Reloading Context with name [{fixture['app']}] is completed" in log else None

    log = env.wait_for(reloaded, 60, every=2)
    version = re.search(r"Server number:\s+(\d+\.\d+\.\d+)", env.exec("tomcat", "catalina.sh", "version")).group(1)
    doc = {"app": fixture["app"], "responses": responses, "catalinaLog": log}
    return LiveResult(version=version, exchange=exchange(json.dumps(doc).encode(), "happy"),
                      detail={"reload": "touch WEB-INF/web.xml", "logLines": len(log.splitlines())})


CONTRACT = Contract(
    id="T14",
    source_format="Servlet JSON (customerId → relatedAccounts[], driverSessions) per request, plus Tomcat's "
                  "catalina log (JULI) for the context",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.servlet.json",
                "Three customers answered by the servlet (three related accounts, one customer with none), every "
                "request closes the driver session it opened, and a redeploy of /ops leaves no thread behind."),
           Case("edge", "fixtures/edge.servlet.json",
                "README acceptance (close sessions per request; release the pool on redeploy): one request opened "
                "two driver sessions and closed one, the servlet returned a duplicate related-account row, an "
                "unknown customer gets 404, and after the redeploy Tomcat reports two neo4j-driver I/O threads the "
                "application failed to stop. The live check's stand-in servlet does not use a Neo4j driver, so a "
                "real pool's release is shown only by this fixture.")],
    exchange=exchange,
    live=Live(kind="service", version="11.0.30", check=live_check, compose="live/compose.yml", compare="exact",
              note="tomcat:11.0.30-jre21-temurin-noble, heap capped at 256 MiB, serving the stand-in JSP; context "
                   "reload and catalina log read back"),
    activation="Log the servlet's per-request driver-session counts in its JSON (or a response header) and ship "
               "Tomcat's catalina log for the context with the portal's request log; close the driver in a "
               "ServletContextListener's contextDestroyed so redeploys release the pool.",
    upstream="Apache Tomcat 11.0.30 (Jakarta Servlet 6.1)",
    license="Apache-2.0",
)
