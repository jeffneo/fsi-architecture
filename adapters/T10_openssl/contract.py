"""T10 OpenSSL: X.509 PEM chains → JSON fingerprint, expiry, endpoint (README T10).

Source: the PEM chains endpoints present (as `openssl s_client -showcerts` collects them), one block per endpoint
under a `# endpoint: host:port` comment, the trust anchors under `# trust-anchor`, and the inventory time as
`# asOf: <ISO time>`. Certificates are parsed with a small DER reader from the standard library (no third-party X.509
package is a dependency); RSA PKCS#1 v1.5 SHA-256 signatures are checked with integer arithmetic.
Normalized: one record per presented certificate: endpoint, depth, subject and issuer CN, SHA-256 fingerprint,
validity, DNS SANs.
Effect (operations bundle): an Endpoint per endpoint, a Certificate per distinct certificate, PRESENTS from each
endpoint to its leaf. Outcome: per-endpoint verdicts (hostname, chain to a trust anchor, expiry at asOf) and the
README design question "which payment APIs share an expiring trust chain?": issuing CAs that expire within 30 days of asOf,
with the endpoints that chain through them.
Private keys are never parsed or echoed: a PRIVATE KEY block in a collected bundle is counted and rejected.

Live (tool): the local `openssl` CLI re-encodes every certificate (PEM → DER → PEM), the adapter runs on what openssl
wrote, and `openssl verify -attime ... -verify_hostname` must agree with the adapter's chain and hostname verdicts.
"""

from __future__ import annotations

import base64
import hashlib
import re
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t10"
TENANT = "N"
SOURCE = "x509"
HORIZON = timedelta(days=30)
PEM_RE = re.compile(r"-----BEGIN ([A-Z0-9 ]+)-----\s*(.*?)\s*-----END \1-----", re.DOTALL)
OID_NAMES = {"2.5.4.3": "CN", "2.5.4.6": "C", "2.5.4.10": "O", "2.5.4.11": "OU", "2.5.4.7": "L", "2.5.4.8": "ST"}
OID_SAN = "2.5.29.17"
OID_SHA256_RSA = "1.2.840.113549.1.1.11"
SHA256_DIGESTINFO = bytes.fromhex("3031300d060960864801650304020105000420")


# ---------------- a minimal DER reader ----------------
def _tlv(b: bytes, i: int) -> tuple[int, int, int, int]:
    """(tag, content start, content end, next index) of the TLV at i."""
    tag = b[i]
    n = b[i + 1]
    j = i + 2
    if n & 0x80:
        k = n & 0x7F
        n = int.from_bytes(b[j:j + k], "big")
        j += k
    return tag, j, j + n, j + n


def _children(b: bytes, start: int, end: int) -> list[tuple[int, int, int, int]]:
    """(tag, content start, content end, TLV start) of each child."""
    out, i = [], start
    while i < end:
        t, s, e, nxt = _tlv(b, i)
        out.append((t, s, e, i))
        i = nxt
    return out


