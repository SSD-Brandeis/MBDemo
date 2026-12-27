"""Analytical models, Adapt cost advisor, Tectonic spec builder, and
10-rule Practitioner Handbook for 'Mind the Buffer: Dissecting the LSM-Buffer Design Space'.

All formulas and guidelines strictly follow Sections 3, 5, and 6 of the paper (PVLDB 2026).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List


BUFFERS: List[Dict[str, Any]] = [
    {"id": "V-Qsort",  "factory_id": 2,  "family": "Vector",      "label": "Sort-on-Query Vector",    "default_in": "RocksDB/Speedb", "is_new": False},
    {"id": "V-Qscan",  "factory_id": 5,  "family": "Vector",      "label": "Scan-on-Query Vector",    "default_in": "Proposed",       "is_new": True},
    {"id": "V-Sorted", "factory_id": 6,  "family": "Vector",      "label": "Sorted Vector",           "default_in": "Proposed",       "is_new": True},
    {"id": "Link-L",   "factory_id": 7,  "family": "List",        "label": "Sorted Doubly Linked-List","default_in": "Baseline",      "is_new": False},
    {"id": "Skip-L",   "factory_id": 8,  "family": "Skip-List",   "label": "Classical Skip-List",     "default_in": "Baseline",       "is_new": False},
    {"id": "InSkip-L", "factory_id": 1,  "family": "Skip-List",   "label": "Inline Skip-List",        "default_in": "RocksDB Default","is_new": False},
    {"id": "Hash-SL",  "factory_id": 3,  "family": "Hash-Hybrid", "label": "Hash Skip-List",          "default_in": "RocksDB",        "is_new": False},
    {"id": "Hash-LL",  "factory_id": 4,  "family": "Hash-Hybrid", "label": "Hash Linked-List",        "default_in": "RocksDB",        "is_new": False},
    {"id": "Hash-V",   "factory_id": 9,  "family": "Hash-Hybrid", "label": "Hash Vector",             "default_in": "Proposed",       "is_new": True},
    {"id": "B+-tree",  "factory_id": 12, "family": "Tree",        "label": "Concurrent B+-tree",      "default_in": "Proposed Eval",  "is_new": False},
    {"id": "ART",      "factory_id": 11, "family": "Tree",        "label": "Adaptive Radix Tree",     "default_in": "Proposed Eval",  "is_new": False},
]


def expected_skiplist_extra_levels(b: float) -> float:
    """Expected extra express-lane pointers E[l - 1] = 1 / (b - 1) for branching factor b."""
    return 1.0 / max(b - 1.0, 0.1)


def compute_buffer_capacities(
    buffer_mb: float = 64.0,
    entry_bytes: int = 128,
    pointer_bytes: int = 8,
    meta_bytes: float = 13.5,
    bucket_count: int = 100_000,
    prefix_len: int = 6,
    branching_b: int = 4,
    lmax: int = 12,
    total_entries_m: float = 80.0,
    page_bytes: int = 4096,
) -> Dict[str, Any]:
    """Compute usable entry capacity K^i, metadata overhead %, and flush I/Os (§3.1–3.7).

    Calibrated against empirical RocksDB v10.10.1 measurements (fig6a.csv / Fig. 6):
    RocksDB's internal key sequence/type + Arena padding contributes ~13.5 B/entry;
    B+-tree averages ~75% node occupancy (~12.2 B/entry) and ART averages ~35.5 B/entry
    across N4/N16/N48/N256 nodes; hash-hybrids reserve bucket pointers + Arena bucket headers.
    """
    M = buffer_mb * 1024.0 * 1024.0
    E = float(entry_bytes)
    p = float(pointer_bytes)
    c = float(meta_bytes)
    H = float(bucket_count)
    el_minus_1 = expected_skiplist_extra_levels(float(branching_b))
    B_per_page = max(1.0, page_bytes / E)
    N = total_entries_m * 1e6

    splice_bytes = 2.0 * (lmax + 2.0) * p + 8.0
    btree_node_overhead = 12.2
    art_avg_overhead = 35.5

    per_entry_bytes = {
        "V-Qsort":  E + p + c,
        "V-Qscan":  E + p + c,
        "V-Sorted": E + p + c,
        "Link-L":   E + 2.0 * p + c,
        "Skip-L":   E + p * (3.5 + el_minus_1) + c,
        "InSkip-L": E + p * (2.5 + el_minus_1) + c,
        "Hash-SL":  E + p * (7.05 + el_minus_1) + c,
        "Hash-LL":  E + p * 3.15 + c,
        "Hash-V":   E + p * 2.52 + c,
        "B+-tree":  E + c + btree_node_overhead,
        "ART":      E + art_avg_overhead + c,
    }
    fixed_bytes = {
        "V-Qsort":  0.0,
        "V-Qscan":  0.0,
        "V-Sorted": 0.0,
        "Link-L":   0.0,
        "Skip-L":   0.0,
        "InSkip-L": splice_bytes,
        "Hash-SL":  H * p,
        "Hash-LL":  H * p,
        "Hash-V":   H * p,
        "B+-tree":  0.0,
        "ART":      0.0,
    }

    rows = []
    for meta in BUFFERS:
        bid = meta["id"]
        usable_M = max(0.0, M - fixed_bytes[bid])
        k_cap = int(math.floor(usable_M / per_entry_bytes[bid])) if usable_M > 0 else 0
        raw_payload = k_cap * E
        overhead_bytes = max(0.0, M - raw_payload)
        overhead_pct = min(100.0, (overhead_bytes / M) * 100.0) if M > 0 else 100.0
        flush_ios = (N * E * B_per_page) / max(1.0, raw_payload) if k_cap > 0 else float("inf")
        rows.append({
            "id": bid,
            "family": meta["family"],
            "label": meta["label"],
            "is_new": meta["is_new"],
            "capacity_entries": k_cap,
            "usable_data_mb": round(raw_payload / (1024.0 * 1024.0), 3),
            "overhead_mb": round(overhead_bytes / (1024.0 * 1024.0), 3),
            "overhead_pct": round(overhead_pct, 2),
            "fixed_table_kb": round(fixed_bytes[bid] / 1024.0, 2),
            "flush_ios_millions": round(flush_ios / 1e6, 3) if math.isfinite(flush_ios) else None,
            "flush_blocked": k_cap == 0,
        })

    # 2D (X, H) Prefix-Hash Design Space (§3.4, Fig. 3B)
    domain_D = 128.0
    k_vec = M / (E + p + c)
    x_vals = [1, 2, 3, 4, 5, 6, 7, 8]
    h_vals = [1, 100, 1_000, 10_000, 100_000, 1_000_000]
    heatmap = []
    for h in h_vals:
        row_cells = []
        for x in x_vals:
            eff_buckets = min(float(h), domain_D ** x)
            kappa = max(1.0, k_vec / max(1.0, eff_buckets))
            bucket_mem_ratio = (h * p) / M
            penalty = 12.0 * bucket_mem_ratio if bucket_mem_ratio >= 0.5 else 0.0
            access_cost = round(math.log2(kappa) + penalty, 2)
            regime = "H < D^X (limited buckets)" if h < (domain_D ** x) else (
                "H = D^X (saturated)" if abs(h - domain_D ** x) < 1 else "H > D^X (small prefix)"
            )
            row_cells.append({
                "x": x,
                "h": h,
                "kappa": round(kappa, 2),
                "access_cost": access_cost,
                "regime": regime,
            })
        heatmap.append(row_cells)

    return {
        "params": {
            "buffer_mb": buffer_mb,
            "entry_bytes": entry_bytes,
            "pointer_bytes": pointer_bytes,
            "meta_bytes": meta_bytes,
            "bucket_count": bucket_count,
            "prefix_len": prefix_len,
        },
        "buffers": rows,
        "prefix_hash_heatmap": {
            "x_values": x_vals,
            "h_values": h_vals,
            "grid": heatmap,
        },
    }


def analyze_lsm_knobs(
    low_pri: int = 0,
    disable_wal: int = 1,
    buffer_mb: float = 64.0,
    size_ratio: int = 6,
    hardware: str = "SSD",
) -> Dict[str, Any]:
    """Model level fullness and compaction debt for InSkip-L from Fig. 15A–E & §5.3."""
    if low_pri == 0 and disable_wal == 1:
        levels = {"L0": 0.93, "L1": 4.74, "L2": 4.32, "L3": 2.19, "L4": 0.00}
        debt_gb = 2.50
        write_gain = 1.18
        rq_penalty = 0.31
    elif low_pri == 0 and disable_wal == 0:
        levels = {"L0": 0.38, "L1": 3.37, "L2": 3.07, "L3": 2.43, "L4": 0.00}
        debt_gb = 2.40
        write_gain = 1.07
        rq_penalty = 0.22
    elif low_pri == 1 and disable_wal == 1:
        levels = {"L0": 0.38, "L1": 1.04, "L2": 1.05, "L3": 1.04, "L4": 0.30}
        debt_gb = 0.006
        write_gain = 1.00
        rq_penalty = 0.02
    else:
        levels = {"L0": 0.93, "L1": 1.02, "L2": 1.03, "L3": 1.03, "L4": 0.30}
        debt_gb = 0.005
        write_gain = 0.91
        rq_penalty = 0.00

    hw_scale = {"HDD": 0.12, "SSD": 1.0, "NVMe": 2.45}.get(hardware, 1.0)
    size_ratio_penalty = 1.0 - 0.045 * max(0, size_ratio - 2)
    stall_reduction_pct = round(min(97.0, 97.0 * (math.log2(max(2.0, buffer_mb)) - 1.0) / 6.0), 1)
    compaction_tail_mult = round(1.0 + 12.0 * (buffer_mb - 2.0) / 126.0, 2)

    base_ins_kops = 140.0 * hw_scale * write_gain * size_ratio_penalty
    base_pq_kops = (1.6 if hardware == "SSD" else (0.19 if hardware == "HDD" else 14.5)) * (1.0 - 0.4 * rq_penalty)

    return {
        "knobs": {
            "low_pri": low_pri,
            "disable_wal": disable_wal,
            "buffer_mb": buffer_mb,
            "size_ratio": size_ratio,
            "hardware": hardware,
        },
        "level_fullness": levels,
        "compaction_debt_gb": debt_gb,
        "belly_lsm": low_pri == 0,
        "stall_reduction_pct": stall_reduction_pct,
        "compaction_tail_multiplier": compaction_tail_mult,
        "estimated_kops": {
            "V-Qscan_insert": round(base_ins_kops * 1.38, 1),
            "InSkip-L_insert": round(base_ins_kops * 0.95, 1),
            "Hash-V_insert": round(base_ins_kops * 0.72, 1),
            "V-Qsort_pq": round(base_pq_kops * 0.18, 2),
            "InSkip-L_pq": round(base_pq_kops * 1.00, 2),
            "Hash-LL_pq": round(base_pq_kops * 1.25, 2),
        },
    }


def adapt_select_buffer(
    write_ratio: float,
    pq_ratio: float,
    rq_ratio: float,
    n_entries: int = 524_288,
    bucket_count: int = 100_000,
    has_prefix: bool = True,
) -> Dict[str, Any]:
    """Mirror Adapt's C++ WorkloadMonitor::SelectMemtableType cost model (§3.6 & workload_monitor.h)."""
    n = max(2.0, float(n_entries))
    B = max(1.0, float(bucket_count))
    logn = math.log2(n)
    log_kappa = math.log2(max(2.0, n / B))

    # Candidate set matches DynamicMemtableFactory (InSkip-L, V-Qscan, Hash-LL, Hash-SL, Hash-V).
    costs: Dict[str, float] = {
        "InSkip-L": write_ratio * logn + pq_ratio * logn + rq_ratio * logn,
        "V-Qscan":  write_ratio * 1.0  + pq_ratio * (n / 2.0) + rq_ratio * (n * logn),
    }
    if has_prefix:
        costs["Hash-LL"] = write_ratio * logn + pq_ratio * log_kappa + rq_ratio * (n * logn)
        costs["Hash-SL"] = write_ratio * logn * 1.02 + pq_ratio * log_kappa + rq_ratio * (n * logn)
        costs["Hash-V"]  = write_ratio * (n * logn) + pq_ratio * log_kappa + rq_ratio * (n * logn)

    winner = min(costs.items(), key=lambda kv: kv[1])[0]
    return {
        "selected": winner,
        "costs": {k: round(v, 3) for k, v in sorted(costs.items(), key=lambda kv: kv[1])},
    }


