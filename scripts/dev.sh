#!/usr/bin/env bash
# MedLink developer helper for Linux / WSL (P8.4). Windows PowerShell twin: scripts/dev.ps1.
#
#   scripts/dev.sh up         build and start the whole stack (detached)
#   scripts/dev.sh down       stop the stack (volumes are kept; add -v yourself to drop them)
#   scripts/dev.sh migrate    alembic upgrade head (in the api image)
#   scripts/dev.sh seed       python -m seeds (in the api image; idempotent)
#   scripts/dev.sh test       backend + ml test suites with the local Python
#   scripts/dev.sh build-kb   python ml/src/build_kb.py            (local Python)
#   scripts/dev.sh train      prepare_data -> train_classifiers -> build_symptom_index -> eval_classifier (local Python)
#   scripts/dev.sh logs [svc] follow logs
#   scripts/dev.sh ps         service status
#   scripts/dev.sh validate   static checks of deploy/ (no Docker needed)
#
# Env: PYTHON (default: python, else python3) selects the interpreter for test/build-kb/train;
# activate the project venv first if you use one.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT/deploy/docker-compose.yml"
ENV_FILE="$ROOT/.env"

if [[ -n "${PYTHON:-}" ]]; then
  PY="$PYTHON"
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  PY=python3
fi

die() { echo "dev.sh: $*" >&2; exit 1; }

need_env() {
  [[ -f "$ENV_FILE" ]] || die "missing $ENV_FILE - copy .env.example to .env and fill it in"
}

compose() {
  command -v docker >/dev/null 2>&1 || die "docker not found (Docker Desktop: enable WSL integration, see docs/DEPLOYMENT.md)"
  need_env
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
}

preflight_artifacts() {
  local missing=0
  for p in ml/artifacts/symptoms.json ml/artifacts/diseases.json ml/artifacts/xgb_model.json ml/artifacts/symptom_embeddings.npy ml/artifacts/alias_embeddings.npy ml/artifacts/alias_index.json ml/artifacts/chroma ml/data/tables; do
    if [[ ! -e "$ROOT/$p" ]]; then
      echo "dev.sh: missing $p" >&2
      missing=1
    fi
  done
  if [[ $missing -ne 0 ]]; then
    die "artefacts are mounted, not built into the image: run 'scripts/dev.sh train' and 'scripts/dev.sh build-kb' first"
  fi
}

cmd="${1:-help}"
shift || true

case "$cmd" in
  up)
    preflight_artifacts
    compose up --build -d "$@"
    echo "web http://localhost:3000  api http://localhost:8000/docs  prometheus http://localhost:9090  grafana http://localhost:3001"
    ;;
  down)
    compose down "$@"
    ;;
  migrate)
    compose run --rm migrate-seed alembic upgrade head
    ;;
  seed)
    compose run --rm migrate-seed python -m seeds
    ;;
  test)
    (cd "$ROOT/backend" && "$PY" -m pytest "$@")
    (cd "$ROOT" && "$PY" -m pytest ml/tests "$@")
    ;;
  build-kb)
    (cd "$ROOT" && "$PY" ml/src/build_kb.py "$@")
    ;;
  train)
    (cd "$ROOT" && "$PY" ml/src/prepare_data.py && "$PY" ml/src/train_classifiers.py && "$PY" ml/src/build_symptom_index.py && "$PY" ml/eval/eval_classifier.py)
    ;;
  logs)
    compose logs -f "$@"
    ;;
  ps)
    compose ps "$@"
    ;;
  validate)
    (cd "$ROOT" && "$PY" scripts/validate_deploy.py "$@")
    ;;
  help|-h|--help)
    awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"
    ;;
  *)
    die "unknown command '$cmd' (try: scripts/dev.sh help)"
    ;;
esac