def _oid(b: bytes) -> str:
    first = b[0]
    parts, v = [first // 40, first % 40], 0
    for x in b[1:]:
        v = (v << 7) | (x & 0x7F)
        if not x & 0x80:
            parts.append(v)
            v = 0
    return ".".join(map(str, parts))


def _name(b: bytes, s: int, e: int) -> list[tuple[str, str]]:
    out = []
    for _, ss, se, _ in _children(b, s, e):          # SET
        for _, as_, ae, _ in _children(b, ss, se):    # SEQUENCE {OID, value}
            (_, os_, oe, _), (_, vs, ve, _) = _children(b, as_, ae)[:2]
            out.append((OID_NAMES.get(_oid(b[os_:oe]), _oid(b[os_:oe])), b[vs:ve].decode("utf-8", "replace")))
    return out


def _time(b: bytes, tag: int, s: int, e: int) -> str:
    t = b[s:e].decode()
    dt = datetime.strptime(t, "%y%m%d%H%M%SZ" if tag == 0x17 else "%Y%m%d%H%M%SZ")
    return dt.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")


def parse_cert(der: bytes) -> dict:
    _, cs, ce, _ = _tlv(der, 0)
    tbs_t, sig_alg_t, sig_t = _children(der, cs, ce)[:3]
    tbs = _children(der, tbs_t[1], tbs_t[2])
    if tbs[0][0] == 0xA0:  # explicit version
        tbs = tbs[1:]
    _serial, _alg, issuer, validity, subject, spki = tbs[:6]
    nb, na = _children(der, validity[1], validity[2])
    sans: list[str] = []
    for ext in tbs[6:]:
        if ext[0] != 0xA3:
            continue
        seq = _children(der, ext[1], ext[2])[0]
        for _, es, ee, _ in _children(der, seq[1], seq[2]):
            parts = _children(der, es, ee)
            if _oid(der[parts[0][1]:parts[0][2]]) == OID_SAN:
                inner = _tlv(der, parts[-1][1])
                for t, s, e, _ in _children(der, inner[1], inner[2]):
                    if t == 0x82:
                        sans.append(der[s:e].decode())
    # RSA public key: BIT STRING (leading 0 byte) wrapping SEQUENCE {n, e}
    _, bs, _be, _ = _children(der, spki[1], spki[2])[1]
    seq = _tlv(der, bs + 1)
    (_, ns, ne, _), (_, es_, ee_, _) = _children(der, seq[1], seq[2])[:2]
    alg_oid = _children(der, sig_alg_t[1], sig_alg_t[2])[0]
    return {
        "subject": _name(der, subject[1], subject[2]), "issuer": _name(der, issuer[1], issuer[2]),
        "notBefore": _time(der, nb[0], nb[1], nb[2]), "notAfter": _time(der, na[0], na[1], na[2]), "sans": sans,
        "n": int.from_bytes(der[ns:ne], "big"), "e": int.from_bytes(der[es_:ee_], "big"),
        "tbs": der[tbs_t[3]:tbs_t[2]],
        "sigAlg": _oid(der[alg_oid[1]:alg_oid[2]]), "sig": der[sig_t[1] + 1:sig_t[2]],
        "fingerprint": hashlib.sha256(der).hexdigest(),
    }


def signed_by(cert: dict, issuer: dict) -> bool:
    if cert["sigAlg"] != OID_SHA256_RSA or cert["issuer"] != issuer["subject"]:
        return False
    k = (issuer["n"].bit_length() + 7) // 8
    em = pow(int.from_bytes(cert["sig"], "big"), issuer["e"], issuer["n"]).to_bytes(k, "big")
    want = SHA256_DIGESTINFO + hashlib.sha256(cert["tbs"]).digest()
    return em == b"\x00\x01" + b"\xff" * (k - 3 - len(want)) + b"\x00" + want


def _cn(name: list[tuple[str, str]]) -> str:
    return next((v for k, v in name if k == "CN"), "")


def _dn(name: list[tuple[str, str]]) -> str:
    return ",".join(f"{k}={v}" for k, v in name)


def _host_ok(host: str, sans: list[str]) -> bool:
    for s in sans:
        if s == host or (s.startswith("*.") and host.split(".", 1)[-1] == s[2:] and host.count(".") == s.count(".")):
            return True
    return False


# ---------------- the bundle ----------------
def read_bundle(raw: bytes) -> dict:
    text = raw.decode()
    as_of = re.search(r"^# asOf: (\S+)", text, re.MULTILINE).group(1)
    anchors, endpoints, keys_rejected, section = [], {}, 0, None
    pos = 0
    for line_match in re.finditer(r"^# (trust-anchor|endpoint: (\S+))\s*$|-----BEGIN ([A-Z0-9 ]+)-----", text, re.MULTILINE):
        if line_match.start() < pos:
            continue
        if line_match.group(1):
            section = "anchor" if line_match.group(1) == "trust-anchor" else line_match.group(2)
            if section != "anchor":
                endpoints.setdefault(section, [])
            continue
        block = PEM_RE.match(text, line_match.start())
        pos = block.end()
        if "PRIVATE KEY" in block.group(1):
            keys_rejected += 1      # never decoded, never echoed
            continue
        if block.group(1) != "CERTIFICATE":
            continue
        cert = parse_cert(base64.b64decode("".join(block.group(2).split())))
        (anchors if section == "anchor" else endpoints[section]).append(cert)
    return {"asOf": as_of, "anchors": anchors, "endpoints": endpoints, "privateKeysRejected": keys_rejected}


def _chain_ok(chain: list[dict], anchors: list[dict], at: datetime) -> tuple[bool, str | None]:
    def valid(c):
        return datetime.fromisoformat(c["notBefore"]) <= at <= datetime.fromisoformat(c["notAfter"])
    for i, c in enumerate(chain):
        if not valid(c):
            return False, "expired" if datetime.fromisoformat(c["notAfter"]) < at else "not yet valid"
        nxt = chain[i + 1] if i + 1 < len(chain) else None
        if nxt is not None:
            if not signed_by(c, nxt):
                return False, "chain signature mismatch"
            continue
        anchor = next((a for a in anchors if signed_by(c, a) and valid(a)), None)
        if anchor is None:
            return False, "no path to a trust anchor"
    return True, None


def exchange(raw: bytes, case: str) -> Exchange:
    b = read_bundle(raw)
    at = datetime.fromisoformat(b["asOf"])
    normalized, verdicts, eff = [], [], Effect()
    certs: dict[str, dict] = {}
    expiring: dict[str, dict] = {}
    for ep in sorted(b["endpoints"]):
        chain = b["endpoints"][ep]
        host, _, port = ep.rpartition(":")
        for depth, c in enumerate(chain):
            normalized.append({"endpoint": ep, "depth": depth, "subject": _cn(c["subject"]),
                               "issuer": _cn(c["issuer"]), "fingerprint": c["fingerprint"],
                               "notBefore": c["notBefore"], "notAfter": c["notAfter"], "sans": sorted(c["sans"])})
            certs.setdefault(c["fingerprint"], c)
        leaf = chain[0]
        ok, why = _chain_ok(chain, b["anchors"], at)
        verdicts.append({"endpoint": ep, "hostnameOk": _host_ok(host, leaf["sans"]), "chainOk": ok, "reason": why,
                         "leafNotAfter": leaf["notAfter"]})
        for c in chain[1:]:
            if at <= datetime.fromisoformat(c["notAfter"]) <= at + HORIZON:
                e = expiring.setdefault(c["fingerprint"], {"issuer": _cn(c["subject"]), "notAfter": c["notAfter"],
                                                           "endpoints": []})
                e["endpoints"].append(ep)
        proto = "bolt" if port == "7687" else "https"
        eff.nodes.append(node("Endpoint", {"tenant": TENANT, "id": f"T10-{ep}"}, address=ep, protocol=proto,
                              source=SOURCE, sourceId=ep, version=1, observedAt=b["asOf"],
                              effectiveFrom=b["asOf"], run=RUN))
        eff.rels.append(rel("PRESENTS", ("Endpoint", {"tenant": TENANT, "id": f"T10-{ep}"}),
                            ("Certificate", {"tenant": TENANT, "id": f"T10-{leaf['fingerprint'][:16]}"}),
                            {"tenant": TENANT, "source": SOURCE, "sourceId": f"{ep}#{leaf['fingerprint'][:16]}",
                             "version": 1},
                            observedAt=b["asOf"], effectiveFrom=b["asOf"], run=RUN))
    for fp in sorted(certs):
        c = certs[fp]
        eff.nodes.append(node("Certificate", {"tenant": TENANT, "id": f"T10-{fp[:16]}"}, subject=_dn(c["subject"]),
                              issuer=_dn(c["issuer"]), notAfter=c["notAfter"], source=SOURCE, sourceId=fp,
                              version=1, observedAt=b["asOf"], effectiveFrom=c["notBefore"], run=RUN))
    eff.nodes.sort(key=lambda n: (n["label"], n["key"]["id"]))
    eff.rels.sort(key=lambda r: r["key"]["sourceId"])
    outcome = {
        "asOf": b["asOf"], "endpoints": len(b["endpoints"]), "certificates": len(certs),
        "verdicts": verdicts,
        "hostnameMismatches": sorted(v["endpoint"] for v in verdicts if not v["hostnameOk"]),
        "untrusted": sorted(f"{v['endpoint']}: {v['reason']}" for v in verdicts if not v["chainOk"]),
        "expiringChains": sorted(({**e, "endpoints": sorted(e["endpoints"])} for e in expiring.values()),
                                 key=lambda e: (e["notAfter"], e["issuer"])),
        "privateKeysRejected": b["privateKeysRejected"],
    }
    return Exchange(normalized=normalized, effect=eff, outcome=outcome)


# ---------------- live: the local openssl CLI ----------------
def _openssl(env, *args: str, stdin: bytes | None = None) -> bytes:
    if env is not None:
        env.run("openssl", "version")  # raises LiveUnavailable when openssl is missing
    r = subprocess.run(["openssl", *args], input=stdin, capture_output=True, timeout=60, check=False)
    if r.returncode != 0 and args[0] != "verify":
        raise RuntimeError(f"openssl {' '.join(args)}: {r.stderr.decode()[-400:]}")
    return r.stdout + (r.stderr if args[0] == "verify" else b"")


def live_check(env) -> LiveResult:
    src = (HERE / "fixtures/happy.pem").read_text()
    version = env.run("openssl", "version").split()[1]
    agree = []

    def reencode(m: re.Match) -> str:
        der = _openssl(None, "x509", "-inform", "PEM", "-outform", "DER", stdin=m.group(0).encode())
        return _openssl(None, "x509", "-inform", "DER", "-outform", "PEM", stdin=der).decode().strip()

    rebuilt = PEM_RE.sub(reencode, src)
    ex = exchange(rebuilt.encode(), "happy")
    b = read_bundle(rebuilt.encode())
    at = int(datetime.fromisoformat(b["asOf"]).timestamp())
    blocks = {}
    for ep, chain_text in re.findall(r"^# endpoint: (\S+)\n(.*?)(?=^# |\Z)", rebuilt, re.MULTILINE | re.DOTALL):
        blocks[ep] = PEM_RE.findall(chain_text)
    anchor_text = re.search(r"^# trust-anchor\n(.*?)(?=^# )", rebuilt, re.MULTILINE | re.DOTALL).group(1)
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "anchors.pem").write_text(anchor_text)
        for v in ex.outcome["verdicts"]:
            pems = [f"-----BEGIN CERTIFICATE-----\n{body}\n-----END CERTIFICATE-----\n"
                    for _, body in blocks[v["endpoint"]]]
            (t / "leaf.pem").write_text(pems[0])
            (t / "untrusted.pem").write_text("".join(pems[1:]) or pems[0])
            host = v["endpoint"].rpartition(":")[0]
            res = _openssl(None, "verify", "-attime", str(at), "-CAfile", str(t / "anchors.pem"), "-untrusted",
                           str(t / "untrusted.pem"), "-verify_hostname", host, str(t / "leaf.pem")).decode()
            ok = res.strip().endswith(": OK")
            agree.append({"endpoint": v["endpoint"], "openssl": ok,
                          "adapter": v["chainOk"] and v["hostnameOk"]})
            fp = _openssl(None, "x509", "-noout", "-fingerprint", "-sha256", stdin=pems[0].encode()).decode()
            if fp.split("=", 1)[1].strip().replace(":", "").lower() != next(
                    n["fingerprint"] for n in ex.normalized if n["endpoint"] == v["endpoint"] and n["depth"] == 0):
                raise RuntimeError(f"fingerprint disagrees with openssl for {v['endpoint']}")
    bad = [a for a in agree if a["openssl"] != a["adapter"]]
    if bad:
        raise RuntimeError(f"openssl verify disagrees with the adapter: {bad}")
    return LiveResult(version=version, exchange=ex, detail={"opensslVerify": agree, "reencoded": "PEM→DER→PEM"})


