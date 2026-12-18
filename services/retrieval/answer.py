"""Architecture E answers: text retrieval alone (the baseline) and retrieval plus authorized graph paths plus the deterministic
architecture C calculation (the graph mode).

Offline extractive mode (the default, labelled answerMode "extractive-offline"): every sentence of an answer is either
a verbatim quote of an authorized source span or a fixed template filled with values from a canonical tool or the C
job. Nothing is generated, so nothing can be invented, and retrieved text is never interpreted: it is data, not
instructions. Which tools run depends only on the question's intent and the caller's context, never on retrieved
text (toolsCalled records them). An optional generative explanation (services/retrieval/llm.py) may restate the claims;
it never replaces them and never calculates.

Authorization happens three times: the planner refuses a question that needs a label the persona may not read, before
anything is retrieved; the vector index lookup itself filters tenant, document scope and cutoff; and the gateway
re-checks every cited document and redacts denied identifiers before rendering.

Definitions (architecture G): control and group answers depend on the business definition of control. The caller may name a
loaded definition; otherwise the one approved as of asOf applies. The response's definition field and the answer text
both say which one was used, and templates describe the rule that definition applies, never a different one.

Abstention reasons: not_permitted (the question needs data the persona may not read), insufficient_evidence (no
authorized passage or graph fact answers it, or a hop the answer depends on has no citable source).
"""

from __future__ import annotations

import re
import time

from seed.chunking import sentences
from services import definitions
from services.exposure.exposure import ExposureError, exposure
from services.retrieval.embedders import tokens
from services.retrieval.retriever import ToolVectorRetriever
from services.retrieval.scope import Context, NotPermitted, contract

TOP_K = 8
MAX_PARTIES = 1000
MAX_PORTFOLIOS = 20

def rule_phrase(d: dict) -> str:
    """How a definition decides control on one hop, for answer templates."""
    if d["controlRule"] == "verified_control_each_hop":
        return "with verified control on every hop"
    return f"with a stake above {pct(d['thresholdBps'])} on every hop"


def definition_line(d: dict) -> str:
    return (f"Definition used: {d['definitionId']} (version {d['version']}, {d['status']}): {d['summary']}.")

# A question that names objects of these labels needs data of that label, whatever else it asks.
LABEL_TERMS = {
    "Case": r"\b(cases?|fraud)\b",
    "Account": r"\baccounts?\b",
    "Device": r"\bdevices?\b",
    "Payment": r"\b(payments?|transfers?)\b",
    "AlertCandidate": r"\balerts?\b",
}
_STOPWORDS = ("what who whom where when why how which did does do is are was were be been the a an of in on for to "
              "and or by its it s much many any has have had from with this that these those me show tell about "
              "report reported reports say said says state stated please give list")
STOP = set(tokens(_STOPWORDS))
_EXPOSURE = re.compile(r"\b(exceed\w*|exposure|breach\w*|limit|positions?|concentration)\b", re.IGNORECASE)
_CONTROL = re.compile(r"^(who\b.*\bcontrols?\b|does\b.*\bcontrol\b|what\b.*\b(stake|interest)\b|why\b.*\b(counted|"
                      r"controls?|controlled)\b)", re.IGNORECASE)
_DOCS = re.compile(r"\b(which|what) (documents?|sources?|filings?)\b", re.IGNORECASE)


def money(minor: int, currency: str) -> str:
    return f"{currency} {minor / 100:,.2f}"


def pct(bps: int) -> str:
    return f"{bps // 100}%" if bps % 100 == 0 else f"{bps / 100:.2f}%"


def implied_labels(question: str) -> set[str]:
    out = {lab for lab, pat in LABEL_TERMS.items() if re.search(pat, question, re.IGNORECASE)}
    for lab, pats in contract().get("redactions", {}).items():
        if any(re.search(p, question) for p in pats):
            out.add(lab)
    return out


