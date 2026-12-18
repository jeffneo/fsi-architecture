"""T13 Jenkins: JUnit XML test, build, failedPath from the release gate's regression run (README T13).

Source: the JUnit XML the golden-path regression job writes (one testsuite per suite, the build id as a testsuite
property, each test's query budget in its name as [budget=<n>ms]), or the same report as Jenkins' JUnit plugin returns
it (`/job/<job>/<n>/testReport/api/json`, wrapped with the build id).
Normalized: one record per test case: build, suite, test, status, duration, budget, the missing graph path a failure
names, and the failure message.
Effect: operational only (a release gate verdict). Outcome: the verdict (promote or block), missing expected edges,
query budget regressions (a passing test slower than its budget still blocks: README "fail on missing expected edges
or query budget regressions"), and historical case outcomes the release changed ("which releases changed historical
case outcomes?").

Live (service): Jenkins 2.580.3 LTS (JDK 21) with the JUnit plugin; an init script creates a freestyle job that
publishes the happy fixture as its test report and runs build #1; the adapter runs on Jenkins' testReport JSON and must
equal expected/happy.json.
"""

from __future__ import annotations

import base64
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
BUDGET = re.compile(r"\[budget=(\d+)ms\]")
EDGE = re.compile(r"missing expected edge (\(.*\))")
JENKINS_STATUS = {"PASSED": "passed", "FIXED": "passed", "FAILED": "failed", "REGRESSION": "failed",
                  "SKIPPED": "skipped"}
HISTORICAL = "historical-cases"


def _record(build, suite, name, status, seconds, message):
    m = BUDGET.search(name)
    path = EDGE.search(message or "")
    return {"build": build, "suite": suite, "test": name, "status": status, "durationMs": round(seconds * 1000),
            "budgetMs": int(m.group(1)) if m else None, "failedPath": path.group(1) if path else None,
            "message": (message or "").splitlines()[0] if message else None}


def parse(raw: bytes) -> list[dict]:
    text = raw.decode()
    out = []
    if text.lstrip().startswith("<"):
        root = ET.fromstring(raw)
        for s in root.iter("testsuite"):
            build = next((p.get("value") for p in s.iter("property") if p.get("name") == "build"), None)
            for c in s.iter("testcase"):
                f = c.find("failure") if c.find("failure") is not None else c.find("error")
                status = "failed" if f is not None else "skipped" if c.find("skipped") is not None else "passed"
                out.append(_record(build, s.get("name"), c.get("name"), status, float(c.get("time", 0)),
                                   f.get("message") if f is not None else None))
    else:
        doc = json.loads(text)
        for s in doc["testReport"]["suites"]:
            for c in s["cases"]:
                out.append(_record(doc["build"], s["name"], c["name"], JENKINS_STATUS[c["status"]],
                                   float(c["duration"]), c.get("errorDetails")))
    return sorted(out, key=lambda r: (r["suite"], r["test"]))


def exchange(raw: bytes, case: str) -> Exchange:
    rows = parse(raw)
    missing = [{"test": r["test"], "path": r["failedPath"]} for r in rows if r["failedPath"]]
    slow = [{"test": r["test"], "durationMs": r["durationMs"], "budgetMs": r["budgetMs"]} for r in rows
            if r["status"] == "passed" and r["budgetMs"] is not None and r["durationMs"] > r["budgetMs"]]
    changed = [r["message"] for r in rows if r["suite"] == HISTORICAL and r["status"] == "failed"]
    failed = [r["test"] for r in rows if r["status"] == "failed"]
    outcome = {"builds": sorted({r["build"] for r in rows if r["build"]}), "tests": len(rows),
               "passed": sum(r["status"] == "passed" for r in rows), "failed": len(failed),
               "skipped": sum(r["status"] == "skipped" for r in rows), "missingEdges": missing,
               "budgetRegressions": slow, "changedCaseOutcomes": changed,
               "verdict": "block" if failed or slow else "promote"}
    return Exchange(normalized=rows, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    port = env.port("jenkins", 8080)
    auth = {"Authorization": "Basic " + base64.b64encode(b"t13-admin:t13-dummy-not-secret").decode()}
    base = f"http://127.0.0.1:{port}/job/graph-release/1"

    def report():
        status, body = env.http("GET", f"{base}/testReport/api/json", headers=auth)
        return body if status == 200 else None
    body = env.wait_for(report, 300, every=5)
    _, build = env.http("GET", f"{base}/api/json", headers=auth)
    number = json.loads(build)["number"]
    doc = {"build": f"graph-release#{number}", "testReport": json.loads(body)}
    status, _ = env.http("GET", f"http://127.0.0.1:{port}/api/json", headers=auth)
    version = env.exec("jenkins", "sh", "-c",
                       "unzip -p /usr/share/jenkins/jenkins.war META-INF/MANIFEST.MF | grep Jenkins-Version").split(
        ":")[1].strip()
    return LiveResult(version=version, exchange=exchange(json.dumps(doc).encode(), "happy"),
                      detail={"build": doc["build"], "api": status})


CONTRACT = Contract(
    id="T13",
    source_format="JUnit XML (testsuites/testsuite/testcase with failure, skipped, properties), or Jenkins JUnit "
                  "plugin testReport JSON",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.junit.xml",
                "Build graph-release#1: the three golden-path checks and two historical case outcomes pass within "
                "their query budgets: promote."),
           Case("edge", "fixtures/edge.junit.xml",
                "README acceptance (fail on missing expected edges or query budget regressions): ring T13-R1 is "
                "missing its Account T13-A1 → Payment T13-P9 SENT edge, the mule-chain query passes but takes 731 ms "
                "against a 250 ms budget, case T13-C7's historical outcome changed from ring to no-ring, and one "
                "skipped case does not count as passing: block.")],
    exchange=exchange,
    live=Live(kind="service", version="2.580.3", check=live_check, compose="live/compose.yml", compare="exact",
              note="jenkins/jenkins:2.580.3-lts-jdk21 (heap 512 MiB) with junit plugin 1458.1460.vd53b_087eeb_2c; init.groovy.d creates "
                   "and runs a freestyle job that publishes the happy fixture"),
    activation="In the promotion pipeline, after the disposable Neo4j instance runs the constraint migrations and "
               "golden-path queries, publish the JUnit XML with `junit` and fetch "
               "/job/<job>/<n>/testReport/api/json (or the XML artifact) for the adapter; name each test with its "
               "[budget=<n>ms] and record the build id as a testsuite property.",
    upstream="Jenkins 2.580.3 LTS; JUnit plugin; JUnit XML (Ant/Surefire schema)",
    license="MIT",
)
