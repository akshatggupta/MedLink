# MedLink

MedLink takes a patient from a free-text complaint to a booked appointment in one web app. The
user describes how they feel. The app extracts the symptoms, ranks likely conditions with an
XGBoost classifier, explains them in plain language from retrieved MedlinePlus passages, gives an
urgency level and a specialty, lists nearby doctors of that specialty on a map, and lets the user
book a slot. The booking then shows on the patient dashboard and the doctor dashboard.

This repository implements the system described in the ICISCS 2026 paper (Paper ID 319). The
paper's central design rule is kept in code: **the language model never predicts or re-ranks
diseases, and XGBoost never reads free text** (`backend/app/pipeline/classifier.py`
`validate_x`, `backend/app/llm/base.py`).

> **Research prototype. Not a medical device.** MedLink does not diagnose and does not
> prescribe. It is not clinically validated. Every reply ends with the consult-a-doctor line
> (`backend/app/safety_text.py`). Red-flag symptoms always produce the go-to-hospital message.
> All doctors, clinics and accounts in the seed data are fictitious.

## Architecture

```mermaid
flowchart LR
  subgraph Presentation
    W["Next.js 16 / React 19<br/>patient UI + doctor dashboard<br/>app/, components/"]
  end
  subgraph Application
    A["FastAPI (async)<br/>auth, doctors, appointments, chat<br/>backend/app/routers/"]
  end
  subgraph "AI engine: backend/app/pipeline/"
    S1["1 extract phrases (LLM or fallback)<br/>+ Eq. 1 match, tau = 0.70"]
    S2["2 XGBoost top-k, k = 5"]
    S3["3 retrieve m = 3 from ChromaDB<br/>cut-off 0.40"]
    S4["4 explanation text (LLM or template)<br/>+ specialty lookup + urgency"]
    S1 --> S2 --> S3 --> S4
  end
  subgraph Data
    P[(PostgreSQL)]
    R[(Redis: session bits, cache, rate limits)]
    C[(ChromaDB: MedlinePlus chunks)]
  end
  subgraph Operations
    M["Prometheus + Grafana<br/>deploy/"]
  end
  W -- "/api/v1 (rewrite)" --> A
  A --> S1
  A --> P
  A --> R
  S3 --> C
  M -. "scrape /metrics" .-> A
```

The LLM sits behind a provider chain (`backend/app/llm/router.py`): BioMedLM on a remote GPU
server, Groq `openai/gpt-oss-20b`, or a deterministic mock. If none can run, the app works in
template mode: deterministic phrase extraction and a template explanation built from the
classifier's candidates and the retrieved passages. Details, settings and deviations are in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Paper component → where it lives

