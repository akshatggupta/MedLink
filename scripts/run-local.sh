#!/usr/bin/env bash
# Run MedLink on this machine WITHOUT Docker and WITHOUT any local LLM.
#
#   scripts/run-local.sh init    # once: create .env with generated secrets (never committed)
#   scripts/run-local.sh up      # start Postgres (embedded), API on :8000, web on :3000
#   scripts/run-local.sh status
#   scripts/run-local.sh down    # stop everything this script started
#
# Ports: API_PORT (default 8000) and WEB_PORT (default 3000), e.g. when another project already
# uses 8000:  API_PORT=8010 scripts/run-local.sh up   (use the same value for status).
#
# Needs: the venv at $VENV (default /mnt/e/Medlink/.venv) with backend deps, `npm install`
# done, and the artefacts in ml/artifacts (model, embeddings, chroma). Redis is optional:
# without it the API uses an in-process store (REDIS_URL=memory://, single process only).
# Replies use the template mode unless GROQ_API_KEY is set in .env (no model is downloaded).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${VENV:-/mnt/e/Medlink/.venv}"
PGDATA="${MEDLINK_PGDATA:-$HOME/.cache/medlink/pgdata_local}"   # Postgres needs a Linux fs (0700)
RUN="$REPO/.run"; mkdir -p "$RUN"
PG_CTL="$VENV/lib/python3.11/site-packages/pgserver/pginstall/bin/pg_ctl"
ENVF="$REPO/.env"
API_PORT="${API_PORT:-8000}"; WEB_PORT="${WEB_PORT:-3000}"
API="http://127.0.0.1:$API_PORT"; WEB="http://127.0.0.1:$WEB_PORT"

py() { "$VENV/bin/python" "$@"; }

cmd_init() {
  if [[ -f "$ENVF" ]]; then echo ".env already exists — leaving it unchanged."; exit 0; fi
  py - "$ENVF" "$REPO/.env.example" <<'EOF'
import secrets, sys
from cryptography.fernet import Fernet
out, example = sys.argv[1], sys.argv[2]
gen = {
    "JWT_SECRET": secrets.token_urlsafe(48),
    "FIELD_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    "SEED_PATIENT_PASSWORD": "Pat-" + secrets.token_urlsafe(9),
    "SEED_DOCTOR_PASSWORD": "Doc-" + secrets.token_urlsafe(9),
    "SEED_ADMIN_PASSWORD": "Adm-" + secrets.token_urlsafe(9),
    "LLM_PROVIDER": "groq",              # with no GROQ_API_KEY this is template mode
    "CORS_ORIGINS": "http://localhost:3000",
    "BACKEND_URL": "http://127.0.0.1:8000",
}
lines = []
for line in open(example, encoding="utf-8"):
    key = line.split("=", 1)[0].strip()
    if key in gen and not line.lstrip().startswith("#"):
        line = f"{key}={gen[key]}\n"
    lines.append(line)
open(out, "w", encoding="utf-8").write("".join(lines))
print("Created .env with generated secrets. Demo logins (fictitious accounts):")
print("  patient.demo@example.com /", gen["SEED_PATIENT_PASSWORD"])
print("  doctor.demo@example.com  /", gen["SEED_DOCTOR_PASSWORD"])
print("  admin.demo@example.com   /", gen["SEED_ADMIN_PASSWORD"])
print("Add GROQ_API_KEY to .env later if you want hosted-model wording.")
EOF
  chmod 600 "$ENVF"
}

start_pg() {
  mkdir -p "$PGDATA"
  DBURL=$(py - "$PGDATA" <<'EOF'
import sys, pgserver
srv = pgserver.get_server(sys.argv[1], cleanup_mode=None)   # keeps running after exit
try:
    srv.psql("CREATE DATABASE medlink;")
except Exception:
    pass
print(f"postgresql+asyncpg://postgres@/medlink?host={sys.argv[1]}")
EOF
)
  echo "$DBURL"
}

