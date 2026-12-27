"""Bridge to execute real RocksDB multi-buffer benchmarks using the compiled
instrumented RocksDB v10.10.1 binaries `working_version` and `working_version_mt`.
"""

from __future__ import annotations

import csv
import os
import re
import shutil
import statistics
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List


# Entries loaded, untimed, when the first phase has no writes and would otherwise query an empty tree.
PRELOAD_OPS = 1000

DEFAULT_BIN_CANDIDATES = [
    os.environ.get("MTB_BIN", ""),
    "/home/cc/LSMMemoryProfiling/bin/working_version",
    str(Path(__file__).resolve().parent.parent.parent / "LSMMemoryProfiling" / "bin" / "working_version"),
]

DEFAULT_MT_BIN_CANDIDATES = [
    os.environ.get("MTB_MT_BIN", ""),
    "/home/cc/LSMMemoryProfiling/bin/working_version_mt",
    str(Path(__file__).resolve().parent.parent.parent / "LSMMemoryProfiling" / "bin" / "working_version_mt"),
]


def _find_exec(candidates: List[str]) -> str | None:
    for cand in candidates:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def find_working_version_bin() -> str | None:
    return _find_exec(DEFAULT_BIN_CANDIDATES)


def find_working_version_mt_bin() -> str | None:
    return _find_exec(DEFAULT_MT_BIN_CANDIDATES)


BUFFER_FACTORY_IDS: Dict[str, int] = {
    "InSkip-L": 1,
    "V-Qsort":  2,
    "Hash-SL":  3,
    "Hash-LL":  4,
    "V-Qscan":  5,
    "V-Sorted": 6,
    "Link-L":   7,
    "Skip-L":   8,
    "Hash-V":   9,
    "Adapt":    10,
    "ART":      11,
    "B+-tree":  12,
}


def generate_synthetic_workload(path: Path, phases: List[Dict[str, Any]], entry_bytes: int = 128, selectivity: float = 0.001) -> List[int]:
    """Generate a compact KVBench/Tectonic-compatible workload.txt for interactive live demo runs."""
    val_len = max(8, entry_bytes - 16)
    val_str = "v" * val_len
    boundaries: List[int] = []
    total_ops = 0
    live_keys: List[str] = []
    key_counter = 0

    with path.open("w") as f:
        for ph in phases:
            ops = int(ph.get("ops", 5000))
            w = float(ph.get("writes", 1.0))
            pq = float(ph.get("pqs", 0.0))
            rq = float(ph.get("rqs", 0.0))
            s = max(1e-9, w + pq + rq)
            w_cut = round(100 * w / s)
            pq_cut = round(100 * (w + pq) / s)

            for i in range(ops):
                # 37 is coprime to 100: every 100 operations hold the exact mix, interleaved rather than in runs.
                slot = (i * 37) % 100
                if slot < w_cut or not live_keys:
                    if key_counter > 50 and (i % 5 == 0) and ph.get("allow_updates", False):
                        k = live_keys[(i * 37) % len(live_keys)]
                        f.write(f"U {k} {val_str}\n")
                    else:
                        k = f"pfx{key_counter % 100:02d}_{key_counter:09d}"
                        live_keys.append(k)
                        key_counter += 1
                        f.write(f"I {k} {val_str}\n")
                elif slot < pq_cut:
                    k = live_keys[(i * 131 + 7) % len(live_keys)]
                    f.write(f"Q {k}\n")
                else:
                    k_start = live_keys[(i * 73) % len(live_keys)]
                    f.write(f"SC {k_start} {max(1, round(selectivity * len(live_keys)))}\n")
                total_ops += 1
            boundaries.append(total_ops)
    return boundaries


def _percentile(sorted_vals: List[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round(q * (len(sorted_vals) - 1)))))
    return sorted_vals[idx]


def parse_stats_log(stats_path: Path, boundaries: List[int], phase_names: List[str]) -> List[Dict[str, Any]]:
    """Parse per-op nanosecond timings from stats.log into phase summaries."""
    latencies_by_phase: List[List[float]] = [[] for _ in boundaries]
    if not stats_path.exists():
        return []
    op_idx = 0
    phase_idx = 0
    with stats_path.open("r", errors="replace") as f:
        for line in f:
            parts = line.strip().split(":")
            if len(parts) != 2:
                continue
            try:
                ns = float(parts[1].strip())
            except ValueError:
                continue
            while phase_idx < len(boundaries) - 1 and op_idx >= boundaries[phase_idx]:
                phase_idx += 1
            latencies_by_phase[phase_idx].append(ns / 1000.0)
            op_idx += 1

    out = []
    for i, vals in enumerate(latencies_by_phase):
        vals_sorted = sorted(vals)
        total_s = sum(vals) / 1e6 if vals else 1e-6
        kops = (len(vals) / total_s) / 1000.0 if total_s > 0 else 0.0
        out.append({
            "phase": phase_names[i] if i < len(phase_names) else f"P{i+1}",
            "ops": len(vals),
            "throughput_kops": round(kops, 2),
            "mean_us": round(statistics.mean(vals_sorted), 2) if vals_sorted else 0.0,
            "p95_us": round(_percentile(vals_sorted, 0.95), 2),
            "p99_us": round(_percentile(vals_sorted, 0.99), 2),
        })
    return out


