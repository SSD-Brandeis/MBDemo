"""Build static/results.js, the finished RocksDB runs that the page shows, from the CSV files in results/.

Every number comes from the CSV files, which hold one row per run, phase and operation type.
flushes and moved_bytes (all bytes written to and read from storage) belong to the whole run and are the same in all of its rows.
p99_ns is the p99 of one run. The page shows the average of the runs' p99, not a p99 over all runs.
A file may lack these three columns.
Run `python3 demo/build_results.py` after changing them; tests/test_demo.py fails if results.js is out of date.
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any, Callable, Dict, List

DEMO_DIR = Path(__file__).resolve().parent
RESULTS_JS = DEMO_DIR / "static" / "results.js"

# Text only. The key is the scenario's index in the page, and x gives the label of each phase in the CSV file.
SCENARIOS: Dict[str, Dict[str, Any]] = {
    "0": {
        "csv": "scenario1.csv",
        "x": {"inserts only": "Inserts only", "90% insert / 10% point query": "10% PQ"},
        # Every workload is a run of its own, so the times have no meaningful total.
        "separate": True,
    },
    "1": {
        "csv": "scenario2.csv",
        "x": {"P1": "P1: inserts", "P2": "P2: 10% PQ", "P3": "P3: inserts", "P4": "P4: 5% RQ", "P5": "P5: inserts"},
        "xTitle": "workload phase",
    },
    "start": {
        "csv": "start.csv",
        "x": {
            "P1": "P1: inserts", "P2": "P2: 10% PQ", "P3": "P3: updates", "P4": "P4: 10% PQ",
            "P5": "P5: ins+del", "P6": "P6: 5% RQ", "P7": "P7: inserts",
        },
        "xTitle": "workload phase",
    },
}


def mean(values: List[float]) -> float:
    return math.fsum(values) / len(values)


def only(rows: List[Dict[str, str]], column: str) -> str:
    """The value that all rows share, so that runs with different setups are never averaged."""
    values = {row[column] for row in rows}
    if len(values) != 1:
        raise ValueError(f"{column} differs between runs: {sorted(values)}")
    return values.pop()


def kops_label(value: float) -> float:
    return round(value, 1) if value >= 1 else float(f"{value:.2g}")


def latencies(rows: List[Dict[str, str]], phases: List[str], nanos: Callable[[Dict[str, str]], float]) -> Dict[str, Dict[str, List[Any]]]:
    """Microseconds by operation type, buffer and phase, averaged over the runs. None if a phase lacks the operation."""
    runs: Dict[str, Dict[str, Dict[str, List[float]]]] = {}
    for row in rows:
        by_phase = runs.setdefault(row["op"], {}).setdefault(row["buffer"], {phase: [] for phase in phases})
        by_phase[row["phase"]].append(nanos(row) / 1000)
    return {op: {buf: [float(f"{mean(v):.3g}") if v else None for v in by_phase.values()] for buf, by_phase in bufs.items()} for op, bufs in runs.items()}


def whole_run(rows: List[Dict[str, str]], column: str, phases: List[str], separate: bool, unit: float = 1) -> Dict[str, Any]:
    """A value of the whole run, averaged over the runs. A list with one value per workload if every workload is a run of its own."""
    values: Dict[str, Dict[str, Dict[str, int]]] = {}
    for row in rows:
        by_repeat = values.setdefault(row["buffer"], {}).setdefault(row["phase"] if separate else "", {})
        if by_repeat.setdefault(row["repeat"], int(row[column])) != int(row[column]):
            raise ValueError(f"the rows of one run have different values of {column}: {row}")
    means = {buf: {part: float(f"{mean(list(by_repeat.values())) / unit:.3g}") for part, by_repeat in parts.items()} for buf, parts in values.items()}
    return {buf: [parts[phase] for phase in phases] if separate else parts[""] for buf, parts in means.items()}


def run_counts(runs: Dict[str, int]) -> str:
    """For example "3 runs", or "3 runs (V-Qsort: 1)" if some buffers have another number of runs."""
    counts = list(runs.values())
    usual = max(set(counts), key=counts.count)
    others = ", ".join(f"{buf}: {n}" for buf, n in runs.items() if n != usual)
    return f"{usual} run{'s' if usual > 1 else ''}" + (f" ({others})" if others else "")


def summarize(text: Dict[str, Any], rows: List[Dict[str, str]]) -> Dict[str, Any]:
    # Operations and nanoseconds by buffer, phase and repeat.
    cells: Dict[str, Dict[str, Dict[str, List[int]]]] = {}
    for row in rows:
        cell = cells.setdefault(row["buffer"], {}).setdefault(row["phase"], {}).setdefault(row["repeat"], [0, 0])
        cell[0] += int(row["ops"])
        cell[1] += int(row["total_ns"])
    phases = text["x"]
    ops = {}
    for phase in phases:
        found = {cell[0] for by_phase in cells.values() for cell in by_phase[phase].values()}
        if len(found) != 1:
            raise ValueError(f"the runs of {phase} have different numbers of operations: {sorted(found)}")
        ops[phase] = found.pop()
    if any(set(by_phase) != set(phases) for by_phase in cells.values()):
        raise ValueError("the buffers have different phases")
    out: Dict[str, Any] = {
        "kops": {buf: [kops_label(mean([n / ns * 1e6 for n, ns in cells[buf][phase].values()])) for phase in phases] for buf in cells},
        "latency": latencies(rows, list(phases), lambda row: int(row["total_ns"]) / int(row["ops"])),
    }
    out["knobs"] = {name: json.loads(only(rows, column)) for name, column in (("M", "M_MB"), ("E", "E_bytes"), ("H", "H"), ("T", "T"))}
    out["knobs"]["N"] = max(ops.values()) if text.get("separate") else sum(ops.values())
    for tail in ("p95", "p99"):
        if f"{tail}_ns" in rows[0]:
            out[tail] = latencies(rows, list(phases), lambda row: int(row[f"{tail}_ns"]))
    if "flushes" in rows[0]:
        out["flushes"] = whole_run(rows, "flushes", list(phases), bool(text.get("separate")))
    if "moved_bytes" in rows[0]:
        out["moved"] = whole_run(rows, "moved_bytes", list(phases), bool(text.get("separate")), 1e9)
    setup = (
        f"M = {only(rows, 'M_MB')} MB, E = {only(rows, 'E_bytes')} B, "
        f"H = {int(only(rows, 'H')):,}, T = {only(rows, 'T')}"
    )
    only(rows, "low_pri")  # 0, the RocksDB default: recorded in the result files, not shown
    if text.get("separate"):
        if len(set(ops.values())) != 1:
            raise ValueError("the workloads have different numbers of operations")
        # Fastest first on the first workload.
        out["kops"] = dict(sorted(out["kops"].items(), key=lambda item: -item[1][0]))
        first, *others = [(label, run_counts({buf: len(cells[buf][phase]) for buf in cells})) for phase, label in phases.items()]
        differ = ", ".join(f"{label}: {count}" for label, count in others if count != first[1])
        tails = " and ".join(tail for tail in ("p95", "p99") if tail in out)
        runs = first[1] + (f" ({differ})" if differ else "")
        return out | {"separate": True, "runs": runs + (f", {tails} per run" if tails else ""), "setup": f"{setup}, {next(iter(ops.values())) / 1e3:g}K operations per workload"}
    repeats = {tuple(sorted(by_repeat)) for by_phase in cells.values() for by_repeat in by_phase.values()}
    if len(repeats) != 1:
        raise ValueError("the buffers have different runs")
    names = repeats.pop()
    out["total"] = {buf: round(mean([sum(cells[buf][phase][r][1] for phase in phases) / 1e9 for r in names]), 1) for buf in cells}
    return out | {"runs": f"mean of {len(names)} runs" + (", p99 per run" if "p99" in out else ""), "setup": f"{setup}, {sum(ops.values()) / 1e6:g}M operations"}


def build() -> str:
    out = {}
    for key, text in SCENARIOS.items():
        with (DEMO_DIR / "results" / text["csv"]).open(newline="") as f:
            data = summarize(text, list(csv.DictReader(f)))
        out[key] = {"x": list(text["x"].values()), "xTitle": text.get("xTitle", "")} | data
    return (
        "// Generated by build_results.py from the CSV files in demo/results. Do not edit.\n"
        f"window.RESULTS = {json.dumps(out, indent=2, ensure_ascii=False)};\n"
    )


if __name__ == "__main__":
    RESULTS_JS.write_text(build(), encoding="utf-8")
    print(f"wrote {RESULTS_JS}")
