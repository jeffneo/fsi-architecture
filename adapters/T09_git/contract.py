"""T09 Git: commits, files and releases → the deployed digest, recorded separately from the branch head (README T09).

Source: a `git fast-export --all --signed-tags=strip` stream of one repository (blobs, commits, resets, annotated
tags). A '# repo: <name>' comment names the repository (fast-import ignores comments; fast-export has no repo name).
The release pipeline annotates each deployed release tag with 'deployed-digest: sha256:…'.
Commit ids are computed from the stream exactly as git does (blob, tree and commit object SHA-1), so the adapter needs
no repository and no git binary.
Normalized: one record per (commit, changed file): sha, repo, file, change (M/D), release (the tag pointing at that
commit, or null).
Effect (operations bundle): per deployed release, a Build (pipeline = repo, commit = the tagged commit, release) and
the Image its digest names, BUILT_BY that build.
Acceptance (README: "Record the deployed digest separately from branch head"): the build is the tagged release commit,
never the branch head; the outcome reports the head, whether it is deployed and how many commits it is ahead, and a
tag without a deployed digest (a release candidate) produces no build.

Live: the local git (2.50.1) imports the happy fixture with fast-import into an empty repository and exports it again;
the adapter must produce expected/happy.json from git's export, and its computed head must equal git rev-parse.
"""

from __future__ import annotations

import hashlib
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from adapters.contract import Case, Contract, Effect, Exchange, Live, LiveResult, node, rel

HERE = Path(__file__).parent
RUN = "x-t09"
TENANT = "N"


def _obj(kind: str, body: bytes) -> str:
    return hashlib.sha1(kind.encode() + b" " + str(len(body)).encode() + b"\0" + body).hexdigest()


def _tree(files: dict[str, tuple[str, str]]) -> str:
    """files: path → (mode, blob sha). Git tree objects, recursively; entries sorted with directories as 'name/'."""
    here: dict[str, tuple[str, str]] = {}
    sub: dict[str, dict] = {}
    for path, v in files.items():
        head, _, rest = path.partition("/")
        if rest:
            sub.setdefault(head, {})[rest] = v
        else:
            here[head] = v
    entries = [(n, m, s) for n, (m, s) in here.items()] + [(n, "40000", _tree(f)) for n, f in sub.items()]
    entries.sort(key=lambda e: e[0] + "/" if e[1] == "40000" else e[0])
    return _obj("tree", b"".join(f"{m} {n}".encode() + b"\0" + bytes.fromhex(s) for n, m, s in entries))


class _Reader:
    def __init__(self, raw: bytes):
        self.raw, self.pos = raw, 0

    def line(self) -> bytes | None:
        if self.pos >= len(self.raw):
            return None
        end = self.raw.find(b"\n", self.pos)
        end = len(self.raw) if end < 0 else end
        out, self.pos = self.raw[self.pos:end], end + 1
        return out

    def peek(self) -> bytes | None:
        save = self.pos
        out = self.line()
        self.pos = save
        return out

    def data(self, header: bytes) -> bytes:
        n = int(header[5:])
        out = self.raw[self.pos:self.pos + n]
        self.pos += n
        if self.raw[self.pos:self.pos + 1] == b"\n":  # the optional LF after a data block
            self.pos += 1
        return out


def parse(raw: bytes) -> dict:
    r = _Reader(raw)
    marks, commits, tags, refs, repo, blobs, files_at = {}, [], [], {}, None, {}, {}
    while (ln := r.line()) is not None:
        if ln.startswith(b"#"):
            m = re.match(rb"# repo: (\S+)", ln)
            repo = m.group(1).decode() if m else repo
        elif ln == b"blob":
            mark = r.line()[5:].decode()
            blobs[mark] = _obj("blob", r.data(r.line()))
        elif ln.startswith(b"reset "):
            ref = ln[6:].decode()
            if (nxt := r.peek()) and nxt.startswith(b"from "):
                r.line()
                refs[ref] = marks[nxt[5:].decode()]
        elif ln.startswith(b"commit "):
            cur = {"ref": ln[7:].decode(), "parents": [], "changes": []}
            while (nxt := r.peek()) is not None and nxt and not nxt.startswith((b"commit ", b"tag ", b"reset ",
                                                                                 b"blob", b"#")):
                ln = r.line()
                if ln.startswith(b"mark "):
                    cur["mark"] = ln[5:].decode()
                elif ln.startswith(b"author "):
                    cur["author"] = ln[7:].decode()
                elif ln.startswith(b"committer "):
                    cur["committer"] = ln[10:].decode()
                elif ln.startswith(b"data "):
                    cur["message"] = r.data(ln)
                elif ln.startswith((b"from ", b"merge ")):
                    cur["parents"].append(marks[ln.split(b" ", 1)[1].decode()]["sha"])
                elif ln.startswith(b"M "):
                    _, mode, ref_, path = ln.decode().split(" ", 3)
                    cur["changes"].append(("M", path, mode, blobs[ref_]))
                elif ln.startswith(b"D "):
                    cur["changes"].append(("D", ln[2:].decode(), None, None))
            files = dict(files_at[cur["parents"][0]]) if cur["parents"] else {}
            for kind, path, mode, sha in cur["changes"]:
                if kind == "M":
                    files[path] = (mode, sha)
                else:
                    files.pop(path, None)
            body = f"tree {_tree(files)}\n".encode()
            body += b"".join(f"parent {p}\n".encode() for p in cur["parents"])
            body += f"author {cur['author']}\ncommitter {cur['committer']}\n\n".encode() + cur["message"]
            cur["sha"] = _obj("commit", body)
            files_at[cur["sha"]] = files
            marks[cur["mark"]] = cur
            refs[cur["ref"]] = cur
            commits.append(cur)
        elif ln.startswith(b"tag "):
            t = {"name": ln[4:].decode()}
            while (ln := r.line()) is not None:
                if ln.startswith(b"from "):
                    t["commit"] = marks[ln[5:].decode()]
                elif ln.startswith(b"tagger "):
                    t["tagger"] = ln[7:].decode()
                elif ln.startswith(b"data "):
                    t["message"] = r.data(ln)
                    break
            tags.append(t)
    return {"repo": repo, "commits": commits, "tags": tags, "refs": refs}