DEFAULT_SEVEN_PHASES = [
    {"name": "P1: Bulk Load",         "writes": 1.00, "pqs": 0.00, "rqs": 0.00, "ops": 80_000},
    {"name": "P2: Point-Query Burst", "writes": 0.01, "pqs": 0.99, "rqs": 0.00, "ops": 10_000},
    {"name": "P3: Update-Heavy",      "writes": 0.98, "pqs": 0.02, "rqs": 0.00, "ops": 10_000},
    {"name": "P4: Read-Heavy",        "writes": 0.01, "pqs": 0.99, "rqs": 0.00, "ops": 10_000},
    {"name": "P5: Insert+Delete",     "writes": 1.00, "pqs": 0.00, "rqs": 0.00, "ops": 10_000},
    {"name": "P6: Short-RQ Burst",    "writes": 0.01, "pqs": 0.00, "rqs": 0.99, "ops": 5_000},
    {"name": "P7: Re-Ingestion",      "writes": 1.00, "pqs": 0.00, "rqs": 0.00, "ops": 10_000},
]

PRESET_WORKLOADS: Dict[str, List[Dict[str, Any]]] = {
    "setup7": DEFAULT_SEVEN_PHASES,
    "write_read_write": [
        {"name": "P1: Ingest",     "writes": 1.00, "pqs": 0.00, "rqs": 0.00, "ops": 15_000},
        {"name": "P2: PQ Burst",   "writes": 0.05, "pqs": 0.95, "rqs": 0.00, "ops": 10_000},
        {"name": "P3: Re-Ingest",  "writes": 0.95, "pqs": 0.05, "rqs": 0.00, "ops": 15_000},
    ],
    "scan_shift": [
        {"name": "P1: Load",       "writes": 1.00, "pqs": 0.00, "rqs": 0.00, "ops": 12_000},
        {"name": "P2: Short RQs",  "writes": 0.10, "pqs": 0.00, "rqs": 0.90, "ops": 4_000},
        {"name": "P3: Mixed PQs",  "writes": 0.20, "pqs": 0.80, "rqs": 0.00, "ops": 8_000},
    ],
}