# ---------- entity linking ----------
def link(question: str, parties: dict[str, str]) -> list[str]:
    """Parties named in the question, in order. A registered name matches anywhere (case-insensitive). Its first word
    alone ("Atlas") matches only when it is not followed by a different capitalised word ("Atlas Hotels" is a near
    miss, not Atlas Holdings) and no other party shares that first word."""
    firsts: dict[str, int] = {}
    for name in parties.values():
        firsts[name.split()[0]] = firsts.get(name.split()[0], 0) + 1
    found = []
    for pid, name in parties.items():
        m = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", question, re.IGNORECASE)
        if m:
            found.append((m.start(), pid))
            continue
        words = name.split()
        if len(words) < 2 or firsts[words[0]] > 1:
            continue
        for m in re.finditer(rf"(?<!\w){re.escape(words[0])}(?!\w)", question):
            nxt = re.match(r"\s+([A-Z][A-Za-z]*)", question[m.end():])
            if nxt is None or nxt.group(1) == words[1]:
                found.append((m.start(), pid))
                break
    return [pid for _, pid in sorted(found)]


def about(sentence: str, name: str) -> bool:
    """The sentence names the party, and its first use of the party's first word is the registered name."""
    if not re.search(rf"(?<!\w){re.escape(name)}(?!\w)", sentence):
        return False
    first = re.search(rf"(?<!\w){re.escape(name.split()[0])}(?!\w)", sentence)
    return sentence[first.start():].startswith(name)


# ---------- evidence ----------
def span(chunk: dict, s: int, e: int, text: str) -> dict:
    """A source span with offsets into the page text (chunk offsets + sentence offsets)."""
    return {"type": "span", "docId": chunk["docId"], "page": chunk["page"], "paragraph": chunk["paragraph"],
            "chunkId": chunk["chunkId"], "offsetStart": chunk["offsetStart"] + s,
            "offsetEnd": chunk["offsetStart"] + e, "quote": text, "contentHash": chunk["contentHash"],
            "scope": chunk["scope"], "published": chunk["published"]}


def record(label: str, ident: str) -> dict:
    return {"type": "record", "label": label, "id": ident}


class Abstain(Exception):
    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason, self.detail = reason, detail


class Answer:
    def __init__(self, definition: dict | None = None):
        self.definition = definition
        self.uses_definition = False
        self.lines: list[str] = []
        self.claims: list[dict] = []
        self.paths: list[dict] = []
        self.calculation: list[dict] = []
        self.evidence: set[str] = set()

    def claim(self, text: str, kind: str, support: list[dict], **values) -> str:
        cid = f"c{len(self.claims) + 1}"
        self.claims.append({"id": cid, "text": text, "kind": kind, "values": values, "support": support})
        for s in support:
            self.evidence.add(f"doc:{s['docId']}" if s["type"] == "span" else f"{s['label'].lower()}:{s['id']}")
        self.lines.append(text)
        return cid


# ---------- hops: assertion support ----------
def hop_evidence(ctx: Context, session, hop_ids: list[str], as_of: str, names: dict[str, str]) -> dict[str, dict]:
    """Per hop: current version, the passage supporting it (or, for a withdrawn verification, the superseded one)."""
    if not hop_ids:
        return {}
    rows = ctx.run(session, "assertion_support", tenant=ctx.tenant, hopIds=sorted(set(hop_ids)), asOf=as_of,
                   scopes=list(ctx.scopes))
    out = {}
    for r in rows:
        cur = r["versions"][0]
        src = next((v for v in r["versions"] if [c for c in v["chunks"] if c]), None)
        spans = []
        if src is not None:
            for c in (c for c in src["chunks"] if c):
                hit = [x for x in sentences(c["text"]) if names[r["ownerId"]] in x[2] and names[r["ownedId"]] in x[2]]
                s, e, text = hit[0] if hit else (0, len(c["text"]), c["text"])
                spans.append(span(c, s, e, text))
        out[r["hopId"]] = {**r, "current": cur, "spans": spans,
                           "sourceIsCurrent": src is not None and src["version"] == cur["version"]}
    return out


def require_cited(hops: dict[str, dict], hop_ids, why: str) -> None:
    for h in hop_ids:
        if h not in hops or not hops[h]["spans"]:
            raise Abstain("insufficient_evidence", f"{why} depends on ownership link {h}, but no source passage you "
                                                   f"may read supports it.")


