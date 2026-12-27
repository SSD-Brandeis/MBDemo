"""Lightweight HTTP server for the BufferBench interactive demo."""

from __future__ import annotations

import argparse
import json
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict

from analytical_model import (
    BUFFERS,
    DEFAULT_SEVEN_PHASES,
    PRESET_WORKLOADS,
    analyze_lsm_knobs,
    build_tectonic_spec,
    compute_buffer_capacities,
    diagnose_handbook,
    simulate_shifting_workload,
)
from rocksdb_runner import (
    find_working_version_bin,
    find_working_version_mt_bin,
    run_live_knobs_comparison,
    run_live_multithread,
    run_live_rocksdb_comparison,
)


STATIC_DIR = Path(__file__).resolve().parent / "static"


class DemoHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        super().end_headers()

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def _send_json(self, payload: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        if self.path == "/api/health":
            bin_path = find_working_version_bin()
            mt_bin_path = find_working_version_mt_bin()
            self._send_json({
                "status": "ok",
                "rocksdb_live_available": bin_path is not None,
                "rocksdb_mt_available": mt_bin_path is not None,
                "rocksdb_binary": bin_path,
                "rocksdb_mt_binary": mt_bin_path,
                "buffers": BUFFERS,
                "default_phases": DEFAULT_SEVEN_PHASES,
                "presets": PRESET_WORKLOADS,
            })
            return
        if self.path == "/":
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self) -> None:
        try:
            data = self._read_json()
        except json.JSONDecodeError as exc:
            self._send_json({"error": f"Invalid JSON: {exc}"}, status=HTTPStatus.BAD_REQUEST)
            return

        if self.path == "/api/analyze/memory":
            res = compute_buffer_capacities(
                buffer_mb=float(data.get("buffer_mb", 64)),
                entry_bytes=int(data.get("entry_bytes", 128)),
                pointer_bytes=int(data.get("pointer_bytes", 8)),
                meta_bytes=float(data.get("meta_bytes", 13.5)),
                bucket_count=int(data.get("bucket_count", 100_000)),
                prefix_len=int(data.get("prefix_len", 6)),
            )
            self._send_json(res)
        elif self.path == "/api/analyze/knobs":
            res = analyze_lsm_knobs(
                low_pri=int(data.get("low_pri", 0)),
                disable_wal=int(data.get("disable_wal", 1)),
                buffer_mb=float(data.get("buffer_mb", 64)),
                size_ratio=int(data.get("size_ratio", 6)),
            )
            self._send_json(res)
        elif self.path == "/api/simulate/shifting":
            res = simulate_shifting_workload(
                phases=data.get("phases"),
                buffer_mb=float(data.get("buffer_mb", 64)),
                bucket_count=int(data.get("bucket_count", 100_000)),
                has_prefix=bool(data.get("has_prefix", True)),
            )
            self._send_json(res)
        elif self.path == "/api/export/tectonic":
            res = build_tectonic_spec(
                phases=data.get("phases"),
                entry_bytes=int(data.get("entry_bytes", 128)),
                selectivity=float(data.get("selectivity", 0.001)),
            )
            self._send_json(res)
        elif self.path == "/api/handbook/diagnose":
            self._send_json(diagnose_handbook(data))
        elif self.path == "/api/run/live":
            res = run_live_rocksdb_comparison(
                buffers=data.get("buffers", ["InSkip-L", "V-Qscan", "Hash-LL", "Adapt"]),
                phases=data.get("phases", DEFAULT_SEVEN_PHASES),
                buffer_mb=float(data.get("buffer_mb", 2.0)),
                entry_bytes=int(data.get("entry_bytes", 128)),
                bucket_count=int(data.get("bucket_count", 10_000)),
                prefix_len=int(data.get("prefix_len", 5)),
                low_pri=int(data.get("low_pri", 0)),
                wal=int(data.get("wal", 0)),
                size_ratio=int(data.get("size_ratio", 6)),
                preallocation_entries=int(data.get("preallocation_entries", 0)),
                common_prefix_len=int(data.get("common_prefix_len", 0)),
                selectivity=float(data.get("selectivity", 0.001)),
            )
            self._send_json(res)
        elif self.path == "/api/run/knobs":
            res = run_live_knobs_comparison(
                buffer_mb=float(data.get("buffer_mb", 0.5)),
                size_ratio=int(data.get("size_ratio", 4)),
            )
            self._send_json(res)
        elif self.path == "/api/run/multithread":
            res = run_live_multithread(
                buffers=data.get("buffers"),
                threads_list=data.get("threads"),
                ops_per_thread=int(data.get("ops_per_thread", 2000)),
                entry_bytes=int(data.get("entry_bytes", 128)),
            )
            self._send_json(res)
        else:
            self._send_json({"error": "Unknown endpoint"}, status=HTTPStatus.NOT_FOUND)


def main() -> None:
    parser = argparse.ArgumentParser(description="BufferBench interactive demo server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), DemoHandler)
    print(f"MindTheBuffer-Studio listening at http://{args.host}:{args.port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
