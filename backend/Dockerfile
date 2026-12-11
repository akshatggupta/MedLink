# syntax=docker/dockerfile:1
#
# MedLink API image (P8.1).
#   - python:3.11-slim, multi-stage: build tools stay in the builder stage.
#   - No PyTorch: the MiniLM embedder is ChromaDB's ONNX build (onnxruntime).
#   - Runs as a non-root user.
#   - Model artefacts, the Chroma directory and the tables are NOT baked in; they are mounted at
#     run time (ARTIFACTS_DIR=/app/artifacts, CHROMA_DIR=/app/artifacts/chroma, TABLES_DIR=/app/tables).
#
# Build from the repo root:   docker build -f backend/Dockerfile -t medlink/api:local backend
# Build args:
#   XGBOOST_PKG    xgboost-cpu (default) avoids the ~200 MB nvidia-nccl wheel that the plain
#                  `xgboost` Linux wheel pulls in. Set to `xgboost` (or pin a version) if the
#                  model JSON needs the exact training version.
#   PREFETCH_ONNX  1 (default) downloads the ONNX all-MiniLM-L6-v2 model (~80 MB) into the image
#                  so the container needs no network at start-up. 0 skips it; then mount a cache
#                  volume at /home/app/.cache/chroma so the first-use download persists.
#   APP_UID        uid/gid of the non-root user (default 1000, matches the first user on most
#                  Linux/WSL hosts so bind-mounted Chroma files stay writable).

ARG PYTHON_IMAGE=python:3.11-slim

# ---------------------------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS builder
ARG XGBOOST_PKG=xgboost-cpu

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"

WORKDIR /build
COPY pyproject.toml ./

# Install the runtime dependencies listed in pyproject.toml (not the project itself: the app is
# copied as source in the runtime stage). Swap `xgboost` for ${XGBOOST_PKG}. Fail the build if
# anything pulled in PyTorch.
RUN python -c "import os, re, tomllib; \
deps = tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']; \
pkg = os.environ.get('XGBOOST_PKG', 'xgboost-cpu'); \
name = lambda d: re.split(r'[\s\[<>=!~;]', d, maxsplit=1)[0].lower(); \
print('\n'.join(pkg if name(d) == 'xgboost' else d for d in deps))" > requirements.txt \
 && cat requirements.txt
RUN pip install --upgrade pip \
 && pip install -r requirements.txt \
 && if pip show torch >/dev/null 2>&1; then echo "torch must not be in the API image" >&2; exit 1; fi

# ---------------------------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime
ARG APP_UID=1000
ARG PREFETCH_ONNX=1

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}" \
    HOME=/home/app \
    ARTIFACTS_DIR=/app/artifacts \
    CHROMA_DIR=/app/artifacts/chroma \
    TABLES_DIR=/app/tables \
    EMBEDDER_BACKEND=onnx \
    ANONYMIZED_TELEMETRY=False

RUN groupadd --gid ${APP_UID} app \
 && useradd --uid ${APP_UID} --gid app --create-home --home-dir /home/app --shell /usr/sbin/nologin app \
 && mkdir -p /app/artifacts/chroma /app/tables \
 && chown -R app:app /app

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
# Application source: app/, alembic/, alembic.ini, seeds/ (tests and caches are excluded by
# backend/.dockerignore).
COPY --chown=app:app . /app

USER app

# Fetch ChromaDB's ONNX MiniLM model into ~/.cache/chroma at build time (it is otherwise fetched
# on first use). The embedding call is what triggers the download.
RUN if [ "${PREFETCH_ONNX}" = "1" ]; then \
      python -c "from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2 as E; v = E()(['warm-up']); assert len(v[0]) == 384, len(v[0])"; \
    fi

VOLUME ["/app/artifacts", "/app/tables"]
EXPOSE 8000

# Readiness = models loaded. curl is not in the slim image, so use Python.
HEALTHCHECK --interval=15s --timeout=5s --start-period=120s --retries=5 \
  CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=4).status == 200 else 1)"

# One Uvicorn worker per container: Prometheus metrics live in process memory, and scaling is
# done with more containers/pods (HPA), not more workers. Uvicorn trusts X-Forwarded-For only from
# the addresses in $FORWARDED_ALLOW_IPS (default 127.0.0.1); set it to the proxy's address range
# behind an ingress, never to "*" when port 8000 is reachable directly.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