cmd_up() {
  [[ -f "$ENVF" ]] || { echo "No .env — run: scripts/run-local.sh init"; exit 1; }
  for f in xgb_model.json symptom_embeddings.npy chroma; do
    [[ -e "$REPO/ml/artifacts/$f" ]] || { echo "Missing ml/artifacts/$f — build the artefacts first (scripts/dev.sh train / build-kb)"; exit 1; }
  done
  for port in "$API_PORT" "$WEB_PORT"; do
    if ss -ltn 2>/dev/null | grep -q ":$port "; then
      echo "Port $port is already in use by another program. Pick free ports, e.g.: API_PORT=8010 WEB_PORT=3010 scripts/run-local.sh up"; exit 1
    fi
  done
  # Next.js needs Node >= 20; a non-interactive shell does not load nvm by itself.
  if [[ "$(node -v 2>/dev/null | sed 's/^v//; s/\..*//')" -lt 20 && -s "$HOME/.nvm/nvm.sh" ]]; then
    . "$HOME/.nvm/nvm.sh" >/dev/null 2>&1; nvm use --silent node >/dev/null 2>&1 || true
  fi
  echo "Starting embedded Postgres…"
  DBURL=$(start_pg | tail -1)
  set -a; . "$ENVF"; set +a
  export DATABASE_URL="$DBURL" OMP_NUM_THREADS="${OMP_NUM_THREADS:-2}"
  # Use a real Redis if one answers locally; otherwise an in-process store (single process only),
  # so multi-turn chat and follow-up questions still work.
  if (exec 3<>/dev/tcp/127.0.0.1/6379) 2>/dev/null; then
    export REDIS_URL="${REDIS_URL_LOCAL:-redis://127.0.0.1:6379/0}"
  else
    export REDIS_URL="memory://"
  fi
  # .env carries the Docker paths (/app/...); locally the API reads the repo's own folders.
  export ARTIFACTS_DIR="$REPO/ml/artifacts" CHROMA_DIR="$REPO/ml/artifacts/chroma" TABLES_DIR="$REPO/ml/data/tables"
  (cd "$REPO/backend" && nice -n 10 "$VENV/bin/alembic" upgrade head >/dev/null && nice -n 10 "$VENV/bin/python" -m seeds)
  # The API address is fixed into the web build (next.config.mjs rewrite), so rebuild when it changes.
  # Built before the API starts so the two never need memory at the same time.
  built="$(cat "$RUN/web_backend_url" 2>/dev/null || echo http://127.0.0.1:8000)"
  if [[ ! -d "$REPO/.next" || "$built" != "$API" ]]; then
    echo "Building the web app for API $API (a few minutes, ~2 GB RAM)…"
    (cd "$REPO" && BACKEND_URL="$API" NEXT_TELEMETRY_DISABLED=1 nice -n 10 npm run build >"$RUN/build.log" 2>&1)       || { echo "Web build failed, see .run/build.log"; exit 1; }
    echo "$API" > "$RUN/web_backend_url"
  fi
  echo "Starting API on $API …"
  cd "$REPO/backend"
  setsid nohup nice -n 10 "$VENV/bin/uvicorn" app.main:app --host 127.0.0.1 --port "$API_PORT" \
      > "$RUN/api.log" 2>&1 < /dev/null & echo $! > "$RUN/api.pid"
  cd "$REPO"
  echo "Starting web on http://localhost:$WEB_PORT …"
  BACKEND_URL="$API" NEXT_TELEMETRY_DISABLED=1 setsid nohup nice -n 10 npx next start -p "$WEB_PORT" \
      > "$RUN/web.log" 2>&1 < /dev/null & echo $! > "$RUN/web.pid"
  for _ in $(seq 1 60); do
    curl -fs -m 5 "$API/readyz" >/dev/null 2>&1 && curl -fs -m 5 "$WEB/" >/dev/null 2>&1 && break
    sleep 2
  done
  cmd_status
  echo "Open http://localhost:$WEB_PORT in your Windows browser. Stop with: scripts/run-local.sh down"
}

cmd_status() {
  printf "api : %s\n" "$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$API/readyz" || true)"
  printf "web : %s\n" "$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$WEB/" || true)"
  curl -s -m 5 "$API/readyz" 2>/dev/null | py -c \
    "import json,sys; d=json.load(sys.stdin); [print(f'  {k}: {v.get(\"detail\")}') for k,v in d['components'].items()]" 2>/dev/null || true
}

kill_tree() {  # each server runs in its own session (setsid): stop the whole process group
  local pid=$1; [[ -n "$pid" ]] || return 0
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
}

cmd_down() {
  for svc in web api; do
    [[ -f "$RUN/$svc.pid" ]] && { kill_tree "$(cat "$RUN/$svc.pid")"; rm -f "$RUN/$svc.pid"; echo "stopped $svc"; }
  done
  [[ -d "$PGDATA" ]] && "$PG_CTL" -D "$PGDATA" -w stop >/dev/null 2>&1 && echo "stopped postgres" || true
}

case "${1:-}" in
  init) cmd_init ;; up) cmd_up ;; down) cmd_down ;; status) cmd_status ;;
  *) sed -n '2,12p' "$0"; exit 1 ;;
esac
