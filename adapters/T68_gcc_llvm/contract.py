"""T68 GCC / LLVM: build metadata and ELF dynamic sections → library inventories of trading binaries, kept separate by
how a library gets into the process (README T68).

Sources: a JSON Compilation Database (compile_commands.json as clang -MJ, CMake or Bear write it; Bear also records
link commands), or `readelf --dynamic --wide` output of a built ELF binary.
Normalized: one record per dependency edge: binary (the output), input, relation (compile: source → object; object:
object linked in; static: archive linked in; dynamic: shared library needed at load time) and the inventory it came
from (build-metadata or elf-dynamic).
Effect: none (operational): the inventories feed vulnerability matching (S29) with their linkage.
Acceptance (README: "Static linking and runtime loading require separate inventories"): a static archive appears only
in build metadata (it leaves no trace in the ELF dynamic section); NEEDED libraries come from the ELF; neither shows
libraries loaded with dlopen. The outcome says which inventory each answer comes from, never merges them, and flags
binaries that can load code at run time (libdl, -rdynamic, a plugin RUNPATH) as needing a runtime inventory.

Live: the local clang (Apple clang 21.0.0) compiles the happy fixture's sources with -MJ (clang's own compilation
database entries), archives the library and links the binary with the fixture's link line, recorded as Bear does;
the adapter must produce expected/happy.json from that database.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path

from adapters.contract import Case, Contract, Exchange, Live, LiveResult

HERE = Path(__file__).parent
RUNTIME_HINTS = ("-ldl", "-rdynamic", "-Wl,-E", "-Wl,--export-dynamic")


def _args(entry: dict) -> list[str]:
    return entry.get("arguments") or entry["command"].split()


def from_compile_db(entries: list[dict]) -> tuple[list[dict], dict]:
    recs, binaries, runtime = [], {}, False
    for e in entries:
        args = _args(e)
        out = e.get("output") or (args[args.index("-o") + 1] if "-o" in args else None)
        if "-c" in args:
            recs.append({"binary": out, "input": e["file"], "relation": "compile", "inventory": "build-metadata"})
            continue
        static_mode = "-static" in args
        b = binaries.setdefault(out, {"binary": out, "static": [], "dynamic": [], "objects": []})
        skip = False
        for i, a in enumerate(args[1:], 1):
            if skip:
                skip = False
                continue
            if a == "-o":
                skip = True
                continue
            if a in RUNTIME_HINTS:
                runtime = True
            if a in ("-Wl,-Bstatic", "-Bstatic"):
                static_mode = True
            elif a in ("-Wl,-Bdynamic", "-Bdynamic"):
                static_mode = False
            elif a.startswith("-l:"):
                rel_ = "static" if a.endswith(".a") else "dynamic"
                b[rel_].append(a[3:])
                recs.append({"binary": out, "input": a[3:], "relation": rel_, "inventory": "build-metadata"})
            elif a.startswith("-l"):
                rel_ = "static" if static_mode else "dynamic"
                b[rel_].append(f"lib{a[2:]}")
                recs.append({"binary": out, "input": f"lib{a[2:]}", "relation": rel_, "inventory": "build-metadata"})
            elif a.endswith(".a"):
                b["static"].append(Path(a).name)
                recs.append({"binary": out, "input": Path(a).name, "relation": "static", "inventory": "build-metadata"})
            elif re.search(r"\.so(\.\d+)*$|\.dylib$", a):
                b["dynamic"].append(Path(a).name)
                recs.append({"binary": out, "input": Path(a).name, "relation": "dynamic",
                             "inventory": "build-metadata"})
            elif a.endswith(".o"):
                b["objects"].append(a)
                recs.append({"binary": out, "input": a, "relation": "object", "inventory": "build-metadata"})
    return recs, {"inventory": "build-metadata", "binaries": binaries, "runtimeLoadingPossible": runtime,
                  "staticVisible": True}


def from_readelf(text: str) -> tuple[list[dict], dict]:
    m = re.search(r"readelf\s+(?:-\S+\s+)*([^\s()]+)", text)
    binary = m.group(1) if m else "unknown"
    needed = re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", text)
    paths = re.findall(r"\((?:RUNPATH|RPATH)\)\s+Library r(?:un)?path: \[([^\]]+)\]", text)
    recs = [{"binary": binary, "input": n, "relation": "dynamic", "inventory": "elf-dynamic"} for n in needed]
    runtime = any(n.startswith("libdl.") for n in needed) or any("plugin" in p for p in paths)
    return recs, {"inventory": "elf-dynamic",
                  "binaries": {binary: {"binary": binary, "static": [], "dynamic": needed, "objects": []}},
                  "runtimeLoadingPossible": runtime, "staticVisible": False, "runpath": paths}


def exchange(raw: bytes, case: str) -> Exchange:
    text = raw.decode()
    recs, info = from_compile_db(json.loads(text)) if text.lstrip().startswith("[") else from_readelf(text)
    recs.sort(key=lambda r: (r["binary"] or "", r["relation"], r["input"]))
    notes = []
    if not info["staticVisible"]:
        notes.append("statically linked libraries leave no trace in the ELF dynamic section: take them from the "
                     "build inventory")
    if info["runtimeLoadingPossible"]:
        notes.append("the binary can load code at run time (dlopen): neither inventory lists those libraries; a "
                     "runtime inventory of the running process is needed")
    outcome = {"inventory": info["inventory"],
               "binaries": [{k: sorted(v) if isinstance(v, list) else v for k, v in b.items()}
                            for _, b in sorted(info["binaries"].items())],
               "staticVisible": info["staticVisible"], "runtimeLoadingPossible": info["runtimeLoadingPossible"],
               "notes": notes}
    if "runpath" in info:
        outcome["runpath"] = info["runpath"]
    return Exchange(normalized=recs, effect=None, outcome=outcome)


def live_check(env) -> LiveResult:
    banner = env.run("clang", "--version")
    version = re.search(r"clang version (\d+\.\d+\.\d+)", banner).group(1)
    fixture = json.loads((HERE / "fixtures/happy.compile_commands.json").read_text())
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        shutil.copytree(HERE / "live/src", work, dirs_exist_ok=True)
        entries = []
        for e in fixture:
            args = e["arguments"]
            if "-c" in args:
                frag = work / f"{e['output']}.json"
                env.run("clang", "-MJ", str(frag), *args[1:], cwd=work)
                entries.append(json.loads(frag.read_text().rstrip().rstrip(",")))
                if e["output"] == "fixparse.o":
                    env.run("ar", "rcs", "libfixparse.a", "fixparse.o", cwd=work)
            else:
                env.run(*args, cwd=work)  # the real link; Bear records it as below
                entries.append({"directory": str(work), "arguments": args, "file": e["file"],
                                "output": e["output"]})
        built = (work / "trd-pricer").is_file()
    return LiveResult(version=version, exchange=exchange(json.dumps(entries).encode(), "happy"),
                      detail={"compiler": banner.splitlines()[0], "linked": built,
                              "compileEntriesFrom": "clang -MJ"})


CONTRACT = Contract(
    id="T68",
    source_format="JSON Compilation Database (compile_commands.json, clang -MJ / Bear); GNU readelf --dynamic text",
    ontology=None,
    cases=[Case("happy", "fixtures/happy.compile_commands.json",
                "Three compile entries and a link entry for a synthetic trading pricer: libfixparse.a is linked "
                "statically, zlib dynamically; build metadata is the only inventory that shows the static archive."),
           Case("edge", "fixtures/edge.readelf.txt",
                "README acceptance: the ELF dynamic section of the Linux build lists five NEEDED libraries but not "
                "the static libfixparse.a, and libdl plus a plugin RUNPATH mean code can be loaded at run time; the "
                "outcome keeps the ELF inventory separate and says a runtime inventory is needed for dlopen "
                "targets. Reading the live process's maps needs the running Linux host.")],
    exchange=exchange,
    live=Live(kind="tool", version="21.0.0", check=live_check,
              note="local Apple clang 21.0.0 with -MJ and ar; links against the system zlib"),
    activation="Generate compile_commands.json with CMake (CMAKE_EXPORT_COMPILE_COMMANDS) or Bear for every "
               "release build, run readelf --dynamic on the shipped binaries, and feed both to the adapter; collect "
               "/proc/<pid>/maps from running hosts for dlopen'ed libraries.",
    upstream="Apple clang 21.0.0 (LLVM); JSON Compilation Database; GNU binutils readelf 2.42 output",
    license="Apache-2.0 WITH LLVM-exception (LLVM); GPL-3.0-or-later (GCC, binutils)",
)
