#!/usr/bin/env bash
# Set up ExCyTIn-Bench for Watchfloor: pinned SecRL submodule, data, 8 MySQL containers,
# read-only users, health check. Idempotent; pass --force to recreate the containers.
# INCIDENTS=incident_5,incident_39 builds/checks only those (one at a time on low-memory machines).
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

if [ -n "${INCIDENTS:-}" ]; then
  # Same command SecRL's setup_docker.sh runs, for the named incidents only.
  declare -A PORT=([incident_5]=3306 [incident_38]=3307 [incident_34]=3308 [incident_39]=3309
                   [incident_55]=3310 [incident_134]=3311 [incident_166]=3312 [incident_322]=3313)
  VENV_BIN="$ROOT/.venv/bin"; [ -d "$VENV_BIN" ] || VENV_BIN="$ROOT/.venv/Scripts"
  for name in ${INCIDENTS//,/ }; do
    [ -n "${PORT[$name]:-}" ] || { echo "unknown incident $name"; exit 1; }
    if docker inspect "$name" >/dev/null 2>&1 && [ "$FORCE" != "--force" ]; then echo "$name exists, skipping"; continue; fi
    (cd "$SECRL" && PYTHONPATH="$SECRL" PYTHONUTF8=1 "$VENV_BIN/python" secgym/database/setup_database.py       --csv "data_anonymized/incidents/$name" --port "${PORT[$name]}" --sql_file "sql_files/$name.sql"       --container_name "$name" --respawn)
  done
  uv run python scripts/bench_admin.py all --incidents "$INCIDENTS"
  exit 0
fi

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