def build_tectonic_spec(
    phases: List[Dict[str, Any]] | None = None,
    entry_bytes: int = 128,
    key_bytes: int = 16,
) -> Dict[str, Any]:
    """Generate a Tectonic-compatible multi-phase workload JSON specification."""
    phases = phases or DEFAULT_SEVEN_PHASES
    val_len = max(8, entry_bytes - key_bytes)
    groups = []
    for idx, ph in enumerate(phases):
        total = max(1, int(ph.get("ops", 5000)))
        w = float(ph.get("writes", 0.0))
        pq = float(ph.get("pqs", 0.0))
        rq = float(ph.get("rqs", 0.0))
        denom = max(1e-9, w + pq + rq)
        n_ins = int(round(total * (w / denom)))
        n_pq = int(round(total * (pq / denom)))
        n_rq = max(0, total - n_ins - n_pq)

        group: Dict[str, Any] = {"name": ph.get("name", f"Phase_{idx+1}")}
        if n_ins > 0:
            group["inserts"] = {
                "op_count": n_ins,
                "key": {"uniform": {"len": key_bytes}},
                "val": {"uniform": {"len": val_len}},
            }
        if n_pq > 0:
            group["point_queries"] = {
                "op_count": n_pq,
                "selection": {"uniform": {"min": 0, "max": 1}},
            }
        if n_rq > 0:
            group["range_queries"] = {
                "op_count": n_rq,
                "selectivity": 0.001,
                "selection": {"uniform": {"min": 0, "max": 1}},
            }
        groups.append(group)

    return {
        "character_set": "alphanumeric",
        "sections": [{"groups": groups}],
    }


