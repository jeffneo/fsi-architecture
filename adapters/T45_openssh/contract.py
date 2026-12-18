"""T45 OpenSSH: SFTP drops of obligor/asset/lien CSV plus a signed manifest (README T45).

Source: what the staging service received in each SFTP session from a servicer: the host key the server presented,
the files (a sha256sum-format MANIFEST.sha256, its OpenSSH signature MANIFEST.sha256.sig made with
`ssh-keygen -Y sign -n file`, and the CSV files), plus the staging side's pinned known_hosts line, allowed_signers line
and the SHA-256 digests of files it has already loaded. The SSHSIG signature (RSA, rsa-sha2-512) is verified with the
standard library: the SSHSIG wire format is parsed and the PKCS#1 v1.5 signature checked with integer arithmetic.
Normalized: one record per CSV row of an accepted file: file, obligor, asset, lienRank, lienAmount, currency.
Effect: operational only (the lending facts belong to the lending bundle). Outcome per drop: host key verdict,
signature verdict, accepted files, duplicates (already loaded, by content hash), rejected files with reasons (hash
mismatch, not in the manifest) and files the manifest lists that never arrived ("how are missing servicer files
discovered?").

Live (tool): OpenSSH's ssh-keygen makes fresh RSA host and signer keys, signs the happy manifest, and checks it with
`ssh-keygen -Y verify`; the adapter runs on the drop rebuilt with those keys and signature and must give the same
answer as expected/happy.json, and its signature verdict must agree with ssh-keygen's.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import subprocess
import tempfile
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
MANIFEST, SIGNATURE = "MANIFEST.sha256", "MANIFEST.sha256.sig"
SHA512_DIGESTINFO = bytes.fromhex("3051300d060960864801650304020305000440")
SHA256_DIGESTINFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _string(b: bytes, i: int) -> tuple[bytes, int]:
    n = int.from_bytes(b[i:i + 4], "big")
    return b[i + 4:i + 4 + n], i + 4 + n


def _rsa_key(blob: bytes) -> tuple[int, int]:
    kind, i = _string(blob, 0)
    if kind != b"ssh-rsa":
        raise ValueError(f"unsupported key type {kind!r}")
    e, i = _string(blob, i)
    n, _ = _string(blob, i)
    return int.from_bytes(e, "big"), int.from_bytes(n, "big")


def _pkcs1_ok(sig: bytes, e: int, n: int, prefix: bytes, digest: bytes) -> bool:
    k = (n.bit_length() + 7) // 8
    em = pow(int.from_bytes(sig, "big"), e, n).to_bytes(k, "big")
    want = prefix + digest
    return em == b"\x00\x01" + b"\xff" * (k - 3 - len(want)) + b"\x00" + want


def verify_sshsig(message: bytes, armored: str, allowed_key: bytes, namespace: str) -> str:
    """'valid', or the reason it is not (PROTOCOL.sshsig)."""
    body = "".join(line for line in armored.strip().splitlines() if not line.startswith("-----"))
    blob = base64.b64decode(body)
    if blob[:6] != b"SSHSIG" or int.from_bytes(blob[6:10], "big") != 1:
        return "not an SSHSIG v1 signature"
    pub, i = _string(blob, 10)
    ns, i = _string(blob, i)
    reserved, i = _string(blob, i)
    hash_alg, i = _string(blob, i)
    sigwire, _ = _string(blob, i)
    if pub != allowed_key:
        return "signed by a key that is not an allowed signer"
    if ns.decode() != namespace:
        return f"wrong namespace {ns.decode()!r}"
    h = {b"sha512": hashlib.sha512, b"sha256": hashlib.sha256}.get(hash_alg)
    if h is None:
        return f"unsupported hash {hash_alg!r}"
    sig_alg, j = _string(sigwire, 0)
    sig, _ = _string(sigwire, j)
    signed = b"SSHSIG" + b"".join(len(x).to_bytes(4, "big") + x
                                  for x in (ns, reserved, hash_alg, h(message).digest()))
    algs = {b"rsa-sha2-512": (hashlib.sha512, SHA512_DIGESTINFO), b"rsa-sha2-256": (hashlib.sha256, SHA256_DIGESTINFO)}
    if sig_alg not in algs:
        return f"unsupported signature algorithm {sig_alg!r}"
    hf, prefix = algs[sig_alg]
    e, n = _rsa_key(pub)
    return "valid" if _pkcs1_ok(sig, e, n, prefix, hf(signed).digest()) else "bad signature"


def _key_blob(line: str, principal: str) -> bytes | None:
    for raw in line.splitlines():
        parts = raw.split()
        if len(parts) >= 3 and parts[0] == principal:
            return base64.b64decode(parts[2])
    return None


def exchange(raw: bytes, case: str) -> Exchange:
    doc = json.loads(raw)
    known = {}
    for line in doc["knownHosts"].splitlines():
        host, _kt, key = line.split()[:3]
        known[host] = base64.b64decode(key)
    signer, _, _ = doc["allowedSigners"].partition(" ")
    signer_key = _key_blob(doc["allowedSigners"], signer)
    rows, drops = [], []
    for d in sorted(doc["drops"], key=lambda d: d["receivedAt"]):
        host = d["server"].rsplit(":", 1)[0]
        presented = base64.b64decode(d["presentedHostKey"].split()[1])
        out = {"server": d["server"], "receivedAt": d["receivedAt"]}
        if known.get(host) != presented:
            out.update(hostKey="mismatch", status="rejected: host key does not match known_hosts; files not read",
                       filesUnread=len(d["files"]))
            drops.append(out)
            continue
        out["hostKey"] = "match"
        files = d["files"]
        if MANIFEST not in files or SIGNATURE not in files:
            out.update(status="rejected: unsigned or missing manifest")
            drops.append(out)
            continue
        sig = verify_sshsig(files[MANIFEST].encode(), files[SIGNATURE], signer_key, doc["namespace"])
        out["signature"] = sig
        if sig != "valid":
            out["status"] = f"rejected: manifest signature {sig}"
            drops.append(out)
            continue
        listed = {}
        for line in files[MANIFEST].splitlines():
            m = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line.strip())
            if m:
                listed[m.group(2)] = m.group(1)
        loaded = set(d.get("alreadyLoaded", []))
        accepted, duplicates, rejected = [], [], []
        for name in sorted(n for n in files if n not in (MANIFEST, SIGNATURE)):
            digest = hashlib.sha256(files[name].encode()).hexdigest()
            if name not in listed:
                rejected.append({"file": name, "reason": "not in the signed manifest"})
            elif digest != listed[name]:
                rejected.append({"file": name, "reason": "SHA-256 differs from the signed manifest"})
            elif digest in loaded:
                duplicates.append(name)
            else:
                accepted.append(name)
                loaded.add(digest)
                for r in csv.DictReader(io.StringIO(files[name])):
                    rows.append({"file": name, "obligor": r["obligor_id"], "asset": r["asset_id"],
                                 "lienRank": int(r["lien_rank"]), "lienAmount": float(r["lien_amount"]),
                                 "currency": r["currency"]})
        out.update(status="processed", accepted=accepted, duplicates=duplicates, rejected=rejected,
                   missing=sorted(n for n in listed if n not in files))
        drops.append(out)
    rows.sort(key=lambda r: (r["file"], r["obligor"], r["asset"], r["lienRank"]))
    outcome = {"drops": drops, "rows": len(rows),
               "missingFiles": sorted(m for d in drops for m in d.get("missing", []))}
    return Exchange(normalized=rows, effect=None, outcome=outcome)


# ---------------- live: OpenSSH ssh-keygen ----------------
def _ssh_version() -> str:
    r = subprocess.run(["ssh", "-V"], capture_output=True, text=True, check=False)
    m = re.search(r"OpenSSH_(\S+?),", r.stderr + r.stdout)
    return m.group(1) if m else "unknown"


def live_check(env) -> LiveResult:
    doc = json.loads((HERE / "fixtures/happy.sftp.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        for k in ("signer", "host"):
            env.run("ssh-keygen", "-q", "-t", "rsa", "-b", "2048", "-N", "", "-C", k, "-f", str(t / k))
        pub = {k: " ".join((t / f"{k}.pub").read_text().split()[:2]) for k in ("signer", "host")}
        principal = doc["allowedSigners"].split()[0]
        doc["allowedSigners"] = f"{principal} {pub['signer']}\n"
        (t / "allowed").write_text(doc["allowedSigners"])
        verdicts = []
        for d in doc["drops"]:
            host = d["server"].rsplit(":", 1)[0]
            doc["knownHosts"] = f"{host} {pub['host']}\n"
            d["presentedHostKey"] = pub["host"]
            (t / "m").write_text(d["files"][MANIFEST])
            env.run("ssh-keygen", "-q", "-Y", "sign", "-f", str(t / "signer"), "-n", doc["namespace"], str(t / "m"))
            d["files"][SIGNATURE] = (t / "m.sig").read_text()
            r = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(t / "allowed"), "-I", principal, "-n",
                                doc["namespace"], "-s", str(t / "m.sig")], input=d["files"][MANIFEST],
                               capture_output=True, text=True, check=False)
            verdicts.append(r.returncode == 0)
            (t / "m.sig").unlink()
        ex = exchange(json.dumps(doc).encode(), "happy")
    adapter = [d.get("signature") == "valid" for d in ex.outcome["drops"]]
    if adapter != verdicts:
        raise RuntimeError(f"ssh-keygen -Y verify says {verdicts}, the adapter says {adapter}")
    return LiveResult(version=_ssh_version(), exchange=ex,
                      detail={"sshKeygenVerify": verdicts, "keys": "fresh RSA 2048 per run, deleted afterwards"})


CONTRACT = Contract(
    id="T45",
    source_format="SFTP drop: CSV (obligor_id,asset_id,lien_rank,lien_amount,currency), sha256sum manifest, "
                  "OpenSSH SSHSIG signature (ssh-keygen -Y sign), known_hosts and allowed_signers lines",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.sftp.json",
                "One servicer drop: the host key matches known_hosts, the manifest signature verifies against the "
                "allowed signer, both CSV files match their manifest hashes and load (5 rows)."),
           Case("edge", "fixtures/edge.sftp.json",
                "README acceptance (host keys, manifest hashes, duplicate files): a session whose server presents a "
                "different host key is rejected unread; in the next session part1 is skipped as already loaded (same "
                "SHA-256), part4 is rejected because its content differs from the signed hash, readme.txt is "
                "rejected as unlisted, and part5, listed but never delivered, is reported missing.")],
    exchange=exchange,
    live=Live(kind="tool", version="10.5p1", check=live_check, compare="exact",
              note="Local OpenSSH 10.5p1 ssh-keygen: fresh keys, -Y sign and -Y verify of the happy manifest"),
    activation="Have the SFTP staging job record, per session, the presented host key (it must match the pinned "
               "known_hosts line), the files received and the digests already loaded; servicers sign "
               "MANIFEST.sha256 with `ssh-keygen -Y sign -n file` and their public key goes in allowed_signers.",
    upstream="OpenSSH 10.5p1 (PROTOCOL.sshsig)",
    license="BSD (OpenSSH licence)",
)