def parse_workload_log(wlog_path: Path) -> Dict[str, Any]:
    """Extract flush entries, level stats, and RocksDB tickers from workload.log."""
    if not wlog_path.exists():
        return {"flushes": 0, "avg_flush_entries": 0, "levels": {}, "tickers": {}}
    text = wlog_path.read_text(errors="replace")

    flush_matches = re.findall(r"flush finished info \[num_entries\]: (\d+)", text)
    flush_counts = [int(x) for x in flush_matches]
    # When multiple flushes occur, the last flush is typically a partial flush on DB::Close/LogTreeState.
    full_flushes = flush_counts[:-1] if len(flush_counts) > 1 else flush_counts

    # Parse last Level Stats block
    levels: Dict[str, Dict[str, int]] = {}
    last_lvl_idx = text.rfind("Level Stats:")
    if last_lvl_idx != -1:
        for m in re.finditer(r"Level:\s*(\d+),\s*Files:\s*(\d+),\s*Size:\s*(\d+)\s*bytes", text[last_lvl_idx:]):
            lvl = int(m.group(1))
            if lvl <= 6:
                levels[f"L{lvl}"] = {"files": int(m.group(2)), "bytes": int(m.group(3))}

    # Sum key RocksDB tickers across phases
    wanted_tickers = [
        "rocksdb.memtable.hit",
        "rocksdb.memtable.miss",
        "rocksdb.flush.write.bytes",
        "rocksdb.compact.read.bytes",
        "rocksdb.compact.write.bytes",
        "rocksdb.stall.micros",
    ]
    tickers: Dict[str, int] = {k: 0 for k in wanted_tickers}
    for tk in wanted_tickers:
        for m in re.finditer(rf"{re.escape(tk)}\s+COUNT:\s*(\d+)", text):
            tickers[tk] += int(m.group(1))

    return {
        "flushes": len(flush_counts),
        "avg_flush_entries": round(sum(full_flushes) / len(full_flushes), 1) if full_flushes else 0,
        "levels": levels,
        "tickers": tickers,
    }


def parse_adapt_selections(db_log_path: Path) -> List[str]:
    """Parse actual buffer transitions logged by DynamicMemtableFactory in ./db/LOG."""
    if not db_log_path.exists():
        return []
    text = db_log_path.read_text(errors="replace")
    return re.findall(r"\[DynamicMemtableFactory\] selected ([A-Za-z0-9_+-]+)", text)


def run_live_rocksdb_comparison(
    buffers: List[str],
    phases: List[Dict[str, Any]],
    buffer_mb: float = 2.0,
    entry_bytes: int = 128,
    bucket_count: int = 10_000,
    prefix_len: int = 5,
    low_pri: int = 0,
    wal: int = 0,
    size_ratio: int = 6,
    preallocation_entries: int = 0,
    common_prefix_len: int = 0,
    selectivity: float = 0.001,
) -> Dict[str, Any]:
    """Execute compiled `working_version` across requested buffers in isolated temp dirs."""
    bin_path = find_working_version_bin()
    if not bin_path:
        return {
            "available": False,
            "error": "Compiled RocksDB binary (bin/working_version) not found. Run scripts/rebuild.sh in LSMMemoryProfiling.",
        }

    scaled_phases = [{**ph, "ops": min(int(ph.get("ops", 5000)), 60000)} for ph in phases[:7]]
    preload = bool(scaled_phases) and float(scaled_phases[0].get("writes", 1.0)) <= 0
    if preload:
        scaled_phases.insert(0, {"name": "Load", "writes": 1.0, "pqs": 0.0, "rqs": 0.0, "ops": PRELOAD_OPS})

    results = []
    with tempfile.TemporaryDirectory(prefix="mtb_demo_") as tmpdir:
        tmp = Path(tmpdir)
        workload_path = tmp / "workload.txt"
        boundaries = generate_synthetic_workload(workload_path, scaled_phases, entry_bytes=entry_bytes, selectivity=selectivity)
        phase_names = [ph.get("name", f"P{i+1}") for i, ph in enumerate(scaled_phases)]
        boundaries_arg = ",".join(str(b) for b in boundaries[:-1])
        names_arg = ",".join(p.replace(",", " ") for p in phase_names)

        pages = max(16, int((buffer_mb * 1024 * 1024) / (4 * entry_bytes)))

        for idx, buf in enumerate(buffers):
            fid = BUFFER_FACTORY_IDS.get(buf)
            if fid is None:
                continue
            run_dir = tmp / f"{idx}_{buf.replace('+', 'plus').replace('-', '_')}"
            run_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(workload_path, run_dir / "workload.txt")

            cmd = [
                bin_path,
                "-d", "1",
                "--cc=0",
                "-T", str(size_ratio),
                "-P", str(pages),
                "-B", "4",
                "-E", str(entry_bytes),
                "-m", str(fid),
                "-H", str(bucket_count),
                "-X", str(prefix_len),
                "-A", str(preallocation_entries),
                f"--common_prefix_len={common_prefix_len}",
                "--lowpri", str(low_pri),
                "--wal", str(wal),
                "--stat=1",
            ]
            if boundaries_arg:
                cmd.extend([
                    f"--phase_boundaries={boundaries_arg}",
                    f"--phase_names={names_arg}",
                ])
            t0 = time.perf_counter()
            proc = subprocess.run(cmd, cwd=str(run_dir), capture_output=True, text=True, timeout=45)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)

            wlog_info = parse_workload_log(run_dir / "workload.log")
            phase_stats = parse_stats_log(run_dir / "stats.log", boundaries, phase_names)
            if preload:
                phase_stats = phase_stats[1:]
            adapt_seq = parse_adapt_selections(run_dir / "db" / "LOG") if buf == "Adapt" else []

            results.append({
                "buffer": buf,
                "factory_id": fid,
                "returncode": proc.returncode,
                "elapsed_ms": elapsed_ms,
                "flushes": wlog_info["flushes"],
                "avg_flush_entries": wlog_info["avg_flush_entries"],
                "levels": wlog_info["levels"],
                "tickers": wlog_info["tickers"],
                "adapt_selections": adapt_seq,
                "phases": phase_stats,
                "stderr_tail": "\n".join(proc.stderr.splitlines()[-4:]),
            })

    return {
        "available": True,
        "binary": bin_path,
        "total_ops": (boundaries[-1] if boundaries else 0) - (PRELOAD_OPS if preload else 0),
        "preload_ops": PRELOAD_OPS if preload else 0,
        "results": results,
    }


