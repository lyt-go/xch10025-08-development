#!/usr/bin/env bash
# 为每个验收场景各起一个干净后端，跑完即清理。每个场景独占端口，避免残留进程互扰。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
PORT_BASE="${PORT_BASE:-8090}"
PY="$ROOT/backend/.venv/bin/python"
UV="$ROOT/backend/.venv/bin/uvicorn"
FAILED=0
INDEX=0

run() {
  local scenario="$1"
  local port=$((PORT_BASE + INDEX))
  INDEX=$((INDEX + 1))
  local db="/tmp/verify-${scenario}.sqlite3"
  local log="/tmp/verify-${scenario}.log"
  rm -f "$db"

  (
    cd "$ROOT/backend" || exit 1
    WORKBENCH_DB="$db" exec "$UV" app.main:app --host 127.0.0.1 --port "$port"
  ) >"$log" 2>&1 &
  local pid=$!

  local ready=0
  for _ in $(seq 1 60); do
    if curl -sf "http://127.0.0.1:${port}/api/health" >/dev/null; then ready=1; break; fi
    sleep 0.25
  done
  if [ "$ready" -ne 1 ]; then
    echo "FAIL [$scenario] 后端未能启动，见 $log"
    tail -20 "$log"
    kill "$pid" 2>/dev/null
    FAILED=1
    return
  fi

  "$PY" "$ROOT/verify_equipment_handover.py" \
      --base "http://127.0.0.1:${port}" --scenario "$scenario"
  local code=$?
  kill "$pid" 2>/dev/null
  wait "$pid" 2>/dev/null
  [ $code -ne 0 ] && FAILED=1
  echo
}

for s in flow conflict fail delivery delivery_keeper voided; do
  run "$s"
done

exit $FAILED