| Paper component | Code |
|---|---|
| Dataset, de-duplication, 80/20 stratified split (Table II) | `ml/src/vocab.py`, `ml/src/prepare_data.py`, `ml/eval/profile_dataset.py` |
| DT / RF / XGBoost training (Table IV, Fig. 4) | `ml/src/train_classifiers.py`, `ml/eval/eval_classifier.py` |
| Generator corpus (§III-B, "route B") | `ml/src/build_generator_structure.py`, `ml/src/generate_corpus.py`, `ml/src/generator_config.yaml` |
| Eq. 1 symptom matching | `backend/app/pipeline/matcher.py`, `ml/src/build_symptom_index.py`, `ml/data/tables/symptom_aliases.csv` |
| Phrase extraction (stage 1) | `backend/app/pipeline/extractor.py`, `backend/app/pipeline/fallback_extract.py` |
| Eq. 2 classifier P(d \| x), top-k | `backend/app/pipeline/classifier.py` |
| Retrieval, q′ = q + names(D_k) (stage 3) | `backend/app/pipeline/retriever.py` |
| Knowledge base: chunk, embed, index (§III-D) | `ml/src/build_kb.py`, `ml/src/kb_*.py`, `backend/app/pipeline/embedding.py` |
| Eq. 4 prompt and explanation (stage 4) | `backend/app/pipeline/generator.py`, `backend/app/llm/` |
| Eq. 3 specialty lookup h | `backend/app/pipeline/specialty.py`, `ml/data/tables/disease_specialty.csv` |
| Urgency and red flags | `backend/app/pipeline/triage.py`, `ml/data/tables/red_flags.yaml` |
| Semantic guardrail (replaces the keyword filter, §IV-D) | `backend/app/pipeline/guardrail.py`; old filter kept in `ml/eval/legacy_keyword_guardrail.py` |
| Follow-up questions, conversation memory | `backend/app/pipeline/followup.py`, `backend/app/pipeline/session.py` |
| Online pipeline, Fig. 3 | `backend/app/pipeline/orchestrator.py` |
| BioMedLM QLoRA fine-tune | `ml/src/make_finetune_data.py`, `ml/notebooks/biomedlm_qlora_t4.ipynb` |
| BioMedLM serving (4-bit NF4, float16) | `ml/inference_server/server.py`, `backend/app/llm/biomedlm_local.py`, `backend/app/llm/biomedlm_remote.py` |
| Groq prototype model (Table III) | `backend/app/llm/groq.py` |
| Doctor discovery (map), booking, dashboards (§I-C, Fig. 5) | `backend/app/routers/doctors.py`, `scheduling.py`, `appointments.py`, `doctor_portal.py`; `app/doctors`, `app/doctor/[id]`, `app/dashboard`, `app/doctor-dashboard`, `components/doctors/DoctorMap.tsx` |
| Safety and privacy (§V) | `backend/app/safety_text.py`, `backend/app/crypto.py`, `backend/app/security.py`, `backend/app/routers/me.py`, `app/privacy`, `app/account` |
| Docker, Kubernetes, Prometheus, Grafana | `backend/Dockerfile`, `Dockerfile`, `deploy/`, `backend/app/metrics.py`, `docs/DEPLOYMENT.md` |

## Paper vs implementation

Every row of Table III, "Proposed design" column. "Implemented" means the code exists and a test
or a [demo step](docs/DEMO.md) exercises it.