def hop_text(h: dict, names: dict[str, str]) -> str:
    cur = h["current"]
    s = h["spans"][0]
    if cur["verifiedControl"]:
        return (f"{names[h['ownerId']]} holds {pct(cur['stakeBps'])} of {names[h['ownedId']]} with verified control "
                f"({s['docId']} page {s['page']}).")
    return (f"{names[h['ownerId']]} holds {pct(cur['stakeBps'])} of {names[h['ownedId']]}, but verified control was "
            f"withdrawn by version {cur['version']} observed {cur['observedAt'][:10]}, which supersedes "
            f"{s['docId']} page {s['page']}.")


# ---------- graph mode handlers ----------
def exposure_answer(ctx, session, question, as_of, linked, names, a: Answer) -> None:
    for t in ("exposure_snapshot", "position_group_assignments"):
        if not ctx.readable(t):
            raise NotPermitted(f"persona {ctx.persona} may not read the holdings behind {t}")
    pfs = [r["portfolioId"] for r in ctx.run(session, "portfolios_as_of", tenant=ctx.tenant, asOf=as_of,
                                                limit=MAX_PORTFOLIOS)]
    named = [p for p in pfs if re.search(rf"(?<!\w){re.escape(p)}(?!\w)", question)]
    if not pfs:
        raise Abstain("insufficient_evidence", f"no valued holdings snapshot was published by {as_of}.")
    done = False
    for pf in named or pfs:
        ctx.calls += ["exposure_snapshot", "position_group_assignments"]
        try:
            e = exposure(session, ctx.tenant, pf, as_of, definition=a.definition["definitionId"])
            a.uses_definition = True
        except ExposureError as err:
            raise Abstain("insufficient_evidence", str(err)) from None
        groups = {g["groupId"]: g for g in e["groups"]}
        disputed = {d["groupId"]: d for d in e["disputed"]}
        if linked:
            heads = [p for p in linked if p in groups or p in disputed]
            if not heads:
                heads = [g["groupId"] for g in e["groups"] if any(p in g["members"] for p in linked)][:1]
            targets = heads[:1]
        else:
            targets = e["breaches"]
            a.lines.append(f"As of {as_of}, {pf} breaches the {pct(e['limitBps'])} limit for "
                           f"{len(targets)} group{'s' if len(targets) != 1 else ''}." if targets else
                           f"As of {as_of}, no group in {pf} exceeds the {pct(e['limitBps'])} limit.")
            done = True
        for gid in targets:
            explain_group(ctx, session, e, gid, groups.get(gid), disputed.get(gid), names, as_of, a)
            done = True
    if not done:
        raise Abstain("insufficient_evidence", "no portfolio you may read holds a position in that group.")


