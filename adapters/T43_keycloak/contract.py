"""T43 Keycloak: OIDC access tokens → verified subject, audience, groups and the Neo4j roles they may map to
(README T43).

Source: Keycloak-issued JWT access tokens (compact JWS, RS256), one per line, with the realm's JWKS
(/protocol/openid-connect/certs) and the expected audience given in '# key: value' header lines; '# at:' fixes the
evaluation instant (default: each token's own iat) and '# revoked: <sub> <group> <instant>' records group removals.
parse_realm() reads a Keycloak realm export (users, nested groups, composite roles) for the operations bundle (S30).
Normalized: one record per token: sub, username, iss, aud, azp, groups, realm roles, ttlSeconds (exp - iat), the
checks (signatureValid, audienceOk, expired), accepted, the Neo4j roles its approved groups map to and the groups that
map to nothing. Token ids, session ids, iat/exp instants and profile claims (name, email) are not kept.
Effect: none (operational): Neo4j SSO consumes the token; the adapter is the negative-test harness around it.
Acceptance (README: "Verify token audience, revocation behavior and least privilege with negative tests"): a token for
another audience, an expired token and a token whose payload was altered after signing are rejected; a token issued
before a group was revoked stays valid until it expires, and the outcome reports that window per subject and group;
only approved groups map to roles (a subgroup inherits its parent's mapping), everything else maps to nothing.
The RS256 check is plain PKCS#1 v1.5 over the JWKS modulus (standard library only).

Live: a real Keycloak (26.8.3, start-dev) imports live/realm-import.json; the check gets tokens for both synthetic
users with the password grant and the realm's JWKS, and the adapter must produce expected/happy.json from them.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
APPROVED = {"/investigators": "investigator", "/risk-readers": "reader"}  # group path → Neo4j role
_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")  # SHA-256 DigestInfo prefix (RFC 8017)
USERS = {"t43-alice": "cf-live-only-alice", "t43-bob": "cf-live-only-bob"}  # dummy passwords of live/realm-import
ADMIN = ("cf-admin", "cf-live-only-9d2a")


def _b64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _ts(s: str) -> int:
    return int(datetime.fromisoformat(s).timestamp())


def rs256_valid(token: str, jwks: dict) -> bool:
    try:
        h, p, s = token.split(".")
        kid = json.loads(_b64(h)).get("kid")
        key = next(k for k in jwks["keys"] if k.get("kid") == kid and k.get("kty") == "RSA")
    except (ValueError, StopIteration):
        return False
    n, e = int.from_bytes(_b64(key["n"]), "big"), int.from_bytes(_b64(key["e"]), "big")
    k = (n.bit_length() + 7) // 8
    em = pow(int.from_bytes(_b64(s), "big"), e, n).to_bytes(k, "big")
    t = _DIGEST_INFO + hashlib.sha256(f"{h}.{p}".encode()).digest()
    return em == b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t


def parse(raw: bytes) -> tuple[dict, list[str]]:
    header, tokens = {"revoked": []}, []
    for line in raw.decode().splitlines():
        line = line.strip()
        if line.startswith("#"):
            key, _, value = line[1:].strip().partition(":")
            if key == "jwks":
                header["jwks"] = json.loads(value)
            elif key == "audience":
                header["audience"] = value.strip()
            elif key == "at":
                header["at"] = _ts(value.strip())
            elif key == "revoked":
                sub, group, when = value.split()
                header["revoked"].append({"sub": sub, "group": group, "at": _ts(when)})
        elif line:
            tokens.append(line)
    return header, tokens


def mapped_role(group: str) -> str | None:
    parts = group.strip("/").split("/")
    for i in range(len(parts), 0, -1):
        role = APPROVED.get("/" + "/".join(parts[:i]))
        if role:
            return role
    return None


def exchange(raw: bytes, case: str) -> Exchange:
    hdr, tokens = parse(raw)
    recs, stale = [], []
    for tok in tokens:
        c = json.loads(_b64(tok.split(".")[1]))
        at = hdr.get("at", c["iat"])
        aud = sorted([c["aud"]] if isinstance(c.get("aud"), str) else c.get("aud", []))
        groups = sorted(c.get("groups", []))
        checks = {"signatureValid": rs256_valid(tok, hdr["jwks"]), "audienceOk": hdr["audience"] in aud,
                  "expired": c["exp"] <= at}
        accepted = checks["signatureValid"] and checks["audienceOk"] and not checks["expired"]
        recs.append({"sub": c["sub"], "username": c.get("preferred_username"), "iss": c["iss"], "aud": aud,
                     "azp": c.get("azp"), "groups": groups,
                     "roles": sorted(c.get("realm_access", {}).get("roles", [])), "ttlSeconds": c["exp"] - c["iat"],
                     **checks, "accepted": accepted,
                     "mappedRoles": sorted({r for g in groups if (r := mapped_role(g))}),
                     "unmappedGroups": [g for g in groups if mapped_role(g) is None]})
        if accepted:
            for rv in hdr["revoked"]:
                if rv["sub"] == c["sub"] and rv["group"] in groups and c["iat"] < rv["at"] <= at:
                    stale.append({"sub": c["sub"], "group": rv["group"], "windowSeconds": c["exp"] - rv["at"]})
    recs.sort(key=lambda r: json.dumps(r, sort_keys=True))
    rejected = sorted(({"sub": r["sub"], "reasons": [k for k, bad in (("signature", not r["signatureValid"]),
                                                                       ("audience", not r["audienceOk"]),
                                                                       ("expired", r["expired"])) if bad]}
                       for r in recs if not r["accepted"]), key=lambda x: (x["sub"], x["reasons"]))
    outcome = {"tokens": len(recs), "accepted": sum(r["accepted"] for r in recs), "rejected": rejected,
               "staleGroupClaims": sorted(stale, key=lambda x: (x["sub"], x["group"])),
               "unmappedGroups": sorted({g for r in recs if r["accepted"] for g in r["unmappedGroups"]})}
    return Exchange(normalized=recs, effect=None, outcome=outcome)


def parse_realm(raw: bytes) -> dict:
    """A Keycloak realm export → users (id, username, group paths, direct realm roles), groups (path, parent, realm
    roles; nested subGroups flattened) and roles (composites)."""
    r = json.loads(raw)
    groups = []

    def walk(items, parent):
        for g in items or []:
            path = g.get("path") or f"{parent or ''}/{g['name']}"
            groups.append({"path": path, "name": g["name"], "parent": parent, "roles": sorted(g.get("realmRoles", []))})
            walk(g.get("subGroups"), path)

    walk(r.get("groups"), None)
    roles = [{"name": x["name"], "composites": sorted(x.get("composites", {}).get("realm", []))}
             for x in r.get("roles", {}).get("realm", [])]
    users = [{"id": u["id"], "username": u["username"], "groups": sorted(u.get("groups", [])),
              "roles": sorted(u.get("realmRoles", []))} for u in r.get("users", [])]
    return {"realm": r["realm"], "users": sorted(users, key=lambda u: u["id"]),
            "groups": sorted(groups, key=lambda g: g["path"]), "roles": sorted(roles, key=lambda x: x["name"])}


def live_check(env) -> LiveResult:
    port = env.port("keycloak", 8080)
    base = f"http://127.0.0.1:{port}"
    form = {"Content-Type": "application/x-www-form-urlencoded"}

    def token(realm, client, user, password):
        body = f"grant_type=password&client_id={client}&username={user}&password={password}".encode()
        status, out = env.http("POST", f"{base}/realms/{realm}/protocol/openid-connect/token", body, headers=form)
        if status != 200:
            raise RuntimeError(f"token for {user}: HTTP {status} {out[:200]!r}")
        return json.loads(out)["access_token"]

    env.wait_for(lambda: env.http("GET", f"{base}/realms/cf-demo/.well-known/openid-configuration")[0] == 200, 120)
    _, jwks = env.http("GET", f"{base}/realms/cf-demo/protocol/openid-connect/certs")
    lines = [f"# jwks: {jwks.decode()}", "# audience: cf-investigation-api"]
    lines += [token("cf-demo", "cf-investigation-api", u, p) for u, p in USERS.items()]
    admin = token("master", "admin-cli", *ADMIN)
    _, info = env.http("GET", f"{base}/admin/serverinfo", headers={"Authorization": f"Bearer {admin}"})
    version = json.loads(info)["systemInfo"]["version"]
    return LiveResult(version=version, exchange=exchange(("\n".join(lines) + "\n").encode(), "happy"),
                      detail={"realm": "cf-demo", "grant": "password", "tokens": len(USERS)})


CONTRACT = Contract(
    id="T43",
    source_format="OIDC access tokens (JWT, RS256) issued by Keycloak 26.x, with the realm JWKS; Keycloak realm "
                  "export JSON",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.jwt.txt",
                "Two tokens captured from the live Keycloak: both verify against the realm JWKS, carry the API "
                "audience and a 300 s lifetime; Alice's nested group maps to 'reader' through its approved parent "
                "and /investigators to 'investigator'; Bob's /contractors maps to nothing (least privilege)."),
           Case("edge", "fixtures/edge.jwt.txt",
                "README acceptance, negative tests at a fixed instant: wrong audience, expired, and payload altered "
                "after signing are rejected; Bob's token issued before /contractors was revoked stays valid for 240 "
                "more seconds, which the outcome reports. How fast Neo4j itself drops the role needs the real Neo4j "
                "SSO deployment.")],
    exchange=exchange,
    live=Live(kind="service", version="26.8.3", check=live_check, compose="live/compose.yml",
              note="quay.io/keycloak/keycloak:26.8.3 start-dev with an imported synthetic realm; password grant for "
                   "two users; JWKS from the realm's certs endpoint"),
    activation="Register the investigation API (or Neo4j's OIDC SSO) as a Keycloak client with an audience mapper and "
               "a full-path group membership mapper; run the adapter on sampled tokens with the realm JWKS, and keep "
               "APPROVED (group → Neo4j role) as the only mapping Neo4j's dbms.security.oidc.*.authorization."
               "group_to_role_mapping uses.",
    upstream="Keycloak 26.8.3; OpenID Connect Core 1.0; RFC 7515/7518 (RS256)",
    license="Apache-2.0",
)
