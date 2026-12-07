# Deployment: Docker, Kubernetes, Prometheus, Grafana (paper §III-E, plan phase P8)

> **Status, read this first.** Everything under `deploy/`, the two Dockerfiles and the helper scripts
> were written on a WSL machine that has **no Docker, no kubectl, no promtool, no kubeconform and
> no sudo**. **No image was built, no container was started, nothing was applied to a cluster, no
> Prometheus rule was evaluated and no Grafana dashboard was rendered.** The only check that ran
> is the Python static validator `scripts/validate_deploy.py` (see [§8](#8-what-was-validated-and-what-was-not)).
> The commands the owner still needs to run are listed there, word for word.

| Item | State |
|---|---|
| `backend/Dockerfile`, `Dockerfile` (web), `.dockerignore` files | written, statically checked, **not built** |
| `deploy/docker-compose.yml` | written, statically checked, **not run** (`docker compose config` not run either) |
| `deploy/k8s/` | written, statically checked, **not applied** (no `kubectl --dry-run`, no kubeconform) |
| `deploy/prometheus/` (scrape config, `alerts.yml`, `alerts.test.yml`) | written, statically checked, **promtool not run** |
| `deploy/grafana/` (datasource, provider, dashboard JSON) | written, statically checked, **never loaded into Grafana; no screenshot** |
| `scripts/dev.sh` | `bash -n` passed; `help`, unknown-command and missing-artefact paths exercised; Docker paths not run |
| `scripts/dev.ps1` | written; **not parsed** (no PowerShell on this machine) |
| P8.8 fault isolation, P8.11 alert firing | **not done**: procedures in §9 and §10 |

---

## 1. What is where

```
backend/Dockerfile            api image: python:3.11-slim, multi-stage, non-root, no PyTorch
backend/.dockerignore
Dockerfile                    web image: node:22-alpine, Next.js standalone output, non-root
.dockerignore
deploy/docker-compose.yml     web, api, db, cache, migrate-seed, prometheus, grafana
deploy/docker-compose.gpu.yml BioMedLM inference server overlay. Owned by P4b.13, not by this phase
deploy/k8s/                   namespace, configmap, secrets.example, pvc, postgres, redis, api, web,
                              migrate-job, ingress, hpa, artifacts-loader, kustomization
deploy/prometheus/            prometheus.yml, alerts.yml, alerts.test.yml (promtool unit tests)
deploy/grafana/               provisioning/{datasources,dashboards}, dashboards/medlink-overview.json
scripts/dev.sh | dev.ps1      up, down, migrate, seed, test, build-kb, train, logs, ps, validate
scripts/validate_deploy.py    static checks (Python + PyYAML)
```

Ports (same as `plan/03-target-architecture.md` §2):

| Service | Host port | In-network address |
|---|---|---|
| web (Next.js) | 3000 | `web:3000` |
| api (FastAPI, `/docs`, `/metrics`, `/healthz`, `/readyz`) | 8000 | `api:8000` |
| db (PostgreSQL 16) | 127.0.0.1:5432 | `db:5432` |
| cache (Redis 7) | 127.0.0.1:6379 | `cache:6379` |
| prometheus | 9090 | `prometheus:9090` |
| grafana | 3001 | `grafana:3000` |

The service names `web`, `api`, `db` and `cache` are the same in compose and in Kubernetes, so
`DATABASE_URL=...@db:5432/...`, `REDIS_URL=redis://cache:6379/0` and `BACKEND_URL=http://api:8000`
work unchanged in both.

## 2. One-time machine setup (Windows + WSL, for the owner)

### 2.1 Turn on Docker Desktop's WSL integration

1. Install Docker Desktop for Windows. During setup keep **Use WSL 2 instead of Hyper-V** selected.
2. Start Docker Desktop. In **Settings → General**, make sure **Use the WSL 2 based engine** is ticked.
3. In **Settings → Resources → WSL integration**, tick **Enable integration with my default WSL
   distro** and switch on the distro this repo is used from (e.g. `Ubuntu`). Click **Apply & restart**.
4. Open a new WSL terminal and check: `docker version` and `docker compose version`. Both must show
   a *Server* / Compose v2 section. If `docker` is not found, run `wsl --shutdown` in PowerShell,
   then reopen the WSL terminal. No `sudo` and no `docker` group are needed: Desktop provides the socket.

### 2.2 Move Docker's disk image to `E:` (C: has only about 16 GB free)

Docker keeps all images, build cache and volumes in one virtual disk (`.vhdx`) that is on `C:` by default.
Move it **before the first build**:

- **Current Docker Desktop:** Quit any running containers. **Settings → Resources → Advanced →
  Disk image location → Browse**, choose e.g. `E:\DockerDesktop`, then **Apply & restart**. Docker
  moves the disk (`docker_data.vhdx`) itself. The same page has a **Virtual disk limit**. Set one
  that fits `E:`.
- **Older Docker Desktop (separate `docker-desktop-data` distro, no "Disk image location" field):**
  in PowerShell, with Docker Desktop quit:
  ```powershell
  wsl --shutdown
  mkdir E:\Docker\wsl
  wsl --export docker-desktop-data E:\Docker\docker-desktop-data.tar
  wsl --unregister docker-desktop-data
  wsl --import docker-desktop-data E:\Docker\wsl E:\Docker\docker-desktop-data.tar --version 2
  del E:\Docker\docker-desktop-data.tar
  ```
  Then start Docker Desktop again.
- Check: `docker info` works, the `.vhdx` is under `E:\`, and `C:` free space did not drop after a
  build. `docker system df` shows what is using space. `docker builder prune` and `docker image prune`
  reclaim it. The `.vhdx` does not shrink by itself: compact it with `Optimize-VHD` (Hyper-V module)
  or `diskpart` → `select vdisk file=...` → `compact vdisk` while Docker is stopped.
- Optional: the WSL distro's own disk (`ext4.vhdx`) also lives on `C:`. Recent WSL versions can move
  it with `wsl --manage <distro> --move E:\WSL\<distro>`. Older ones use `wsl --export`/`--import` as above.

Budget: the stack pulls `postgres:16-alpine`, `redis:7-alpine`, `prom/prometheus`, `grafana/grafana`
and builds two images (the web build stage holds a full `node_modules`, and the api image carries
ChromaDB's dependency tree, onnxruntime, xgboost and the ONNX MiniLM model). No size was measured
here. Run `docker system df` after the first build and record it.

## 3. Local stack (docker compose)

Before `up`: create the environment file and the artefacts. Artefacts are **mounted, not baked
into the image**:

```bash
cp .env.example .env            # fill in JWT_SECRET, FIELD_ENCRYPTION_KEY, GROQ_API_KEY or LLM_PROVIDER=mock, SEED_*_PASSWORD
scripts/dev.sh train            # ml/artifacts: XGBoost JSON, ... (local Python venv)
scripts/dev.sh build-kb         # ml/artifacts/chroma
scripts/dev.sh up               # = docker compose --env-file .env -f deploy/docker-compose.yml up --build -d
```

Windows PowerShell: `.\scripts\dev.ps1 up` (same commands). Without the helpers, run this from the repo root:
`docker compose --env-file .env -f deploy/docker-compose.yml up --build`. The plan's shorter form
`docker compose -f deploy/docker-compose.yml up --build` also works. It then uses the defaults in the compose
file for the `${...}` values (Postgres user/password `medlink`, matching `.env.example`'s `DATABASE_URL`).
Every container that needs app settings still reads `../.env` through `env_file`.

Start-up order (enforced with `depends_on` conditions): `db` and `cache` healthy →
`migrate-seed` (one-shot: `alembic upgrade head && python -m seeds`) completes → `api` healthy
(`/readyz` = 200, with up to 120 s start period for model loading) → `web`. `prometheus` starts with the api,
and `grafana` starts after Prometheus is healthy.

Then: web <http://localhost:3000>, API docs <http://localhost:8000/docs>, Prometheus
<http://localhost:9090> (Alerts tab), Grafana <http://localhost:3001> (dashboard *MedLink overview* is
the home dashboard).

Other helper commands: `migrate`, `seed` (both run in the api image via the `migrate-seed`
service), `test` (backend + ml pytest suites with the local Python), `logs [svc]`, `ps`, `down`,
`validate`.

### 3.1 Settings the compose file adds or expects

| Where | Variable | Value / note |
|---|---|---|
| api, migrate-seed | `ARTIFACTS_DIR`, `CHROMA_DIR`, `TABLES_DIR` | `/app/artifacts`, `/app/artifacts/chroma`, `/app/tables` (override `.env`) |
| api, migrate-seed mounts | | `ml/artifacts` → `/app/artifacts` (ro), `ml/artifacts/chroma` → `/app/artifacts/chroma` (rw: Chroma's SQLite opens files for writing), `ml/data/tables` → `/app/tables` (ro) |
| web | `BACKEND_URL` | `http://api:8000`, as build arg **and** runtime env. Next.js evaluates `rewrites()` at `next build`, so the target is baked into the image |
| web | no `env_file` | the web container gets no secret at all |
| db | `POSTGRES_USER/PASSWORD/DB` | `${POSTGRES_*:-medlink}`. Keep them consistent with `DATABASE_URL` |
| grafana | `GRAFANA_ADMIN_USER/PASSWORD` | default `admin`/`admin` (Grafana's own default; local only). Set it in `.env` |
| optional | `DB_HOST_PORT`, `REDIS_HOST_PORT`, `PROMETHEUS_VERSION`, `GRAFANA_VERSION` | defaults 5432, 6379, v2.55.1, 11.3.0 |

`.env.example` does not list `POSTGRES_*` or `GRAFANA_ADMIN_*` yet (the file is owned elsewhere). The
compose defaults keep it working without them.

### 3.2 The images

- **api** (`backend/Dockerfile`): the builder stage creates `/opt/venv` from the dependency list in
  `backend/pyproject.toml`. It installs the dependencies, not the project; the source is copied
  as-is. The build fails if anything pulls in PyTorch. `xgboost` is replaced by `xgboost-cpu`
  (build arg `XGBOOST_PKG`) to avoid the CUDA NCCL wheel. If the model JSON needs the exact training
  version, pin it there.
  The runtime stage runs as user `app` (uid 1000, build arg `APP_UID`) and starts one Uvicorn worker
  (`uvicorn app.main:app --host 0.0.0.0 --port 8000`; Prometheus metrics are per process, so we scale
  with containers, not workers).
  **Embedder:** ChromaDB's ONNX all-MiniLM-L6-v2 (a sentence-embedding model, not a language model)
  is fetched into `/home/app/.cache/chroma` at build time (`PREFETCH_ONNX=1`), so the container needs
  no network at start. With `PREFETCH_ONNX=0`, mount a volume at `/home/app/.cache/chroma` instead.
  **No LLM weights are ever downloaded or baked in.** The LLM is a remote provider (Groq, or a
  remote BioMedLM server) or the mock.
  Uvicorn trusts `X-Forwarded-For` only from `$FORWARDED_ALLOW_IPS` (default 127.0.0.1). Do not set it to `*`
  where port 8000 is directly reachable, because the per-IP rate limit depends on it.
- **web** (root `Dockerfile`): `npm ci` → `next build` with `BACKEND_URL` → copy
  `.next/standalone`, `.next/static`, `public` into a clean `node:22-alpine` and run `node server.js`
  as user `nextjs` (uid 1001). The build fails with a clear message if `next.config.mjs` lacks
  `output: "standalone"`.

### 3.3 GPU overlay (BioMedLM), not for this machine

`deploy/docker-compose.gpu.yml` (P4b.13) adds the BioMedLM inference server for hosts with an
NVIDIA GPU: `docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.gpu.yml up --build`,
with `LLM_PROVIDER=biomedlm_remote` and `BIOMEDLM_URL`/`BIOMEDLM_TOKEN` as set out in that file.
**Do not pull or build it on this machine.** By the owner's instruction no generative model weights
are downloaded here.

## 4. Monitoring

### 4.1 Metrics

Prometheus scrapes `api:8000/metrics` every 15 s as `job="medlink-api"`.

| Metric | Type | Labels | Source |
|---|---|---|---|
| `http_requests_total` | counter | `handler`, `method`, `status` (grouped: `2xx`, `5xx`, …) | prometheus-fastapi-instrumentator |
| `http_request_duration_seconds` | histogram | `handler`, `method` | same |
| `http_request_duration_highr_seconds` | histogram | none | same |
| `http_request_size_bytes`, `http_response_size_bytes` | summary | `handler` | same |
| `medlink_pipeline_stage_seconds` | histogram | `stage` | `backend/app/metrics.py` |
| `medlink_chat_status_total` | counter | `status` | same |
| `medlink_llm_provider_total` | counter | `provider` | same |
| `medlink_llm_fallback_total` | counter | none | same |
| `medlink_urgency_total` | counter | `level` | same |
| `medlink_bookings_total` | counter | `result` | same |
| `medlink_prompt_trimmed_total` | counter | none | same |

**Required api change for `HighChatLatency`:** the instrumentator's default latency buckets for
`http_request_duration_seconds` are `(0.1, 0.5, 1)`. With them the computed p95 can never go above 1 s,
so the 11 s alert can never fire and the latency panels saturate at 1 s. The api must call
`Instrumentator(...).instrument(app, latency_lowr_buckets=(0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 11, 15, 20, 30, 60))`.
At the time of writing `backend/app/main.py` uses the default (reported to the backend owner).

### 4.2 Alerts (`deploy/prometheus/alerts.yml`)

| Alert | Condition | For |
|---|---|---|
| `HighChatLatency` | p95 of `handler="/api/v1/chat"` over 5 min > 11 s (the paper's p95 estimate) | 10 m |
| `HighErrorRate` | 5xx share of requests (excluding `/metrics`, `/healthz`, `/readyz`) > 5 % | 5 m |
| `LLMFallbackSpike` | `rate(medlink_llm_fallback_total) / rate(medlink_llm_provider_total)` > 20 % | 10 m |
| `ApiDown` | `up{job="medlink-api"} == 0` | 1 m |

The fallback ratio assumes both counters count the same unit (one increment per LLM call / per
reply). If they don't, the ratio needs adjusting. No Alertmanager is configured: alerts show on
Prometheus' *Alerts* page. To notify someone, add an `alerting:` block and an Alertmanager service.
`alerts.test.yml` holds promtool unit tests (one firing and one quiet case per alert, except
`ApiDown` which has firing/not-yet cases). They are **untested here**.

### 4.3 Grafana

Provisioned datasource `Prometheus` (uid `prometheus`, `http://prometheus:9090`) and the dashboard
*MedLink overview* (`deploy/grafana/dashboards/medlink-overview.json`, folder *MedLink*):
stat row (targets up, request rate, 5xx ratio, chat p95), request rate by status class, error rate
(4xx/5xx, 5 % line), latency p50/p95 (chat and all, 11 s line), pipeline stage p95 (extract, match,
classify, retrieve, explain, triage, total), chat status mix, urgency mix, LLM provider mix (over
the selected range), bookings per minute, LLM fallback ratio (20 % line), prompts trimmed per minute.

**No screenshot exists.** The dashboard has never been rendered. After a few chats on a running
stack, save one as `docs/img/grafana-overview.png` for the README (P8.10).

## 5. Kubernetes (`deploy/k8s/`)

Objects (namespace `medlink`): ConfigMap `medlink-config`; Secret `medlink-secrets` (template only:
`secrets.example.yaml`); PVCs `medlink-artifacts` (subPaths `artifacts/`, `tables/`) and
`medlink-chroma`; StatefulSets + headless Services `db` (PostgreSQL 16, 5 Gi) and `cache` (Redis 7,
1 Gi); Deployments + Services `api` (2 replicas, port 8000) and `web` (2 replicas, port 3000); Job
`migrate-seed`; Ingress `medlink` (ingress-nginx, TLS secret `medlink-tls`, host `medlink.local`,
`/api/v1` → api, `/` → web); HPA `api`. `kustomization.yaml` lists everything except the secrets
template and the one-off `artifacts-loader.yaml` pod.

- **Probes:** api readiness `GET /readyz`, liveness `GET /healthz`, and a startup probe on `/healthz`
  with up to 3 min for model loading. web probes `GET /`. Postgres and Redis use `pg_isready` and `redis-cli ping`.
- **Resources:** every container has requests and limits (api 500m/1 Gi → 2 CPU/2 Gi; web 100m/256 Mi →
  1 CPU/512 Mi; db 250m/256 Mi → 1 CPU/1 Gi; cache 100m/128 Mi → 500m/512 Mi). These are starting
  values, not measured.
- **Security:** api/web/job pods run as non-root with `allowPrivilegeEscalation: false`, all
  capabilities dropped, and `RuntimeDefault` seccomp. `ENVIRONMENT=prod` in the ConfigMap, so the api
  refuses to start with missing secrets. A `CHANGE_ME` Fernet key fails too, which is intended.
  `COOKIE_SECURE=true` because the site is served over HTTPS.
- **Autoscaling (P8.6):** HPA on the api, CPU 70 %, 2–6 replicas. **This is valid because the api is
  stateless**: chat session memory is in Redis (random session id, TTL 30 min), all other state
  is in PostgreSQL, the models are mounted read-only, and each pod copies the Chroma index into its
  own `emptyDir` with an init container, so no SQLite file is shared between replicas. The HPA needs
  metrics-server.
- **Storage caveat:** the artefact PVCs are `ReadWriteOnce`. That is fine on a single-node local
  cluster (all replicas on one node). A multi-node cluster needs a ReadOnlyMany/ReadWriteMany class
  or an artefact image.
- **Metrics in k8s:** api pods carry `prometheus.io/scrape|port|path` annotations. No Prometheus is
  deployed by these manifests. Use kube-prometheus-stack (PodMonitor on namespace `medlink`, keeping
  `job="medlink-api"`) or `kubectl port-forward` to scrape.
- **Readiness and Redis:** `/readyz` currently marks Redis as *required*. In Kubernetes a Redis
  outage therefore takes **every** api pod out of the Service, including doctor search and
  booking. That conflicts with the fault-isolation goal of P8.8 (reported to the backend owner:
  consider reporting Redis as degraded rather than not-ready).

### 5.1 Apply to a local cluster (P8.7, still to do)

Docker Desktop: **Settings → Kubernetes → Enable Kubernetes** (or use `kind`). Check that RAM and `E:` disk allow it.

```bash
# 0. images (Docker Desktop's cluster sees the local image store; for kind: kind load docker-image ...)
docker compose --env-file .env -f deploy/docker-compose.yml build api web
#    kind only:  kind load docker-image medlink/api:local medlink/web:local

# 1. cluster add-ons: ingress-nginx and metrics-server, from their current release manifests
#    (see each project's install docs; on Docker Desktop/kind metrics-server needs --kubelet-insecure-tls)

# 2. namespace, secrets (real values in a file OUTSIDE git), TLS
kubectl apply -f deploy/k8s/namespace.yaml
cp deploy/k8s/secrets.example.yaml ~/medlink-secrets.yaml   # edit every CHANGE_ME
kubectl apply -f ~/medlink-secrets.yaml
mkcert medlink.local                                         # or openssl self-signed
kubectl -n medlink create secret tls medlink-tls --cert=medlink.local.pem --key=medlink.local-key.pem

# 3. everything else
kubectl apply -k deploy/k8s

# 4. fill the artefact PVCs once, then restart the api so the init container copies Chroma
kubectl apply -f deploy/k8s/artifacts-loader.yaml
kubectl -n medlink wait --for=condition=Ready pod/artifacts-loader --timeout=2m
kubectl -n medlink cp ml/artifacts/.        artifacts-loader:/data/artifacts/artifacts
kubectl -n medlink cp ml/data/tables/.      artifacts-loader:/data/artifacts/tables
kubectl -n medlink cp ml/artifacts/chroma/. artifacts-loader:/data/chroma
kubectl -n medlink delete pod artifacts-loader
kubectl -n medlink rollout restart deployment/api

# 5. wait and check
kubectl -n medlink wait --for=condition=complete job/migrate-seed --timeout=10m
kubectl -n medlink rollout status deployment/api
kubectl -n medlink rollout status deployment/web
kubectl -n medlink get pods,svc,ingress,hpa
# hosts file (Windows: C:\Windows\System32\drivers\etc\hosts):  127.0.0.1 medlink.local
curl -k https://medlink.local/api/v1/specialties
curl -k -X POST https://medlink.local/api/v1/chat -H 'content-type: application/json' \
     -d '{"message":"I have had a headache and fever since yesterday"}'
```

Record the commands and an output summary here when this has been done, then tick P8.7.

## 6. Configuration reference for Kubernetes

ConfigMap `medlink-config`: `ENVIRONMENT=prod`, `COOKIE_SECURE=true`, `REDIS_URL=redis://cache:6379/0`,
`CORS_ORIGINS=https://medlink.local`, `LLM_PROVIDER=groq`, `GROQ_MODEL`, `EMBEDDER_BACKEND=onnx`,
`TAU=0.70`, `TOP_K=5`, `TOP_M=3`, `RAG_MIN_SIM=0.40`, `SESSION_TTL_SECONDS=1800`, `POSTGRES_USER`,
`POSTGRES_DB`, `FORWARDED_ALLOW_IPS`. The api container also sets `ARTIFACTS_DIR=/app/artifacts`,
`CHROMA_DIR=/app/chroma` and `TABLES_DIR=/app/tables` explicitly.
Secret `medlink-secrets`: `POSTGRES_PASSWORD`, `DATABASE_URL` (same password), `JWT_SECRET`,
`FIELD_ENCRYPTION_KEY` (Fernet), `GROQ_API_KEY`, `BIOMEDLM_URL`, `BIOMEDLM_TOKEN`, `SEED_*_PASSWORD`.

## 7. Production notes

Replace the Postgres and Redis StatefulSets with managed services by pointing `DATABASE_URL` /
`REDIS_URL` at them; nothing else changes. Encrypt volumes at rest. Use cert-manager for TLS, push
images to a registry (and drop `:local` / `IfNotPresent`), and narrow `FORWARDED_ALLOW_IPS` to the
ingress pod range.

## 8. What was validated, and what was not

**Ran (2026-12-07, this machine):** `python scripts/validate_deploy.py` → *546 checks passed, 0 failed*
(warnings: `ml/artifacts/chroma` not built yet; no PowerShell to parse `dev.ps1`). Its mutation
behaviour was spot-checked: renamed metrics or labels, a broken Service selector, a wrong probe path
or port name, a real-looking secret, a wrong HPA target, `USER root`, a wrong published port, a
missing PVC and a wrong `depends_on` condition each make it fail. It checks:

- Dockerfiles: base images (`python:3.11-slim`, `node:22-alpine`), multi-stage, non-root final
  stage, no torch install, uvicorn command and port, no artefacts copied in, standalone output
  copied, no `NEXT_PUBLIC_*`, `.dockerignore` excludes `.env`/`node_modules`/tests/venv.
- Compose: all seven services; health checks; `depends_on` targets and conditions (healthy
  targets have health checks, `service_completed_successfully` only on the one-shot); ports
  3000/8000/9090/3001; `env_file: ../.env`; artefact/table/Chroma mounts and read-only flags; container
  paths; `BACKEND_URL` for web (env and build arg); build contexts contain their Dockerfile; named
  volumes declared; Prometheus/Grafana mounts match the paths their configs use.
- Kubernetes: every document parses and has apiVersion/kind/name/namespace; kustomization files
  exist; selectors match pod labels; every Service selects exactly one workload and targets an
  existing container port; Ingress backends exist and TLS covers the host; probe ports exist; api
  probes are `/readyz` and `/healthz`; every container has requests and limits; PVC, ConfigMap and
  Secret references (including individual keys) resolve; StatefulSets use headless Services; the
  Secret holds placeholders only; HPA = Deployment api, 2–6, CPU 70 %, and the api has a CPU request;
  `DATABASE_URL`/`REDIS_URL` hosts match Service names.
- PromQL (alerts, alert tests, dashboard): only the metric names in §4.1 (with `_bucket/_sum/_count`)
  and `up`; only labels those metrics have (plus `job`, `instance`, `le`); grouping labels exist;
  thresholds and `for:` durations as specified. Stage names in the dashboard exist in
  `backend/app/metrics.py` `STAGES`, and each `medlink_*` metric is defined there with the right type.
- Grafana: datasource uid used by every panel and target; provider path = compose mount; JSON
  valid; unique panel ids; no overlapping panels; a panel for each required view.
- Scripts: every required command exists in both helpers; `bash -n scripts/dev.sh`.

**Not run (the owner should run these and paste a summary here):**

```bash
# compose
docker compose --env-file .env -f deploy/docker-compose.yml config --quiet
docker build -f backend/Dockerfile -t medlink/api:local backend
docker build -t medlink/web:local .
docker run --rm medlink/api:local python -c "import importlib.util as u; assert u.find_spec('torch') is None"
scripts/dev.sh up && scripts/dev.sh ps          # all services healthy (06-verification A1)
curl -s localhost:8000/readyz                    # 200, every component ok (A2)

# kubernetes: client dry-run needs a reachable cluster context for API discovery; kubeconform does not
kubectl apply --dry-run=client -k deploy/k8s
kubectl apply --dry-run=client -f deploy/k8s/secrets.example.yaml -f deploy/k8s/artifacts-loader.yaml
kubectl kustomize deploy/k8s | kubeconform -strict -summary -
kubeconform -strict -summary deploy/k8s/secrets.example.yaml deploy/k8s/artifacts-loader.yaml
#   without a local kubeconform:
#   kubectl kustomize deploy/k8s | docker run --rm -i ghcr.io/yannh/kubeconform:latest -strict -summary -

# prometheus
promtool check config deploy/prometheus/prometheus.yml
promtool check rules  deploy/prometheus/alerts.yml
promtool test rules   deploy/prometheus/alerts.test.yml
#   without a local promtool:
#   docker run --rm -v "$PWD/deploy/prometheus:/w:ro" -w /w --entrypoint promtool prom/prometheus:v2.55.1 check config prometheus.yml
#   docker run --rm -v "$PWD/deploy/prometheus:/w:ro" -w /w --entrypoint promtool prom/prometheus:v2.55.1 test rules alerts.test.yml

# scripts
pwsh -NoProfile -Command "[System.Management.Automation.Language.Parser]::ParseFile('scripts/dev.ps1',[ref]\$null,[ref]\$null) | Out-Null"
```

## 9. P8.8 fault-isolation check (procedure, not yet run)

The paper says a fault in one layer does not degrade the others. On the running compose stack,
write down what actually happens:

1. **LLM provider down.** In `.env` set `LLM_PROVIDER=biomedlm_remote` and
   `BIOMEDLM_URL=http://10.255.255.1:8001` (non-routable, so every call times out), or use an invalid
   `GROQ_API_KEY`. Recreate the api (`docker compose --env-file .env -f deploy/docker-compose.yml up -d api`). Send
   a chat. Expected: 200 with `predictions`, `specialty`, `urgency` and `recommended_doctors`,
   `llm_provider: "template"`, and `medlink_llm_fallback_total` rising.
2. **Redis down.** `docker compose ... stop cache`. Call `GET /api/v1/doctors?specialty=...` and
   book a slot as the demo patient (log in **before** stopping Redis if login's rate limiter needs
   it). Expected: doctor search and booking work; chat answers single-turn with a clear message.
   Note: `/readyz` returns 503 while Redis is down (Redis is a required component), so the api
   container shows *unhealthy* (compose does not restart it). Under Kubernetes the pods would be
   taken out of rotation (see §5).
3. Restore (`start cache`, revert `.env`) and record the observed responses here.

## 10. P8.11 trigger each alert once (procedure, not yet run)

No debug flag or test-only code is needed. Use real faults on the compose stack and watch
<http://localhost:9090/alerts>:

| Alert | How to trigger | Expect firing after |
|---|---|---|
| `ApiDown` | `docker compose ... stop api` | ~1–2 min |
| `HighErrorRate` | `docker compose ... stop db`, then loop `curl localhost:8000/api/v1/doctors` (or another DB-backed route) a few times per second for 6+ min | ~5–6 min |
| `LLMFallbackSpike` | the unreachable `BIOMEDLM_URL` from §9.1, then a chat every ~5 s (stay under the 30/min chat rate limit) for 11+ min | ~10–11 min |
| `HighChatLatency` | same set-up: every chat waits for the LLM timeout (15 s per call in P4b.12), so chat p95 > 11 s. Requires the latency-bucket change in §4.1 | ~10–11 min |

Restore everything afterwards and record which alerts fired and when. The rule logic itself can be
checked without a stack: `promtool test rules deploy/prometheus/alerts.test.yml`.