CONTRACT = Contract(
    id="T10",
    source_format="X.509 certificates in PEM (RFC 7468), as collected with openssl s_client -showcerts, per endpoint",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.pem",
                "Three payment and ledger endpoints with valid chains to the test root: fingerprints, expiry and SANs "
                "are extracted, and the two payment APIs are reported as sharing an issuing CA that expires within "
                "30 days of asOf (2026-12-20)."),
           Case("edge", "fixtures/edge.pem",
                "README acceptance (hostname matching, trust, protect private keys): reports.nw.test presents the "
                "ledger certificate (hostname mismatch); old-batch's leaf expired before asOf; bolt.nw.test chains to "
                "an issuer outside the trust anchors; a stray PRIVATE KEY block is rejected unread and never echoed. "
                "Trust rotation with real Neo4j drivers needs a running TLS endpoint and remains to be tested.")],
    exchange=exchange,
    live=Live(kind="tool", version="3.6.4", check=live_check, compare="exact",
              note="Local OpenSSL 3.6.4 CLI: x509 PEM→DER→PEM re-encoding, verify -attime -verify_hostname"),
    activation="Collect each endpoint's chain with `openssl s_client -connect host:port -showcerts` (or read the "
               "PEM files the PKI issues) into one bundle with `# endpoint:` and `# trust-anchor` headers and the "
               "collection time as `# asOf:`; never include private keys (they are rejected).",
    upstream="OpenSSL 3.6.4; X.509 v3 (RFC 5280), PEM (RFC 7468)",
    license="Apache-2.0",
)
