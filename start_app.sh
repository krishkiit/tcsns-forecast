#!/usr/bin/env bash
#
# start_app.sh  — start the FastAPI app with checks, kill any process on port 8000,
#                test DB connectivity, activate venv, install deps if needed.
#
# Usage:
#   ./start_app.sh           # start uvicorn and wait for /health
#   ./start_app.sh &         # background
#   ./start_app.sh --no-wait # don't wait for health
#   ./start_app.sh --no-kill # don't kill processes on port
#
set -euo pipefail
SCRIPT_NAME="$(basename "$0")"

# ========== CONFIG ==========
HOST="127.0.0.1"
PORT="8000"
APP_MODULE="src.api.predict_simple:app"
VENV_DIR="venv"
PYTHON_BIN="${VENV_DIR}/bin/python"
UVICORN_CMD="uvicorn"
HEALTH_URL="http://${HOST}:${PORT}/health"
WAIT_FOR_HEALTH=true
KILL_PORT=true
# ============================

# parse args
for arg in "$@"; do
  case "$arg" in
    --no-wait) WAIT_FOR_HEALTH=false ;;
    --no-kill) KILL_PORT=false ;;
    --help|-h) echo "Usage: $SCRIPT_NAME [--no-wait] [--no-kill]"; exit 0 ;;
  esac
done

info(){ printf "\e[1;34m[INFO]\e[0m %s\n" "$*"; }
warn(){ printf "\e[1;33m[WARN]\e[0m %s\n" "$*"; }
err(){ printf "\e[1;31m[ERROR]\e[0m %s\n" "$*"; }

# 1) load .env if exists (simple)
if [ -f ".env" ]; then
  info "Loading .env into environment (exporting variables)"
  set -a
  # export only non-empty, non-comment lines
    while IFS= read -r line; do
    # skip blank and comment lines
    case "$line" in
      ''|\#*) continue ;;
    esac
    # split into key and value
    key="${line%%=*}"
    val="${line#*=}"
    # remove surrounding double or single quotes if present
    if [[ "${val:0:1}" == "\"" && "${val: -1}" == "\"" ]]; then
      val="${val:1:-1}"
    elif [[ "${val:0:1}" == "'" && "${val: -1}" == "'" ]]; then
      val="${val:1:-1}"
    fi
    export "${key}=${val}"
  done < <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' .env || true)

  set +a
fi

# 2) ensure venv exists
if [ ! -d "$VENV_DIR" ]; then
  warn "Virtualenv '$VENV_DIR' not found. Creating one..."
  if command -v python3 >/dev/null 2>&1; then
    python3 -m venv "$VENV_DIR"
  else
    err "python3 not found on PATH. Install Python 3.8+ and re-run."
    exit 1
  fi
fi

# 3) activate venv
if [ -f "${VENV_DIR}/bin/activate" ]; then
  # shellcheck disable=SC1091
  source "${VENV_DIR}/bin/activate"
  info "Activated virtualenv: $VENV_DIR"
else
  err "Cannot find activate script in $VENV_DIR/bin/activate"
  exit 1
fi

# 4) quick python check inside venv
if ! "$PYTHON_BIN" -c 'import sys; print("PYOK")' >/dev/null 2>&1; then
  warn "Python inside venv didn't respond normally. Attempting to install requirements."
  if [ -f requirements.txt ]; then
    pip install -r requirements.txt
  else
    pip install "uvicorn[standard]" fastapi sqlalchemy pandas scikit-learn joblib matplotlib
  fi
fi

# 5) ensure uvicorn present
if ! command -v "$UVICORN_CMD" >/dev/null 2>&1; then
  warn "uvicorn not found in venv. Installing uvicorn & fastapi."
  pip install "uvicorn[standard]" fastapi
fi

# 6) test DB connectivity if DATABASE_URL present
if [ -n "${DATABASE_URL:-}" ]; then
  info "Testing DB connectivity using DATABASE_URL (quick check)..."
  # run a short Python snippet that returns exit 0 on success
  "$PYTHON_BIN" - <<'PY' >/dev/null 2>&1 || true
import os,sys
from sqlalchemy import create_engine, text
url = os.getenv("DATABASE_URL")
if not url:
    print("NO_URL")
    sys.exit(2)
try:
    eng = create_engine(url)
    with eng.connect() as conn:
        conn.execute(text("SELECT 1"))
    print("DB_OK")
    sys.exit(0)
except Exception as e:
    print("DB_ERR", e)
    sys.exit(3)
PY
  RC=$?
  if [ "$RC" -eq 0 ]; then
    info "DB connectivity OK."
  elif [ "$RC" -eq 2 ]; then
    warn "DATABASE_URL empty at runtime."
  else
    warn "DB connectivity test failed (exit $RC). App can still start, but DB calls will fail."
  fi
else
  warn "DATABASE_URL not set. App will start but DB calls may fail."
fi

# 7) kill processes on port if requested
if [ "$KILL_PORT" = true ]; then
  if command -v lsof >/dev/null 2>&1; then
    PIDS="$(lsof -t -i:${PORT} || true)"
    if [ -n "$PIDS" ]; then
      info "Found processes on port ${PORT}: $PIDS"
      for p in $PIDS; do
        info "Killing PID $p"
        kill -9 "$p" || warn "Failed to kill $p"
      done
      sleep 0.3
    else
      info "No process on port ${PORT}"
    fi
  else
    warn "lsof not available; skipping port-kill step."
  fi
fi

# ensure PYTHONPATH includes repo root
export PYTHONPATH="${PYTHONPATH:-.}:."
info "Set PYTHONPATH=${PYTHONPATH}"

# 8) start uvicorn (background)
info "Starting uvicorn: $APP_MODULE on ${HOST}:${PORT}"
exec_cmd="$UVICORN_CMD ${APP_MODULE} --host ${HOST} --port ${PORT} --reload"
info "Command: $exec_cmd"

# start as background process so script can continue to health-check and print commands
$exec_cmd &

UVICORN_PID=$!
info "Uvicorn started with PID ${UVICORN_PID}"

# 9) wait for health endpoint
if [ "$WAIT_FOR_HEALTH" = true ]; then
  info "Waiting up to 30s for ${HEALTH_URL} to return 200..."
  MAX_WAIT=30
  COUNT=0
  while [ $COUNT -lt $MAX_WAIT ]; do
    sleep 1
    STATUS="$(curl -s -o /dev/null -w '%{http_code}' "${HEALTH_URL}" || echo "000")"
    if [ "$STATUS" = "200" ]; then
      info "Health endpoint OK."
      break
    fi
    COUNT=$((COUNT+1))
  done
  if [ $COUNT -ge $MAX_WAIT ]; then
    warn "Health endpoint did not respond within ${MAX_WAIT}s. Check server logs (PID ${UVICORN_PID})."
  fi
else
  info "Skipping health wait (user requested)."
fi

# 10) sample commands
cat <<EOF

SERVER STARTED (pid=${UVICORN_PID})
Sample commands:

# Health
curl http://${HOST}:${PORT}/health

# Short prediction (POST)
curl -s -X POST http://${HOST}:${PORT}/predict/short | jq

# Long prediction (POST)
curl -s -X POST http://${HOST}:${PORT}/predict/long | jq

To stop:
kill ${UVICORN_PID}

EOF

exit 0