def simulate_shifting_workload(
    phases: List[Dict[str, Any]] | None = None,
    buffer_mb: float = 64.0,
    bucket_count: int = 100_000,
    has_prefix: bool = True,
) -> Dict[str, Any]:
    """Simulate a multi-phase shifting workload comparing Adapt vs static baselines (Fig. 20–21)."""
    phases = phases or DEFAULT_SEVEN_PHASES
    n_entries = int((buffer_mb * 1024 * 1024) / 144)

    def phase_perf(buf: str, w: float, pq: float, rq: float) -> Dict[str, float]:
        if w >= 0.90 and pq == 0.0 and rq == 0.0:
            tput_map = {"V-Qscan": 1.15, "V-Qsort": 1.14, "InSkip-L": 0.80, "Hash-LL": 0.52, "Hash-V": 0.65, "B+-tree": 0.78, "ART": 0.74}
            p99_map  = {"V-Qscan": 8.1,  "V-Qsort": 8.4,  "InSkip-L": 11.8, "Hash-LL": 19.5, "Hash-V": 15.0, "B+-tree": 12.2, "ART": 13.0}
        elif w >= 0.85 and pq > 0.0:
            # Interleaved writes + small PQ fraction (e.g., P3 98%W/2%PQ): V-Qsort snapshot-sorts on PQs
            tput_map = {"V-Qscan": 0.88, "V-Qsort": 0.06, "InSkip-L": 0.78, "Hash-LL": 0.84, "Hash-V": 0.86, "B+-tree": 0.76, "ART": 0.75}
            p99_map  = {"V-Qscan": 640.0,"V-Qsort": 14500.0,"InSkip-L": 570.1,"Hash-LL": 510.0,"Hash-V": 490.0,"B+-tree": 610.0,"ART": 630.0}
        elif pq >= 0.70:
            tput_map = {"V-Qscan": 0.04, "V-Qsort": 0.002,"InSkip-L": 0.42, "Hash-LL": 0.64, "Hash-V": 0.59, "B+-tree": 0.40, "ART": 0.43}
            p99_map  = {"V-Qscan": 12500.0,"V-Qsort": 45000.0,"InSkip-L": 5305.2,"Hash-LL": 1572.4,"Hash-V": 610.0,"B+-tree": 1620.0,"ART": 1490.0}
        elif rq >= 0.50:
            tput_map = {"V-Qscan": 0.08, "V-Qsort": 0.06, "InSkip-L": 0.31, "Hash-LL": 0.14, "Hash-V": 0.17, "B+-tree": 0.29, "ART": 0.25}
            p99_map  = {"V-Qscan": 28000.0,"V-Qsort": 34000.0,"InSkip-L": 11863.1,"Hash-LL": 19500.0,"Hash-V": 17000.0,"B+-tree": 12400.0,"ART": 13500.0}
        else:
            tput_map = {"V-Qscan": 0.28, "V-Qsort": 0.05, "InSkip-L": 0.55, "Hash-LL": 0.58, "Hash-V": 0.61, "B+-tree": 0.52, "ART": 0.54}
            p99_map  = {"V-Qscan": 1200.0,"V-Qsort": 8500.0,"InSkip-L": 620.0,"Hash-LL": 510.0,"Hash-V": 490.0,"B+-tree": 650.0,"ART": 610.0}
        return {
            "throughput_mops": tput_map.get(buf, 0.5),
            "p99_us": p99_map.get(buf, 1000.0),
        }

    timeline = []
    prev_buf = "InSkip-L"
    transitions = 0
    for idx, ph in enumerate(phases):
        w = float(ph.get("writes", 0.0))
        pq = float(ph.get("pqs", 0.0))
        rq = float(ph.get("rqs", 0.0))
        tot = max(1e-9, w + pq + rq)
        w, pq, rq = w / tot, pq / tot, rq / tot

        decision = adapt_select_buffer(w, pq, rq, n_entries=n_entries, bucket_count=bucket_count, has_prefix=has_prefix)
        chosen = decision["selected"]
        if idx > 0 and chosen != prev_buf:
            transitions += 1
        adapt_perf = phase_perf(chosen, w, pq, rq)
        inskip_perf = phase_perf("InSkip-L", w, pq, rq)
        vqsort_perf = phase_perf("V-Qsort", w, pq, rq)
        prev_buf = chosen

        timeline.append({
            "phase": ph.get("name", f"P{idx+1}"),
            "mix": {"writes": round(w, 2), "pqs": round(pq, 2), "rqs": round(rq, 2)},
            "adapt_buffer": chosen,
            "adapt_throughput_mops": adapt_perf["throughput_mops"],
            "adapt_p99_us": adapt_perf["p99_us"],
            "inskip_throughput_mops": inskip_perf["throughput_mops"],
            "inskip_p99_us": inskip_perf["p99_us"],
            "vqsort_throughput_mops": vqsort_perf["throughput_mops"],
            "top_costs": list(decision["costs"].items())[:4],
        })

    avg_adapt = sum(x["adapt_throughput_mops"] for x in timeline) / len(timeline)
    avg_inskip = sum(x["inskip_throughput_mops"] for x in timeline) / len(timeline)
    return {
        "transitions": transitions,
        "avg_adapt_mops": round(avg_adapt, 3),
        "avg_inskip_mops": round(avg_inskip, 3),
        "speedup_vs_default": round(avg_adapt / max(1e-6, avg_inskip), 2),
        "timeline": timeline,
    }


