# T61 live check (Deephaven application mode): replay the happy fixture's update cycles into a keyed input table
# and record what Deephaven's own table listener reports, one JSON line per update cycle, in /tmp/t61.
import json
import os
import threading
import time
from importlib.metadata import version

from deephaven import dtypes as dht
from deephaven import input_table, new_table
from deephaven.column import long_col, string_col
from deephaven.execution_context import get_exec_ctx
from deephaven.table_listener import listen

OUT = "/tmp/t61"
os.makedirs(OUT, exist_ok=True)
COLS = ["Symbol", "Time", "Issuer", "PriceMinor"]
ticks = input_table(col_defs={"Symbol": dht.string, "Time": dht.string, "Issuer": dht.string,
                              "PriceMinor": dht.int64}, key_cols=["Symbol"])
cycles = []


def rows(d):
    if not d:
        return []
    n = len(d["Symbol"])
    out = [{c: (int(d[c][i]) if c == "PriceMinor" else str(d[c][i])) for c in COLS} for i in range(n)]
    return sorted(out, key=lambda r: r["Symbol"])


def on_update(update, is_replay):
    if is_replay:
        return
    cycles.append({"added": rows(update.added(COLS)), "removed": rows(update.removed(COLS)),
                   "modified": rows(update.modified(COLS)), "modifiedPrev": rows(update.modified_prev(COLS))})


handle = listen(ticks, on_update)
CTX = get_exec_ctx()  # the replay thread runs in the script's execution context


def table(rs):
    return new_table([string_col("Symbol", [r["Symbol"] for r in rs]), string_col("Time", [r["Time"] for r in rs]),
                      string_col("Issuer", [r["Issuer"] for r in rs]),
                      long_col("PriceMinor", [r["PriceMinor"] for r in rs])])


def replay():
    with CTX:
        _replay()


def _replay():
    time.sleep(5)
    with open("/data/happy.jsonl") as f:
        steps = [json.loads(line) for line in f if line.strip()]
    for s in steps:
        want = len(cycles) + 1
        upserts = s["added"] + s["modified"]
        if upserts and s["removed"]:
            raise RuntimeError("a fixture cycle mixes upserts and deletes")
        if upserts:
            ticks.add(table(upserts))
        else:
            ticks.delete(new_table([string_col("Symbol", [r["Symbol"] for r in s["removed"]])]))
        end = time.time() + 30
        while len(cycles) < want and time.time() < end:
            time.sleep(0.05)
    with open(f"{OUT}/deltas.jsonl", "w") as f:
        f.writelines(json.dumps({"step": i, **c}) + "\n" for i, c in enumerate(cycles, start=1))
    with open(f"{OUT}/version", "w") as f:
        f.write(version("deephaven-core"))
    open(f"{OUT}/done", "w").close()


threading.Thread(target=replay, daemon=True).start()