def explain_group(ctx, session, e, gid, g, d, names, as_of, a: Answer) -> None:
    pos = {p["positionId"]: p for p in e["positions"]}
    cur, total, limit = e["currency"], e["totalMinor"], e["limitBps"]
    snap = e["snapshot"]
    rows = [pos[p] for p in (g["positionIds"] if g else [])]
    hop_ids = [h for r in rows for hops in r["groupHopIds"] for h in hops]
    hop_ids += list(d["hopIds"]) if d else []
    hops = hop_evidence(ctx, session, hop_ids, as_of, names)
    require_cited(hops, hop_ids, f"The {names.get(gid, gid)} group in {e['portfolioId']}")
    gname = names.get(gid, gid)
    value = g["valueMinor"] if g else 0
    gbps = g["bps"] if g else 0
    direct = sum(r["valueMinor"] for r in rows if r["issuerId"] == gid)
    controlled = value - direct
    breached = bool(g and g["breached"])
    a.claim(f"As of {as_of}, {e['portfolioId']} (snapshot {snap['snapshotId']}, published {snap['publishedAt'][:10]}) "
            f"holds {money(value, cur)} in the {gname} group out of {money(total, cur)}: {pct(gbps)}, "
            f"{'above' if breached else 'within'} the {pct(limit)} limit.", "exposure",
            [record("Snapshot", snap["snapshotId"])] + [record("Position", r["positionId"]) for r in rows],
            portfolioId=e["portfolioId"], groupId=gid, groupMinor=value, groupBps=gbps, totalMinor=total,
            limitBps=limit, breached=breached)
    for r in rows:
        rb = (2 * r["valueMinor"] * 10000 + total) // (2 * total)
        if r["issuerId"] == gid:
            a.claim(f"{r['positionId']}: {r['securityId']} issued by {gname} directly, {money(r['valueMinor'], cur)} "
                    f"({pct(rb)}).", "holding", [record("Position", r["positionId"])], valueMinor=r["valueMinor"],
                    bps=rb, relation="direct")
            continue
        chain = list(reversed(r["groupPaths"][0]))
        hids = list(reversed(r["groupHopIds"][0]))
        spans = [s for h in hids for s in hops[h]["spans"][:1]]
        verified = all(hops[h]["current"]["verifiedControl"] for h in hids)
        a.claim(f"{r['positionId']}: {r['securityId']} issued by {names.get(r['issuerId'], r['issuerId'])}, "
                f"{money(r['valueMinor'], cur)} ({pct(rb)}), controlled through "
                f"{' → '.join(names.get(p, p) for p in chain)} {rule_phrase(a.definition)}.", "holding",
                [record("Position", r["positionId"])] + spans, valueMinor=r["valueMinor"], bps=rb,
                relation="controlled", path=chain, hopIds=hids)
        a.paths.append({"positionId": r["positionId"], "chain": chain, "hopIds": hids, "controls": True,
                        "verifiedControl": verified})
        for h in hids:
            a.claim(hop_text(hops[h], names), "ownership", hops[h]["spans"][:1], hopId=h,
                    stakeBps=hops[h]["current"]["stakeBps"], verifiedControl=hops[h]["current"]["verifiedControl"])
    calc = {"portfolioId": e["portfolioId"], "snapshotId": snap["snapshotId"], "groupId": gid, "currency": cur,
            "totalMinor": total, "groupMinor": value, "groupBps": gbps, "directMinor": direct,
            "directBps": (2 * direct * 10000 + total) // (2 * total), "controlledMinor": controlled,
            "controlledBps": (2 * controlled * 10000 + total) // (2 * total), "limitBps": limit,
            "breached": breached, "disputedMinor": 0, "disputedBps": 0,
            "method": "architecture C deterministic job (services/exposure), explained here, not recomputed"}
    if d:
        hd = [hops[h] for h in d["hopIds"]]
        a.claim(f"A further {money(d['valueMinor'], cur)} ({pct(d['bps'])}, {', '.join(d['positionIds'])}) is "
                f"disputed and not counted under {a.definition['definitionId']}: "
                + " ".join(hop_text(h, names) for h in hd),
                "disputed", [record("Position", p) for p in d["positionIds"]] + [s for h in hd for s in h["spans"][:1]],
                disputedMinor=d["valueMinor"], disputedBps=d["bps"], hopIds=d["hopIds"])
        calc.update(disputedMinor=d["valueMinor"], disputedBps=d["bps"])
    a.calculation.append(calc)


def control_answer(ctx, session, question, as_of, linked, names, a: Answer, docs_only: bool = False) -> None:
    if not linked:
        raise Abstain("insufficient_evidence", "the question names no party known in your tenant.")
    did = a.definition["definitionId"]
    if len(linked) >= 2:
        x, y = linked[0], linked[1]
        hops = hop_evidence(ctx, session, [f"{x}-{y}", f"{y}-{x}"], as_of, names)
        if hops:
            h = next(iter(hops.values()))
            require_cited(hops, [h["hopId"]], f"The link between {names[x]} and {names[y]}")
            a.claim(f"As of {as_of}, " + hop_text(h, names), "ownership", h["spans"][:1], hopId=h["hopId"],
                    stakeBps=h["current"]["stakeBps"], verifiedControl=h["current"]["verifiedControl"])
            a.paths.append({"chain": [h["ownerId"], h["ownedId"]], "hopIds": [h["hopId"]],
                            "verifiedControl": h["current"]["verifiedControl"]})
            return docs_line(a) if docs_only else None
        for top, below in ((x, y), (y, x)):
            paths = [p for p in ctx.run(session, "ownership_paths", tenant=ctx.tenant, partyId=below, asOf=as_of,
                                        definitionId=did, limit=50) if p["chain"][0] == top]
            if paths:
                return path_answer(ctx, session, paths[0], as_of, names, a, docs_only)
        raise Abstain("insufficient_evidence", f"no ownership chain between {names[x]} and {names[y]} is known "
                                               f"as of {as_of}.")
    paths = ctx.run(session, "ownership_paths", tenant=ctx.tenant, partyId=linked[0], asOf=as_of,
                    definitionId=did, limit=50)
    if not paths:
        raise Abstain("insufficient_evidence", f"no ownership assertion into {names[linked[0]]} is known as of "
                                               f"{as_of}.")
    best = max(paths, key=lambda p: (len(p["controlPrefix"]), len(p["chain"])))
    return path_answer(ctx, session, best, as_of, names, a, docs_only, ultimate=True)