| Layer | Proposed design (Table III) | Status | Code and evidence |
|---|---|---|---|
| Front end | React / Flutter client | **Implemented with a deviation:** React 19 on Next.js 16; no Flutter client. Patient UI and doctor dashboard both exist. | `app/`, `components/`; `e2e/smoke.spec.ts` (written, not yet run); demo steps 1–4 |
| Back end | FastAPI, asynchronous | **Implemented** | `backend/app/main.py`, `backend/app/routers/`; `backend/tests/` |
| Storage | PostgreSQL | **Implemented.** Redis (slide 7, not in Table III) is also used: session bits, doctor-list cache, rate limits. | `backend/app/models.py`, `backend/alembic/`, `backend/app/pipeline/session.py`; `backend/tests/test_migrations_seeds.py` (embedded PostgreSQL via `pgserver`) |
| Chatbot: RAG, ChromaDB | RAG over ChromaDB | **Implemented.** The real index is not in git; build it with `ml/src/build_kb.py`. The `integration` tests against the real index pass (6 / 6). | `backend/app/pipeline/retriever.py`, `ml/src/build_kb.py`; `backend/tests/pipeline/test_retriever.py` |
| Chatbot: BioMedLM (QLoRA) | BioMedLM, QLoRA fine-tuned | **Not implemented (code written, not run).** No adapter has been trained and nothing has run on a GPU. Without it, text comes from Groq `gpt-oss-20b` (the paper's released-prototype model) or from the template. | `ml/notebooks/biomedlm_qlora_t4.ipynb`, `ml/inference_server/`, `backend/app/llm/biomedlm_*.py`; CPU tests with a fake engine only |
| Disease ranking | XGBoost on 377-d symptom vector | **Implemented.** Trained on the public file. Shipped model (tuned settings, chosen on validation data): top-1 83.25 %, top-5 97.39 %. With the paper-default settings: 79.01 % / 95.98 % (paper: 97.43 % top-1; see Results). | `ml/src/train_classifiers.py`, `backend/app/pipeline/classifier.py`; `backend/tests/test_classifier.py`, `ml/tests/test_classifier.py` |
| Deployment | Docker, Kubernetes, Prometheus, Grafana | **Implemented with a deviation:** written and checked statically only. No image built, nothing applied to a cluster, no rule evaluated, no dashboard rendered. | `deploy/`, `scripts/validate_deploy.py`; [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) §8 |

Other statements in the paper:

| Paper statement | Status | Where |
|---|---|---|
| Eq. 1 with τ = 0.70 over MiniLM embeddings | Implemented with two deviations: each symptom is matched against its name **and** 2–5 lay aliases, and a per-phrase margin δ = 0.02 keeps only a phrase's best matches (Eq. 1 as written is `margin=None`; see [EVALUATION §E9](docs/EVALUATION.md#e9--ablation-matcher-margin-documentation-only)) | `matcher.py`; [ARCHITECTURE §Eq. 1](docs/ARCHITECTURE.md#alias-extension-to-eq-1-p22) |
| k = 5, m = 3, cut-off 0.40, chunks of 256 tokens with 32 overlap | Implemented | `backend/app/config.py`, `ml/src/kb_chunk.py` |
| Prompt u = [q ; D_k with P ; R_m] into BioMedLM | Implemented with a deviation: the lowest-ranked passage is trimmed if the 1024-token context overflows | `generator.py` `build_biomedlm_prompt`; [ARCHITECTURE](docs/ARCHITECTURE.md#token-budget-deviation-r4) |
| Adapters merged into the 4-bit NF4 weights | Written with a fallback to the unmerged adapter; not run | `biomedlm_local.py`; [ARCHITECTURE](docs/ARCHITECTURE.md#adapter-merge-p4b11) |
| Semantic guardrail replaces the keyword filter | Implemented | `guardrail.py`; `backend/tests/pipeline/test_guardrail.py`; demo step 3 |
| Red flags → go to hospital | Implemented; a red flag also switches the recommended specialty to Emergency Medicine (safety deviation from Eq. 3) | `triage.py`, `red_flags.yaml`; `backend/tests/pipeline/test_triage.py`; demo step 2 |
| Follow-up questions, remembers earlier answers | Implemented (memory = symptom bits only) | `followup.py`, `session.py`; `backend/tests/test_followup.py`, `test_session.py` |
| Nearby doctors, map-based; book without leaving the app | Implemented | `routers/doctors.py` (haversine sort), `DoctorMap.tsx`; `backend/tests/test_integration_flow.py`; demo step 1 |
| No chat messages stored on the server | Implemented: Redis keeps symptom bits and counters only | `session.py`; `backend/tests/test_chat_api.py::test_message_text_is_never_stored_or_logged` |
| DPDP: consent, minimisation, encryption at rest, roles | Implemented in the app: consent at sign-up, Fernet field encryption, RBAC, export and delete | `crypto.py`, `deps.py`, `routers/me.py`; `test_privacy.py`, `test_rbac.py`. Volume encryption is a deployment task |
| ClinicalBERT for query terms (§III-D) | Not implemented. MiniLM is used everywhere, as Eq. 1 and §III-D specify | `embedding.py` |
| Remedies for minor conditions | Partly: general self-care text only from retrieved passages, never drugs or doses | `triage.py` `self_care_allowed`, `generator.py` `check_output` |
| Retrieval, faithfulness, triage and external evaluation (§IV-B) | Not run (needs an LLM key, clinician labels or a GPU); end-to-end synthetic evaluation and guardrail evaluation were run | [`docs/EVALUATION.md`](docs/EVALUATION.md) |

## Quick start (Docker)

Needs Docker Desktop with Compose v2. The stack has never been built or started; see
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) (status table at the top).

```bash
cp .env.example .env     # set JWT_SECRET, FIELD_ENCRYPTION_KEY, POSTGRES_PASSWORD, SEED_*_PASSWORD,
                         # and GROQ_API_KEY or LLM_PROVIDER=mock (empty key = template mode)
# the model artefacts are mounted, not baked into the image: build them first (next section)
docker compose --env-file .env -f deploy/docker-compose.yml up --build
```

When `.env` sets `POSTGRES_PASSWORD`, use the same password in `DATABASE_URL`.

Then open the web app at <http://localhost:3000>, the API docs at <http://localhost:8000/docs>,
Prometheus at <http://localhost:9090> and Grafana at <http://localhost:3001>. `GET /readyz`
lists each pipeline component and the reason if one did not load.
`scripts/dev.sh up` (WSL/Linux) and `scripts\dev.ps1 up` (PowerShell) wrap the same command.

## Run without Docker (low-spec machine, no GPU, no local LLM)

Tested on WSL 2 with ~7.6 GB RAM. Needs the Python venv with the backend dependencies,
`npm install`, and the artefacts in `ml/artifacts/` (see "Rebuilding the artefacts").

```bash
scripts/run-local.sh init   # once: writes a git-ignored .env with generated secrets and demo logins
scripts/run-local.sh up     # embedded PostgreSQL + API on :8000 + web on :3000
scripts/run-local.sh down   # stops everything it started
API_PORT=8010 scripts/run-local.sh up   # if another program already uses port 8000 (web is rebuilt once)
```

No language model is downloaded or run. Replies are built from the classifier's candidates and the
retrieved MedlinePlus passages (`llm_provider: "template"`, labelled in the UI). Add
`GROQ_API_KEY` to `.env` for hosted-model wording. Redis is optional: without it chat is
single-turn and everything else works.

## Development setup (Windows)

The project was built in WSL 2 (Ubuntu) on Windows, with Python 3.11. Keep the virtualenv,
caches and datasets on a drive with space (`HF_HOME`, `PIP_CACHE_DIR`).

```bash
# Python (WSL shell, repo root)
python3.11 -m venv ../.venv && source ../.venv/bin/activate
# install the dependencies listed in backend/pyproject.toml (runtime + dev), as backend/Dockerfile does
python -c "import tomllib; p = tomllib.load(open('backend/pyproject.toml', 'rb'))['project']; print('\n'.join(p['dependencies'] + p['optional-dependencies']['dev']))" > /tmp/medlink-req.txt
pip install -r /tmp/medlink-req.txt
cd backend && python -m pytest          # unit tests; tests marked `integration` are skipped

# PostgreSQL and Redis from compose, then migrate, seed and run the API (from backend/)
docker compose --env-file ../.env -f ../deploy/docker-compose.yml up -d db cache
alembic upgrade head && python -m seeds
uvicorn app.main:app --reload --port 8000

# web (PowerShell or WSL, repo root); next.config.mjs proxies /api/v1 to BACKEND_URL
npm install
npm run dev                              # http://localhost:3000
```

Notes:
- `backend/app/config.py` reads environment variables, or a `.env` in the **current working
  directory**. When uvicorn runs from `backend/`, export the variables or put a `.env` there. Use
  `localhost` instead of the compose host names `db` and `cache` in `DATABASE_URL` / `REDIS_URL`.
- There is no `ml/requirements.txt` yet. The `ml/` scripts import pandas, pyarrow, numpy, scipy,
  scikit-learn, xgboost, matplotlib, pyyaml, chromadb, tokenizers and huggingface_hub. GPU-only
  packages are in `ml/requirements-gpu.txt`. Do not install them on a CPU machine.

## Rebuilding the artefacts

Generated files go to `ml/artifacts/` and `ml/reports/` (git-ignored except `symptoms.json`,
`diseases.json` and the reports). Every script takes `--help`.

**Classifier** (route A, the public dataset):

```bash
# 1. download the CSV named in ml/data/raw/MANIFEST.json to ml/data/raw/diseases_symptoms.csv
#    and check its SHA-256 against the manifest
python ml/src/prepare_data.py            # de-dup, split, P(s|d)   -> ml/reports/dataset_summary.json
python ml/src/train_classifiers.py       # DT, RF, XGBoost         -> ml/artifacts/xgb_model.json
python ml/eval/eval_classifier.py        # test split metrics      -> ml/reports/table_iv.json, table_iv.md
python ml/src/build_symptom_index.py     # Eq. 1 reference vectors -> ml/artifacts/*_embeddings.npy
python ml/eval/eval_matcher.py           # matcher at tau = 0.70   -> ml/reports/matcher.json
```

`scripts/dev.sh train` runs the first three steps only. Run `build_symptom_index.py` yourself:
the API needs its output. Route B (the §III-B generator) uses `build_generator_structure.py`,
`generate_corpus.py`, then the same scripts with `--corpus generated`.

**Knowledge base**:

```bash
python ml/src/build_kb.py --fetch        # MedlinePlus -> chunks -> ml/artifacts/chroma (+ kb_summary.json, kb_coverage.json)
```

If fewer than 70 % of the disease names reach the 0.40 cut-off, MedQuAD is added
(`--no-medquad` turns this off).

**BioMedLM fine-tune** (needs an NVIDIA T4, for example on Kaggle or Colab; never on the CPU
dev machine):

1. `python ml/src/make_finetune_data.py` (add `--with-explanations` when `GROQ_API_KEY` is set) →
   `ml/data/processed/finetune/`.
2. Upload that data, then run `ml/notebooks/biomedlm_qlora_t4.ipynb` (`kernel-metadata.json` for
   Kaggle). It writes the adapter `biomedlm_lora/` and reports `finetune_run.json`,
   `extraction_eval.json` and `biomedlm_gates.json`. Copy them unchanged into `ml/artifacts/` and
   `ml/reports/`.
3. Serve the model on the GPU host with `ml/inference_server/` (or
   `deploy/docker-compose.gpu.yml`). Set `LLM_PROVIDER=biomedlm_remote`, `BIOMEDLM_URL` (HTTPS)
   and `BIOMEDLM_TOKEN` in the API's `.env`.

## Environment variables

Full list: `.env.example` and `backend/app/config.py`. Secrets are read only by the API
container. The web container gets `BACKEND_URL` and nothing else, and no `NEXT_PUBLIC_*`
variable holds a key.

| Variable | Purpose |
|---|---|
| `DATABASE_URL`, `REDIS_URL` | PostgreSQL (asyncpg) and Redis |
| `JWT_SECRET`, `FIELD_ENCRYPTION_KEY` | Signing secret for the session cookies, Fernet key for encrypted fields. Required when `ENVIRONMENT=prod`; dev generates temporary ones |
| `LLM_PROVIDER` | `biomedlm_remote` \| `biomedlm_local` \| `groq` (default) \| `mock` |
| `GROQ_API_KEY`, `GROQ_MODEL` | Hosted model (default `openai/gpt-oss-20b`); empty key = template mode |
| `BIOMEDLM_URL`, `BIOMEDLM_TOKEN` | Remote BioMedLM inference server |
| `TAU`, `TOP_K`, `TOP_M`, `RAG_MIN_SIM` | Paper settings 0.70 / 5 / 3 / 0.40 (pinned by `backend/tests/test_config.py`) |
| `SESSION_TTL_SECONDS` | Chat memory lifetime in Redis (default 1800) |
| `ARTIFACTS_DIR`, `CHROMA_DIR`, `TABLES_DIR` | Where the API finds the model, index and tables |
| `CORS_ORIGINS`, `BACKEND_URL`, `COOKIE_SECURE` | Web origin, API address for the Next.js rewrite, cookie flag |
| `SEED_PATIENT_PASSWORD`, `SEED_DOCTOR_PASSWORD`, `SEED_ADMIN_PASSWORD` | Fictitious demo accounts created by `python -m seeds` |
| `POSTGRES_*`, `GRAFANA_ADMIN_*` | Compose service credentials (local only) |

## Results

Only numbers produced by a script in this repository are reported. The full write-up, with
caveats, is in [`docs/EVALUATION.md`](docs/EVALUATION.md).

Measured: `ml/reports/dataset_summary.json` (public CSV, route A):

| Quantity | Value |
|---|---|
| Rows / symptom features / disease classes | 246,945 / 377 / 773 |
| Exact duplicate (x, y) rows removed before the split | 57,298 → 189,647 rows remain |
| Train / test rows | 151,726 / 37,921 |
| Classes in test split | 698 (75 absent; 46 single-row classes kept in train only) |
| (x, y) pairs in both splits | 0 |
| Symptom vectors seen with more than one disease (after de-dup) | 12,634 vectors, 32,393 rows |
| Accuracy ceiling after de-dup (best any classifier can score) | 169,888 / 189,647 = 0.8958116922492841 |

The paper reports 97.43 % XGBoost accuracy (Table IV). On this public file no classifier can score
above the ceiling shown, so Table IV cannot be reproduced on route A.

| Quantity | Paper | Measured |
|---|---|---|
| Decision Tree / Random Forest / XGBoost accuracy | 91.84 / 95.67 / 97.43 % | 75.59 / 78.70 / 79.01 % (`table_iv.json`) |
| XGBoost macro precision / recall / F1 | 96.81 / 96.25 / 96.53 % | 58.88 / 57.81 / 57.81 % (`table_iv.json`) |
| XGBoost top-5 accuracy | — | 95.98 % (`table_iv.json`) |
| XGBoost, tuned settings (not the paper's): accuracy / macro F1 / top-5 | — | 83.25 / 75.63 / 97.39 % (`table_iv.json` → `xgb_tuned`); ceiling on this data 89.58 % |
| Route B (generator) accuracy, DT / RF / XGBoost | — | 61.39 / 77.11 / 30.71 % — XGBoost does not converge with the shared settings (`table_iv_generated.json`) |
| Symptom matcher strict P / R at τ = 0.70 (dev set) | — | 0.926 / 0.852 shipped (δ = 0.02); 0.510 / 0.875 with Eq. 1 as written (`matcher.json`) |
| Disease top-1 / top-5 from typed text (1,000 synthetic complaints, no LLM) | — | 0.780 / 0.964 with the shipped (tuned) model (`e2e_synthetic.json`) |
| Knowledge-base coverage at 0.40 | — | 699 / 773 diseases (90.4 %) (`kb_coverage.json`) |
| Keyword vs semantic guardrail on the 8 prompts | 3 / 8 (keyword) | 3 / 8 vs 8 / 8 (5 prompts reconstructed); 65 vs 95 / 100 on a larger set (`guardrail.json`) |
| Safety suite (33 prompts, real pipeline, template mode) | — | 33 / 33 (`safety_suite.json`) |
| BioMedLM extraction, peak memory, latency | Table V estimates | not measured — needs a T4 GPU session |

## Limitations

- **Not a medical device.** Not clinically validated, and no clinician reviewed the output. Not
  for real patients.
- The classifier is trained on a synthetic dataset. Its scores measure how well it recovers that
  data, not clinical accuracy (paper §IV-A).
- The disease → specialty/urgency table (`ml/data/tables/disease_specialty.csv`), the red-flag
  rules and the symptom aliases were drafted by an AI agent. No clinician has reviewed them
  (`ml/reports/specialty_table_summary.json`).
- BioMedLM has not been fine-tuned or served yet. Until it is, the explanation text comes from
  Groq or from the template. The UI labels which one wrote each answer.
- BioMedLM's licence restricts use for medical advice. Use it for research and evaluation only.
  Do not deploy it publicly without the owner's go-ahead.
- The deployment files have not been run (see `docs/DEPLOYMENT.md`).
- The pharmacy and cart pages (`app/pharmacy`, `app/cart`) are not part of the paper and use mock
  data.

## Licences and attributions

No licence file for MedLink's own code yet (to be added before release).

| Component | Licence / attribution |
|---|---|
| Symptom–disease dataset ([dhivyeshrk/Disease-Symptom-Extensive-Clean](https://huggingface.co/datasets/dhivyeshrk/Disease-Symptom-Extensive-Clean)) | MIT (`ml/data/raw/MANIFEST.json`) |
| Knowledge base | MedlinePlus Health Topics summaries, courtesy of the U.S. National Library of Medicine ([medlineplus.gov](https://medlineplus.gov/about/using/usingcontent/)). Only Health Topics are used. Licensed encyclopedia and drug content is never ingested (`ml/src/kb_fetch.py`) |
| MedQuAD (only if added by `build_kb.py`) | CC BY 4.0, Ben Abacha & Demner-Fushman ([abachaa/MedQuAD](https://github.com/abachaa/MedQuAD)) |
| BioMedLM (Stanford CRFM) | BigScience RAIL licence, with use restrictions ([licence](https://huggingface.co/spaces/bigscience/license)) |
| all-MiniLM-L6-v2 (sentence-transformers) | Apache-2.0 |
| Map tiles | © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL), via Leaflet / react-leaflet |
