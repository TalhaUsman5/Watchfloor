#!/usr/bin/env bash
# Set up ExCyTIn-Bench for Watchfloor: pinned SecRL submodule, data, 8 MySQL containers,
# read-only users, health check. Idempotent; pass --force to recreate the containers.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SECRL="$ROOT/third_party/SecRL"
DBDIR="$SECRL/secgym/database"
URL="https://huggingface.co/datasets/anandmudgerikar/excytin-bench/resolve/main/data_anonymized.tar.gz"
FORCE="${1:-}"

cd "$ROOT"
git submodule update --init third_party/SecRL
[ "$(git -C "$SECRL" rev-parse HEAD)" = "a1b234f7a846133f08b7b5e1614c5c63b96f3b5c" ] || { echo "SecRL not at pinned commit"; exit 1; }
uv sync

if [ ! -d "$DBDIR/data_anonymized" ]; then
  [ -f "$DBDIR/data_anonymized.tar.gz" ] || curl -fL -C - -o "$DBDIR/data_anonymized.tar.gz" "$URL"
  tar -xzf "$DBDIR/data_anonymized.tar.gz" -C "$DBDIR"
fi

docker pull mysql:9.0

MITRE="$ROOT/data/mitre/enterprise-attack.json"
[ -f "$MITRE" ] || curl -fL -o "$MITRE" https://raw.githubusercontent.com/mitre-attack/attack-stix-data/master/enterprise-attack/enterprise-attack.json

missing=0
for n in 5 38 34 39 55 134 166 322; do
  docker inspect "incident_$n" >/dev/null 2>&1 || missing=1
done
if [ "$missing" = 1 ] || [ "$FORCE" = "--force" ]; then
  # SecRL's own script (uses `python`; point it at our venv). Recreates all 8 containers.
  VENV_BIN="$ROOT/.venv/bin"; [ -d "$VENV_BIN" ] || VENV_BIN="$ROOT/.venv/Scripts"
  (cd "$SECRL" && PATH="$VENV_BIN:$PATH" PYTHONPATH="$SECRL" PYTHONUTF8=1 bash scripts/setup_docker.sh)
fi

uv run python scripts/bench_admin.py all