def path_answer(ctx, session, p, as_of, names, a: Answer, docs_only: bool, ultimate: bool = False) -> None:
    chain = p["chain"]
    hids = [h["assertionId"] for h in p["hops"]]
    hops = hop_evidence(ctx, session, hids, as_of, names)
    require_cited(hops, hids, f"The chain {' → '.join(chain)}")
    a.uses_definition = True
    d = a.definition
    verified = all(hops[h]["current"]["verifiedControl"] for h in hids)
    controls = all(h["controls"] for h in p["hops"])  # the graph applied the definition's rule to each hop
    stakes = " × ".join(pct(hops[h]["current"]["stakeBps"]) for h in hids)
    via = [names[c] for c in chain[1:-1]]
    phrase = rule_phrase(d)
    if ultimate:
        lead = (f"As of {as_of}, {names[chain[0]]} ultimately controls {names[chain[-1]]}"
                + (f" through {', '.join(via)}" if via else "") + f", {phrase}." if controls else
                f"As of {as_of}, {names[chain[0]]} is the top economic owner of {names[chain[-1]]}, but not "
                f"{phrase.removeprefix('with ')}.")
    else:
        lead = (f"As of {as_of}, {names[chain[0]]} holds an indirect economic interest of "
                f"{pct(p['cumulativeStakeBps'])} in {names[chain[-1]]}"
                + (f" through {', '.join(via)} ({stakes})" if via else "")
                + (f"; {phrase.removeprefix('with ')} puts it in the {names[chain[0]]} group." if controls else
                   f"; not {phrase.removeprefix('with ')}, so it is not counted in that group."))
    a.claim(lead, "ownership-path", [s for h in hids for s in hops[h]["spans"][:1]], chain=chain, hopIds=hids,
            cumulativeStakeBps=p["cumulativeStakeBps"], verifiedControl=verified, controls=controls)
    for h in hids:
        a.claim(hop_text(hops[h], names), "ownership", hops[h]["spans"][:1], hopId=h,
                stakeBps=hops[h]["current"]["stakeBps"], verifiedControl=hops[h]["current"]["verifiedControl"])
    a.paths.append({"chain": chain, "hopIds": hids, "controls": controls, "verifiedControl": verified})
    if docs_only:
        docs_line(a)


def docs_line(a: Answer) -> None:
    seen = []
    for c in a.claims:
        for s in c["support"]:
            if s["type"] == "span" and (s["docId"], s["page"]) not in [(x["docId"], x["page"]) for x in seen]:
                seen.append(s)
    a.lines.insert(0, "Supporting documents: " + "; ".join(f"{s['docId']} page {s['page']} (\"{s['quote']}\")"
                                                         for s in seen) + ".")


def fact_answer(chunks, question, linked, names, a: Answer, strict: bool) -> None:
    """One verbatim sentence. strict (graph mode): the sentence must be about a party the question names, and must
    share a content word with the question beyond the party's own name."""
    q = set(tokens(question)) - STOP
    for pid in linked:
        q -= set(tokens(names[pid]))
    best = None
    for rank, c in enumerate(chunks):
        for s, e, text in sentences(c["text"]):
            if strict and linked and not any(about(text, names[p]) for p in linked):
                continue
            score = len(q & set(tokens(text)))
            if score and (best is None or (score, -rank) > (best[0], -best[1])):
                best = (score, rank, c, s, e, text)
    if best is None:
        raise Abstain("insufficient_evidence", "no passage you may read answers this question.")
    _, _, c, s, e, text = best
    a.claim(f"{c['docId']} page {c['page']}: \"{text}\"", "passage", [span(c, s, e, text)])


