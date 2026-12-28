"""Unit and integration tests for the BufferBench demo."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

DEMO_DIR = Path(__file__).resolve().parent.parent / "demo"
sys.path.insert(0, str(DEMO_DIR))

from analytical_model import (  # noqa: E402
    analyze_lsm_knobs,
    build_tectonic_spec,
    compute_buffer_capacities,
    diagnose_handbook,
    simulate_shifting_workload,
)
from rocksdb_runner import (  # noqa: E402
    find_working_version_bin,
    find_working_version_mt_bin,
    generate_synthetic_workload,
    run_live_knobs_comparison,
    run_live_multithread,
    run_live_rocksdb_comparison,
)
from server import DemoHandler  # noqa: E402


class AnalyticalModelTests(unittest.TestCase):
    def test_low_memory_blocks_hash_hybrids(self) -> None:
        res = compute_buffer_capacities(buffer_mb=0.25, entry_bytes=128, bucket_count=100_000, prefix_len=6)
        by_id = {b["id"]: b for b in res["buffers"]}
        self.assertEqual(len(by_id), 11)
        for hbuf in ("Hash-SL", "Hash-LL", "Hash-V"):
            self.assertTrue(by_id[hbuf]["flush_blocked"])
        self.assertFalse(by_id["V-Qscan"]["flush_blocked"])
        self.assertGreater(by_id["V-Qscan"]["capacity_entries"], by_id["ART"]["capacity_entries"])

    def test_capacity_follows_closed_forms(self) -> None:
        # M / (E + p + c) for vectors, (M - H p) / (E + p + c) for Hash-V, and so on (E=128, p=8, c=8, H=100k).
        res64 = compute_buffer_capacities(buffer_mb=64.0, entry_bytes=128, bucket_count=100_000)
        by_id64 = {b["id"]: b for b in res64["buffers"]}
        self.assertAlmostEqual(by_id64["V-Qsort"]["overhead_pct"], 11.11, delta=0.05)
        self.assertAlmostEqual(by_id64["B+-tree"]["overhead_pct"], 18.05, delta=0.05)
        self.assertAlmostEqual(by_id64["ART"]["overhead_pct"], 34.69, delta=0.05)
        self.assertAlmostEqual(by_id64["InSkip-L"]["overhead_pct"], 12.73, delta=0.05)
        self.assertAlmostEqual(by_id64["Hash-V"]["overhead_pct"], 12.17, delta=0.05)
        self.assertAlmostEqual(by_id64["Hash-LL"]["overhead_pct"], 16.79, delta=0.05)
        self.assertAlmostEqual(by_id64["Hash-SL"]["overhead_pct"], 18.23, delta=0.05)

        res1 = compute_buffer_capacities(buffer_mb=1.0, entry_bytes=128, bucket_count=100_000)
        by_id1 = {b["id"]: b for b in res1["buffers"]}
        self.assertFalse(by_id1["Hash-LL"]["flush_blocked"])
        self.assertAlmostEqual(by_id1["Hash-LL"]["capacity_entries"], 1635, delta=1)

    def test_lsm_knobs_belly_lsm(self) -> None:
        k0 = analyze_lsm_knobs(low_pri=0, disable_wal=1)
        k1 = analyze_lsm_knobs(low_pri=1, disable_wal=1)
        self.assertTrue(k0["belly_lsm"])
        self.assertFalse(k1["belly_lsm"])
        self.assertGreater(k0["compaction_debt_gb"], 2.0)
        self.assertLess(k1["compaction_debt_gb"], 0.05)

    def test_adapt_shifting_and_tectonic_export(self) -> None:
        sim = simulate_shifting_workload()
        self.assertEqual(len(sim["timeline"]), 7)
        self.assertGreater(sim["transitions"], 0)
        self.assertGreater(sim["speedup_vs_default"], 1.0)
        allowed_adapt = {"InSkip-L", "V-Qscan", "Hash-LL", "Hash-SL", "Hash-V"}
        for row in sim["timeline"]:
            self.assertIn(row["adapt_buffer"], allowed_adapt)
        self.assertEqual(sim["timeline"][0]["adapt_buffer"], "V-Qscan")
        self.assertEqual(sim["timeline"][1]["adapt_buffer"], "Hash-LL")
        self.assertEqual(sim["timeline"][5]["adapt_buffer"], "InSkip-L")
        spec = build_tectonic_spec()
        self.assertEqual(len(spec["sections"][0]["groups"]), 7)

    def test_custom_mix_reaches_rocksdb_workload(self) -> None:
        phases = [
            {"name": "P1", "writes": 1.0, "pqs": 0.0, "rqs": 0.0, "ops": 300},
            {"name": "P2", "writes": 0.57, "pqs": 0.01, "rqs": 0.42, "ops": 500},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "workload.txt"
            self.assertEqual(generate_synthetic_workload(path, phases), [300, 800])
            ops = [line.split()[0] for line in path.read_text().splitlines()][300:]
        self.assertEqual([ops.count(o) for o in ("I", "Q", "SC")], [285, 5, 210])
        self.assertLess(max(len(run) for run in "".join("w" if o == "I" else " " for o in ops).split()), 10)

    def test_handbook_flags_anti_patterns(self) -> None:
        diag = diagnose_handbook({
            "buffer": "V-Qsort",
            "buffer_mb": 64,
            "write_pct": 70,
            "pq_pct": 20,
            "rq_pct": 10,
            "allocation": "dynamic",
            "shifting": True,
        })
        self.assertEqual(diag["recommended_buffer"], "Adapt")
        self.assertGreaterEqual(len(diag["findings"]), 3)
        self.assertEqual(len(diag["handbook_rules"]), 10)


class LiveRocksDBAndServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), DemoHandler)
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.shutdown()
        cls.srv.server_close()

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as r:
            return json.loads(r.read().decode())

    def _post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())

    def test_http_endpoints(self) -> None:
        health = self._get("/api/health")
        self.assertEqual(health["status"], "ok")
        spec = self._post("/api/export/tectonic", {"entry_bytes": 128})
        self.assertIn("sections", spec)

    def test_live_rocksdb_all_families_and_adapt_log(self) -> None:
        if not find_working_version_bin():
            self.skipTest("working_version binary not present")
        res = run_live_rocksdb_comparison(
            buffers=["InSkip-L", "V-Qscan", "Hash-LL", "B+-tree", "ART", "Adapt"],
            phases=[
                {"name": "P1_Load", "writes": 1.0, "pqs": 0.0, "rqs": 0.0, "ops": 1600},
                {"name": "P2_PQ", "writes": 0.05, "pqs": 0.95, "rqs": 0.0, "ops": 600},
            ],
            buffer_mb=0.125,
            entry_bytes=128,
            bucket_count=1000,
            prefix_len=5,
        )
        self.assertTrue(res["available"])
        self.assertEqual(len(res["results"]), 6)
        for r in res["results"]:
            self.assertEqual(r["returncode"], 0)
            self.assertEqual(len(r["phases"]), 2)
            if r["buffer"] == "Adapt":
                self.assertGreaterEqual(len(r["adapt_selections"]), 1)

    def test_live_knobs_and_multithread(self) -> None:
        if not find_working_version_bin() or not find_working_version_mt_bin():
            self.skipTest("working_version or working_version_mt binary not present")
        knobs = run_live_knobs_comparison(buffer_mb=0.125, size_ratio=4)
        self.assertTrue(knobs["available"])
        self.assertEqual(knobs["low_pri_0"]["returncode"], 0)
        self.assertEqual(knobs["low_pri_1"]["returncode"], 0)

        mt = run_live_multithread(buffers=["InSkip-L", "B+-tree"], threads_list=[1, 2], ops_per_thread=800)
        self.assertTrue(mt["available"])
        self.assertEqual(len(mt["results"]), 2)
        for row in mt["results"]:
            self.assertGreater(row["kops_by_threads"]["1"], 0.0)
            self.assertGreater(row["kops_by_threads"]["2"], 0.0)


if __name__ == "__main__":
    unittest.main()