def _when(ident: str) -> str:
    ts = int(ident.rsplit(" ", 2)[1])
    return datetime.fromtimestamp(ts, UTC).isoformat().replace("+00:00", "Z")


def exchange(raw: bytes, case: str) -> Exchange:
    p = parse(raw)
    repo = p["repo"]
    order = [c["sha"] for c in p["commits"]]  # fast-export writes parents before children
    tag_of = {t["commit"]["sha"]: t["name"] for t in p["tags"]}
    recs = [{"sha": c["sha"], "repo": repo, "file": path, "change": kind, "release": tag_of.get(c["sha"])}
            for c in p["commits"] for kind, path, _, _ in sorted(c["changes"], key=lambda x: x[1])]
    head = p["refs"]["refs/heads/main"]["sha"]
    eff, deployed, candidates = Effect(), [], []
    for t in sorted(p["tags"], key=lambda t: t["name"]):
        m = re.search(rb"deployed-digest: (sha256:[0-9a-f]{64})", t["message"])
        c = t["commit"]
        if not m:
            candidates.append(t["name"])
            continue
        digest = m.group(1).decode()
        at, built = _when(c["committer"]), _when(t["tagger"])
        deployed.append({"release": t["name"], "commit": c["sha"], "digest": digest})
        bkey = {"tenant": TENANT, "id": f"T09:{repo}@{c['sha'][:12]}"}
        ikey = {"tenant": TENANT, "id": f"T09:{digest}"}
        eff.nodes.append(node("Build", bkey, pipeline=repo, commit=c["sha"], finishedAt=built, repo=repo,
                              release=t["name"], source="git", sourceId=f"{repo}@{c['sha']}", version=1,
                              observedAt=built, effectiveFrom=at, run=RUN))
        eff.nodes.append(node("Image", ikey, name=repo, tag=t["name"], digest=digest, source="git",
                              sourceId=digest, version=1, observedAt=built, effectiveFrom=built, run=RUN))
        eff.rels.append(rel("BUILT_BY", ("Image", ikey), ("Build", bkey),
                            {"tenant": TENANT, "source": "git", "sourceId": f"{digest}<-{c['sha']}", "version": 1},
                            observedAt=built, effectiveFrom=built, run=RUN))
    latest = max(deployed, key=lambda d: order.index(d["commit"]), default=None)
    outcome = {"repo": repo, "commits": len(p["commits"]), "branchHead": head,
               "deployed": deployed, "headIsDeployed": any(d["commit"] == head for d in deployed),
               "headAheadOfDeployedBy": order.index(head) - order.index(latest["commit"]) if latest else None,
               "releaseCandidatesWithoutDigest": candidates}
    return Exchange(normalized=recs, effect=eff, outcome=outcome)


def live_check(env) -> LiveResult:
    fixture = (HERE / "fixtures/happy.fast-export").read_bytes()
    version = env.run("git", "--version").split()[2]
    with tempfile.TemporaryDirectory() as d:
        env.run("git", "init", "-q", "--bare", d)
        env.run("git", "-C", d, "fast-import", "--quiet", stdin=fixture.decode())
        exported = env.run("git", "-C", d, "fast-export", "--all", "--signed-tags=strip")
        git_head = env.run("git", "-C", d, "rev-parse", "refs/heads/main").strip()
    raw = ("# repo: trd-position-service\n" + exported).encode()
    ex = exchange(raw, "happy")
    if ex.outcome["branchHead"] != git_head:
        raise RuntimeError(f"computed head {ex.outcome['branchHead']} != git rev-parse {git_head}")
    return LiveResult(version=version, exchange=ex, detail={"gitHead": git_head, "exportBytes": len(exported)})


CONTRACT = Contract(
    id="T09",
    source_format="git fast-export stream (git 2.x) with annotated release tags",
    ontology="operations",
    cases=[Case("happy", "fixtures/happy.fast-export",
                "Two commits of a synthetic service; release tag v1.4.0 on the head carries the deployed image "
                "digest: one Build (the tagged commit) and its Image; the head is deployed."),
           Case("edge", "fixtures/edge.fast-export",
                "README acceptance: main has moved two commits past the deployed v1.4.0, and a release candidate tag "
                "has no deployed digest; the Build is still v1.4.0's commit, the head is reported separately as "
                "not deployed and two commits ahead, and the candidate yields no build.")],
    exchange=exchange,
    live=Live(kind="tool", version="2.50.1", check=live_check,
              note="local git 2.50.1: fast-import of the happy fixture into a temporary bare repository, "
                   "fast-export back; the computed head must equal git rev-parse"),
    activation="Run `git fast-export --all --signed-tags=strip` (or an incremental export with marks) on each "
               "service repository after every release tag and feed it to the adapter; the deploy pipeline must "
               "write 'deployed-digest: sha256:…' into the annotated release tag.",
    upstream="git 2.50.1 fast-export/fast-import format",
    license="GPL-2.0-only",
)
