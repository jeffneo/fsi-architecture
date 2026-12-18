"""Mint a DEV STUB token for the local gateway (docs/adr/004). Not an identity provider; local profile only.

Usage: python -m services.devtoken --persona fraud_analyst [--tenant N] [--minutes 60]
Purpose comes from the persona in contracts/access/matrix.yaml. The secret is read from deploy/.env.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import sys
import time
from pathlib import Path

import yaml

from graph.connection import _env_file

ROOT = Path(__file__).resolve().parents[1]
ISSUER = "cf-dev-token-stub"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def mint(persona: str, tenant: str = "N", minutes: int = 60, secret: str | None = None, **extra) -> str:
    personas = yaml.safe_load((ROOT / "contracts/access/matrix.yaml").read_text())["personas"]
    if persona not in personas:
        raise ValueError(f"unknown persona {persona!r}; choose from {sorted(personas)}")
    secret = secret or os.environ.get("GATEWAY_DEV_TOKEN_SECRET") or _env_file().get("GATEWAY_DEV_TOKEN_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("no GATEWAY_DEV_TOKEN_SECRET: run `make env`")
    claims = {"iss": ISSUER, "sub": f"dev-{persona}", "persona": persona, "tenant": tenant,
              "purpose": personas[persona]["purpose"], "exp": int(time.time()) + 60 * minutes} | extra
    head = "cfdev." + _b64(json.dumps(claims, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), head.encode(), hashlib.sha256).digest()
    return f"{head}.{_b64(sig)}"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--persona", required=True)
    ap.add_argument("--tenant", default="N")
    ap.add_argument("--minutes", type=int, default=60)
    a = ap.parse_args(argv)
    print(mint(a.persona, a.tenant, a.minutes))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
