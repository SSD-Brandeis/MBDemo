#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

LSM_REPO="${LSM_REPO:-https://github.com/SSD-Brandeis/LSMMemoryProfiling.git}"
LSM_BRANCH="${LSM_BRANCH:-lsmbuffer/validation3}"
LSM_DIR="${LSM_DIR:-$(dirname "$SCRIPT_DIR")/LSMMemoryProfiling}"
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8090}"

ANALYTICAL_ONLY=0
REBUILD=0
SKIP_TESTS=0
START_SERVER=0

usage() {
  cat <<EOF
Usage: bash setup.sh [OPTIONS]

Prepares BufferBench (and optionally builds the RocksDB C++ engine in sibling LSMMemoryProfiling).

Options:
  --analytical-only   Skip cloning/building LSMMemoryProfiling (Python Web Studio + analytical model only)
  --rebuild           Force running setup.sh and rebuild.sh inside LSMMemoryProfiling
  --skip-tests        Skip running python3 -m unittest discover -s tests -v
  --start             Start the demo HTTP server after setup completes
  -h, --help          Show this help message

Environment variables:
  LSM_DIR=/path/to/LSMMemoryProfiling  LSM_BRANCH=lsmbuffer/validation3  HOST=127.0.0.1  PORT=8090
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --analytical-only) ANALYTICAL_ONLY=1; shift ;;
    --rebuild)         REBUILD=1; shift ;;
    --skip-tests)      SKIP_TESTS=1; shift ;;
    --start)           START_SERVER=1; shift ;;
    -h|--help)         usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

echo "==> Checking Python 3"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 (>= 3.9) is required." >&2
  exit 1
fi
python3 - <<'PY'
import sys
if sys.version_info < (3, 9):
    raise SystemExit(f"Python 3.9+ required, found {sys.version.split()[0]}")
print(f"Python {sys.version.split()[0]} OK")
PY

if [[ "$ANALYTICAL_ONLY" -eq 0 ]]; then
  if ! command -v git >/dev/null 2>&1; then
    echo "Error: git is required to clone LSMMemoryProfiling (or pass --analytical-only)." >&2
    exit 1
  fi

  if [[ ! -d "$LSM_DIR/.git" ]]; then
    echo "==> Cloning LSMMemoryProfiling ($LSM_BRANCH) -> $LSM_DIR"
    git clone -b "$LSM_BRANCH" "$LSM_REPO" "$LSM_DIR"
  else
    echo "==> Found existing LSMMemoryProfiling at $LSM_DIR"
  fi

  if [[ "$REBUILD" -eq 1 || ! -x "$LSM_DIR/bin/working_version" || ! -x "$LSM_DIR/bin/working_version_mt" ]]; then
    echo "==> Installing dependencies and building working_version & working_version_mt in $LSM_DIR"
    (
      cd "$LSM_DIR"
      bash ./setup.sh
      if [[ ! -x "$LSM_DIR/bin/working_version" || ! -x "$LSM_DIR/bin/working_version_mt" ]]; then
        bash ./scripts/rebuild.sh
      fi
    )
  else
    echo "==> Reusing existing binaries in $LSM_DIR/bin/ (pass --rebuild to force recompilation)"
  fi

  export MTB_BIN="$LSM_DIR/bin/working_version"
  export MTB_MT_BIN="$LSM_DIR/bin/working_version_mt"
else
  echo "==> Skipping LSMMemoryProfiling C++ engine (--analytical-only)"
fi

if [[ "$SKIP_TESTS" -eq 0 ]]; then
  echo "==> Running verification tests"
  python3 -m unittest discover -s tests -v
fi

echo ""
echo "Setup complete!"
echo "Start the web server with:"
if [[ "$ANALYTICAL_ONLY" -eq 0 ]]; then
  echo "  MTB_BIN=\"$LSM_DIR/bin/working_version\" MTB_MT_BIN=\"$LSM_DIR/bin/working_version_mt\" python3 \"$SCRIPT_DIR/demo/server.py\" --host $HOST --port $PORT"
else
  echo "  python3 \"$SCRIPT_DIR/demo/server.py\" --host $HOST --port $PORT"
fi
echo "Then open: http://$HOST:$PORT/"

if [[ "$START_SERVER" -eq 1 ]]; then
  exec python3 "$SCRIPT_DIR/demo/server.py" --host "$HOST" --port "$PORT"
fi