# ---------- entry point ----------
def ask(session, driver, database: str, ctx: Context, question: str, as_of: str, retrieval: str = "graph",
        embedder=None, explainer=None, definition: str | None = None) -> dict:
    """definition: a loaded business definition (e.g. cf-control@2); unasked, the one approved as of as_of.
    Raises definitions.DefinitionError when the named one is not loaded or none is approved: never a silent switch."""
    if retrieval not in ("graph", "text"):
        raise ValueError("retrieval must be graph or text")
    if definition is not None and not definitions.DEFINITION_ID.match(definition):
        raise definitions.DefinitionError("bad_definition", "definition must look like cf-control@1")
    t0 = time.perf_counter()
    out = {"retrieval": retrieval, "answerMode": "extractive-offline", "asOf": as_of, "definition": None,
           "abstained": False, "abstentionReason": None, "retrieved": [], "claims": [], "citations": [],
           "paths": [], "calculation": [], "evidenceIds": []}
    a = Answer()
    d = None
    timings = {}
    try:
        denied = sorted(implied_labels(question) - ctx.allowed)
        if denied:
            raise Abstain("not_permitted", f"this question needs data your role may not read ({', '.join(denied)}). "
                                           "Nothing was retrieved.")
        # graph mode resolves the definition before any answer is built; a named one that is not loaded is an error
        if retrieval == "graph":
            d = definitions.choose(ctx.run(session, "ontology_versions", tenant=ctx.tenant,
                                           ontologyId=definitions.ONTOLOGY_ID, asOf=as_of), as_of, definition)
            a.definition = d
            out["definition"] = {**definitions.stated(d), "control": d["summary"],
                                 "ontologyVersion": contract()["ontologyVersion"], "requested": definition}
        from services.retrieval.embedders import make_embedder

        embedder = embedder or make_embedder()
        retriever = ToolVectorRetriever(driver, database, session, ctx, embedder)
        res = retriever.search(query_text=question, as_of=as_of, top_k=TOP_K)
        chunks = [{**i.metadata, "text": i.content} for i in res.items]
        out["retrieved"] = [{"chunkId": c["chunkId"], "docId": c["docId"], "score": round(c["score"], 4)}
                            for c in chunks]
        out["embedder"] = embedder.embedding_model_name
        timings["retrievalMs"] = round((time.perf_counter() - t0) * 1000, 1)
        if retrieval == "text":
            fact_answer(chunks, question, [], {}, a, strict=False)
        else:
            names = {r["partyId"]: r["name"] for r in ctx.run(session, "party_directory", tenant=ctx.tenant,
                                                              limit=MAX_PARTIES)}
            linked = link(question, names)
            if _DOCS.search(question):
                control_answer(ctx, session, question, as_of, linked, names, a, docs_only=True)
            elif _EXPOSURE.search(question):
                exposure_answer(ctx, session, question, as_of, linked, names, a)
            elif _CONTROL.search(question):
                control_answer(ctx, session, question, as_of, linked, names, a)
            else:
                fact_answer(chunks, question, linked, names, a, strict=True)
    except Abstain as ab:
        a = Answer()
        out.update(abstained=True, abstentionReason=ab.reason)
        a.lines = [("I can't answer that: " if ab.reason == "not_permitted" else
                    "There is not enough authorized evidence to answer: ") + ab.detail]
    except NotPermitted as np:
        a = Answer()
        out.update(abstained=True, abstentionReason="not_permitted")
        a.lines = [f"I can't answer that: {np}."]
    if a.uses_definition and not out["abstained"]:
        a.lines.append(definition_line(d))
    out["definitionUsed"] = a.uses_definition and not out["abstained"]
    out["answer"] = " ".join(a.lines)
    out.update(claims=a.claims, paths=a.paths, calculation=a.calculation, evidenceIds=sorted(a.evidence))
    cites = {}
    for c in a.claims:
        for s in c["support"]:
            if s["type"] == "span":
                cites.setdefault(s["chunkId"], {k: s[k] for k in ("docId", "page", "paragraph", "chunkId", "scope",
                                                                   "published", "contentHash")})
    out["citations"] = sorted(cites.values(), key=lambda x: (x["docId"], x["page"], x["paragraph"]))
    if explainer is not None and not out["abstained"]:
        out.update(explainer.explain(question, out))
    out["toolsCalled"] = list(ctx.calls)
    timings["totalMs"] = round((time.perf_counter() - t0) * 1000, 1)
    out["timings"] = timings
    return out