def run_live_knobs_comparison(buffer_mb: float = 0.25, size_ratio: int = 4) -> Dict[str, Any]:
    """Run live RocksDB comparison for low_pri=0 vs low_pri=1 to expose real level fullness & compaction."""
    phases = [{"name": "P1_BulkWrite", "writes": 1.0, "pqs": 0.0, "rqs": 0.0, "ops": 40000}]
    res0 = run_live_rocksdb_comparison(["InSkip-L"], phases, buffer_mb=buffer_mb, size_ratio=size_ratio, low_pri=0, wal=0)
    if not res0.get("available"):
        return res0
    res1 = run_live_rocksdb_comparison(["InSkip-L"], phases, buffer_mb=buffer_mb, size_ratio=size_ratio, low_pri=1, wal=0)
    return {
        "available": True,
        "low_pri_0": res0["results"][0],
        "low_pri_1": res1["results"][0],
    }


def run_live_multithread(
    buffers: List[str] | None = None,
    threads_list: List[int] | None = None,
    ops_per_thread: int = 2000,
    entry_bytes: int = 128,
) -> Dict[str, Any]:
    """Execute compiled `working_version_mt` across thread counts to showcase concurrency scalability."""
    mt_bin = find_working_version_mt_bin()
    if not mt_bin:
        return {"available": False, "error": "bin/working_version_mt not found."}

    buffers = buffers or ["InSkip-L", "V-Qscan", "B+-tree", "ART"]
    threads_list = threads_list or [1, 2, 4]
    val_str = "v" * max(8, entry_bytes - 16)

    rows = []
    with tempfile.TemporaryDirectory(prefix="mtb_mt_") as tmpdir:
        tmp = Path(tmpdir)
        for buf in buffers:
            fid = BUFFER_FACTORY_IDS.get(buf)
            if fid is None:
                continue
            per_thread_kops = {}
            for th in threads_list:
                run_dir = tmp / f"{buf.replace('+', 'p')}_t{th}"
                run_dir.mkdir(parents=True, exist_ok=True)
                for t_idx in range(th):
                    with (run_dir / f"shard_{t_idx}.txt").open("w") as f:
                        for i in range(ops_per_thread):
                            f.write(f"I t{t_idx}_k{i:07d} {val_str}\n")
                cmd = [
                    mt_bin,
                    "-d", "1",
                    "--cc=0",
                    "-T", "6",
                    "-P", "1024",
                    "-B", "4",
                    "-E", str(entry_bytes),
                    "-m", str(fid),
                    f"--threads={th}",
                    "--concurrent_memtable_write=1",
                    "--auto_concurrent_memtable_write=1",
                ]
                proc = subprocess.run(cmd, cwd=str(run_dir), capture_output=True, text=True, timeout=30)
                kops = 0.0
                tcsv = run_dir / "throughput.csv"
                if proc.returncode == 0 and tcsv.exists():
                    with tcsv.open() as f:
                        reader = list(csv.DictReader(f))
                        if reader:
                            kops = round(float(reader[-1]["ops_per_sec"]) / 1000.0, 2)
                per_thread_kops[str(th)] = kops
            rows.append({"buffer": buf, "factory_id": fid, "kops_by_threads": per_thread_kops})

    return {"available": True, "binary": mt_bin, "threads": threads_list, "results": rows}