def diagnose_handbook(params: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate all 10 Practitioner Handbook guidelines (§6) for a given configuration."""
    buffer_id = params.get("buffer", "InSkip-L")
    buffer_mb = float(params.get("buffer_mb", 64))
    write_pct = float(params.get("write_pct", 80))
    pq_pct = float(params.get("pq_pct", 15))
    rq_pct = float(params.get("rq_pct", 5))
    shifting = bool(params.get("shifting", False))
    allocation = params.get("allocation", "static")
    low_pri = int(params.get("low_pri", 0))
    bucket_count = int(params.get("bucket_count", 100_000))

    findings = []
    if buffer_mb <= 1.0 and buffer_id.startswith("Hash-"):
        findings.append({
            "rule": "#2 & TA-I (Low Memory)",
            "severity": "critical",
            "message": f"{buffer_id} with {buffer_mb} MB buffer leads to frequent flushes and superfluous I/Os because bucket-pointer array ({round(bucket_count*8/1024,1)} KB) consumes most/all buffer space. Switch to V-Qscan or InSkip-L.",
        })
    if buffer_id == "V-Qsort" and (pq_pct >= 5 or rq_pct >= 5):
        findings.append({
            "rule": "#6 (V-Qsort Query Penalty)",
            "severity": "warning",
            "message": "V-Qsort sorts a full snapshot on every PQ/RQ (up to 705x slower PQs at 128 MB). Switch to V-Qscan (for PQs) or InSkip-L / Hash-V.",
        })
    if allocation == "dynamic" and buffer_id.startswith("V-"):
        findings.append({
            "rule": "#7 (Static Vector Allocation)",
            "severity": "warning",
            "message": "Dynamic vector resizing causes 1.2x p100 tail write-latency spikes. Set count = K^vec for static pre-allocation.",
        })
    if low_pri == 0:
        findings.append({
            "rule": "#8 (Compaction Debt)",
            "severity": "info",
            "message": "low_pri=0 boosts ingestion (~18%) but overfills L1–L3 ('belly LSM') up to ~2.5 GB compaction debt. Enable low_pri=1 if predictable query/tail latency is required.",
        })
    if shifting and buffer_id != "Adapt":
        findings.append({
            "rule": "#10 & #4 (Shifting Workloads)",
            "severity": "recommendation",
            "message": "Under shifting workloads, Adapt automatically switches buffers at flush boundaries without overhead; InSkip-L is the safest static fallback.",
        })

    if shifting:
        rec = "Adapt"
        reason = "Guideline #10: Dynamically switches across V-Qscan, Hash-LL/Hash-V, and InSkip-L on workload shifts."
    elif write_pct >= 85:
        rec = "V-Qscan"
        reason = "Guidelines #1–#3: Highest write throughput, lowest 15% metadata overhead, and fewest flushes/compactions."
    elif rq_pct >= 25:
        rec = "InSkip-L"
        reason = "Guideline #4 & §5.1: Avoids hash-hybrid snapshot sorting overhead across both short and long range queries."
    elif pq_pct >= 30 and buffer_mb >= 16:
        rec = "Hash-V"
        reason = "Guideline #5: Lowest memory footprint among hash-hybrids while accelerating point queries and short prefixed scans."
    else:
        rec = "InSkip-L"
        reason = "Guideline #4: Best balanced trade-off across mixed operations and moderate memory budgets."

    return {
        "recommended_buffer": rec,
        "reason": reason,
        "findings": findings,
        "handbook_rules": [
            "1. V-Qscan is preferred for write-intensive workloads.",
            "2. Use vector-variants for memory-constrained environments (~15% overhead).",
            "3. Vector-variants minimize flushes, compactions, and data movement.",
            "4. InSkip-L is the safest static buffer for unpredictable/shifting workloads.",
            "5. Use hash-hybrids (especially Hash-V) for PQ/short-RQ workloads with sufficient RAM.",
            "6. Avoid V-Qsort when PQs or RQs are present (snapshot sorting bottleneck).",
            "7. Use static vector allocation (count = K^vec) to eliminate resizing spikes.",
            "8. Set low_pri=1 to avoid 'belly LSM' compaction debt and future write stalls.",
            "9. Use larger buffers (within compaction tail budget) to improve node/hash latency.",
            "10. For shifting workloads, Adapt outperforms any single static buffer.",
        ],
    }
