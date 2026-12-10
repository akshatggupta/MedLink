# MedLink architecture

How the code implements the paper (§III, Fig. 2, Fig. 3, Table III). Paths are relative to the
repo root. For deployment, see [`DEPLOYMENT.md`](DEPLOYMENT.md).

## Layers

| Layer | What runs | Code |
|---|---|---|
| Presentation | Next.js 16 / React 19. Pages: chat (`/ai-assistant`), structured symptom picker (`/symptoms`), doctor list with map (`/doctors`), doctor profile and booking (`/doctor/[id]`), patient dashboard (`/dashboard`), doctor dashboard (`/doctor-dashboard`), account export/delete (`/account`), privacy notice (`/privacy`). `next.config.mjs` rewrites `/api/v1/*` to `BACKEND_URL`, so the browser only talks to its own origin and gets no secrets. | `app/`, `components/`, `lib/api.ts` |
| Application | FastAPI, async. Auth (JWT in httpOnly cookies), doctors, slots, appointments, doctor portal, admin, chat. `/healthz`, `/readyz`, `/metrics`. | `backend/app/main.py`, `backend/app/routers/` |
| AI engine | The four-stage pipeline below. All artefacts are loaded once at startup. | `backend/app/pipeline/`, `backend/app/llm/` |
| Data | PostgreSQL (users, doctors, schedules, appointments, audit log; phone and notes Fernet-encrypted). Redis (chat session bits, 60 s doctor-list cache, rate limits). ChromaDB on disk (knowledge base). | `backend/app/models.py`, `backend/alembic/`, `backend/app/crypto.py`, `backend/app/pipeline/session.py` |
| Operations | Docker, Kubernetes, Prometheus, Grafana (written, not run). | `deploy/`, `backend/app/metrics.py` |

**Fault isolation** (`backend/app/pipeline/orchestrator.py` `load_components`). Each component
loads inside its own `try`. A missing one is reported by `/readyz` with the reason. `/chat`
answers 503 only if a *required* part is missing: vocabulary, red flags, matcher, classifier or
specialty table. Auth, doctors and booking keep working. Retriever, LLM and follow-up policy are
optional. Without an LLM the app runs in **template mode**.

## The online pipeline (Fig. 3b)

`Orchestrator.handle_chat` in `backend/app/pipeline/orchestrator.py`. Each step is timed into
`medlink_pipeline_stage_seconds{stage}`.

| Step | What happens | Code |
|---|---|---|
| 0 | Load the session from Redis: the symptom bits x, the follow-ups already asked, counters. Never any text. | `session.py` |
| Red flags | Deterministic regex rules run on the raw message **before any model**, with a negation guard. They run again on the matched symptom names. Red flags only add up and can never be lowered. | `triage.py`, `ml/data/tables/red_flags.yaml` |
| **1a** Extract | The LLM router turns the complaint into short phrases. If it fails, clause and 1–4-gram splitting is used instead. The LLM never sees the symptom vocabulary. | `extractor.py`, `fallback_extract.py`, `llm/router.py` |
| **1b** Eq. 1 | Strip negated spans, embed the phrases with MiniLM, then x_j = 1 if max over phrases of cos ≥ τ. x is then OR-ed with the session's x (conversation memory). | `matcher.py`, `embedding.py` |
| Scope | If x is all zeros, retrieve on the message alone. Best similarity < 0.40 → `out_of_scope`, with no LLM call. Otherwise a general answer from the passages, with no predictions. A red-flag message is never refused. | `guardrail.py` |
| **2** Eq. 2 | XGBoost `multi:softprob` on the 0/1 vector gives P(d \| x), and D_k = top-k. `validate_x` rejects anything that is not a 0/1 array of length 377. | `classifier.py` |
| **3** Retrieve | q′ = q + ", ".join(names(D_k)), queried against Chroma (cosine). Best similarity < 0.40 → `insufficient_evidence`, with no LLM call. Predictions and doctors are still returned. | `retriever.py` |
| **4** Eq. 4 | The LLM writes text only from (q, D_k with probabilities, R_m). `check_output` rejects empty, too-long (≥ 1,200 chars), dose patterns, a disease not in D_k, "you have X" wording, and loops. On rejection or failure the template explanation is used. The text is never parsed back into predictions. | `generator.py`, `llm/` |
| Eq. 3 | s* = h(argmax P(d \| x)) from `disease_specialty.csv`. An unknown disease falls back to General Physician. Urgency = max(red-flag level, the table urgency of the top-1 disease). | `specialty.py`, `triage.py` |
| Follow-up | Asked when x has < 3 bits or P(top1) < 0.5, at most 3 per session. It asks about the unasked symptom whose P(s \| d) varies most across D_k (`ml/artifacts/symptom_given_disease.npy`, from the train split). A "yes" sets that bit on the next turn. | `followup.py` |
| Doctors | Top 3 verified doctors of s*, sorted by haversine distance when the browser sends lat/lng. | `routers/doctors.py`, `routers/scheduling.py` |
| Reply | Disclaimer appended. For an emergency, the hospital text (or the crisis-line text for self-harm) goes first. | `safety_text.py` |

`POST /api/v1/predict` (the `/symptoms` page) takes canonical symptom names and runs steps 2–4
with no extraction.

**Offline half (Fig. 3a).** `ml/src/prepare_data.py` → `train_classifiers.py` →
`eval_classifier.py` (classifier); `build_symptom_index.py` (Eq. 1 reference vectors);
`build_kb.py` (MedlinePlus → chunks → Chroma); `make_finetune_data.py` + the T4 notebook
(BioMedLM QLoRA).

## LLM providers

`build_router` (`backend/app/llm/router.py`) builds a chain: the configured provider, then Groq
if a key is set and Groq is not already first. Each call has a timeout. Exceptions never escape:
when every provider fails, the deterministic path is used.

| `LLM_PROVIDER` | Provider | Settings |
|---|---|---|
| `biomedlm_remote` | `ml/inference_server` on a GPU host, over HTTPS with a bearer token | 15 s timeout, no retry (`llm/biomedlm_remote.py`) |
| `biomedlm_local` | In-process, only when CUDA is available | `llm/biomedlm_local.py` |
| `groq` (default) | `openai/gpt-oss-20b` | temperature 0.3, 200 completion tokens, `reasoning_effort=low`, 20 s timeout, one retry (`llm/groq.py`) |
| `mock` | Deterministic, for tests and CI | `llm/mock.py` |

With no usable provider (for example `groq` with no key), `build_llm` returns none and the app
runs in template mode. Every response carries `llm_provider` (`template` when no model wrote the
text). The UI shows it under each answer (`components/chat/ResultCard.tsx`, `lib/safety.ts`).

## Settings

Defaults are in `backend/app/config.py`; `backend/tests/test_config.py` pins them.

| Setting | Value | Env | Where used |
|---|---|---|---|
| Match threshold τ (Eq. 1) | 0.70, never tuned | `TAU` | `matcher.py` |
| Candidates k (Eq. 2) | 5 | `TOP_K` | `classifier.py` |
| Passages m (stage 3) | 3 | `TOP_M` | `retriever.py` |
| Evidence cut-off | 0.40 cosine, on the **best** retrieved passage | `RAG_MIN_SIM` | `retriever.py`, `guardrail.py` |
| Chunking | 256 MiniLM word-pieces including [CLS], [SEP] and the title prefix; 32-piece overlap; edges snapped to whole words | — | `ml/src/kb_chunk.py` |
| Embedding E(·) | `all-MiniLM-L6-v2`, 384-d, L2-normalised; ONNX build in the API, sentence-transformers in tooling (tested to agree, cosine ≥ 0.99) | `EMBEDDER_BACKEND` | `embedding.py`, `backend/tests/pipeline/test_embedding.py` |
| Vector store | ChromaDB collection `medlink_kb`, cosine space | `CHROMA_DIR` | `retriever.py`, `build_kb.py` |
| Retrieval candidates | 4 × m pulled; best chunk per topic kept if that still leaves m | — | `retriever.py` `_dedupe_by_topic` |
| BioMedLM context / generation cap | 1024 / 110 tokens | — | `generator.py` (`MAX_CTX`, `GEN_CAP`) |
| Follow-ups | when < 3 symptoms or P(top1) < 0.5; ≤ 3 per session | `MAX_FOLLOWUPS` | `followup.py` |
| Session memory | 1800 s TTL; bits only | `SESSION_TTL_SECONDS` | `session.py` |
| XGBoost | `multi:softprob`, hist, max_depth 6, eta 0.3, ≤ 200 rounds, early stop 10 on a 10 % stratified slice of train | — | `ml/src/train_classifiers.py` |
| XGBoost, tuned (shipped) | as above except max_depth 1, min_child_weight 0, subsample 0.3, ≤ 450 rounds, early stop 20; settings chosen on the validation slice (`ml/src/tune_xgb.py`) | — | `train_classifiers.py --xgb-label tuned` → `xgb_model_tuned.json` |
| Split | Exact (x, y) duplicates removed, then 80/20 stratified, `random_state=42` | — | `ml/src/prepare_data.py` |

## Deviations from the paper

### Alias extension to Eq. 1 (P2.2)

The 377 symptom names are clinical ("coryza"). Everyday phrasing rarely reaches τ against the name
alone. Each symptom j therefore has a reference set R_j = {s_j} ∪ aliases_j, with 2–5 lay
phrasings per symptom in `ml/data/tables/symptom_aliases.csv`:

    x_j = 1  if  max_p max_{r ∈ R_j} cos(E(p), E(r)) ≥ τ

The embedding, the max over phrases and τ = 0.70 are unchanged. Only the set of strings standing
for s_j is wider (`matcher.py` docstring). An AI agent drafted the aliases; no clinician has
reviewed them. Matcher quality: see the next section and `ml/reports/matcher.json`.

### Per-phrase margin on Eq. 1

Eq. 1 as written sets every symptom whose similarity to any phrase reaches τ. With MiniLM, one
phrase reaches 0.70 against several related symptoms ("sore throat" → "throat swelling" 0.74),
which in testing set a false allergic-reaction red flag for a common cold and made the classifier
over-confident. The shipped matcher keeps τ = 0.70 and adds a margin δ = 0.02: symptom j is kept
only if some phrase scores it ≥ τ **and** within δ of that phrase's own best score. The result is
always a subset of Eq. 1's (`SymptomMatcher(..., margin=None)` restores Eq. 1 exactly). δ was
chosen on the matcher dev set, not on the classifier test split. Effect (`ml/reports/ablation.json`,
1,000 synthetic complaints): extraction precision 0.33 → 0.77 at unchanged recall 0.998;
disease top-1 from text 0.32 → 0.66, top-5 0.68 → 0.93.

### Red flags override the specialty (Eq. 3)

Eq. 3 gives s* = h(argmax_d P(d | x)). When a red-flag rule fires, the recommended specialty is
**Emergency Medicine** instead (self-harm: Psychiatry), and the doctor list follows it. Without
this, "crushing chest pain and I can't breathe" showed the hospital-now banner but recommended
Rheumatology, because the classifier's top-1 was Tietze syndrome. Pinned by
`backend/tests/test_orchestrator_invariants.py` and `test_safety.py`.

### Token-budget deviation (R4)

BioMedLM has a 1024-token context. Three 256-token passages plus the complaint, candidates and
instructions can exceed 1024 − 110 = 914 tokens. `build_biomedlm_prompt` (`generator.py`) keeps
every passage in full when they fit. When they don't, it trims the **end of the lowest-ranked
passage** at a sentence boundary, then moves to the next-lowest. It never drops a passage, so m
stays 3, and each passage keeps at least its first sentence. Only pathological input gets word
cuts. The index itself is still built at 256/32. The inference server runs this same function
with BioMedLM's real tokenizer. Each trim increments `medlink_prompt_trimmed_total`.
Trim rate: TBD — measured from `medlink_prompt_trimmed_total` on a BioMedLM run (none yet).
Chunk lengths in BioMedLM tokens (`ml/reports/kb_summary.json`): median 254, mean 228, p95 293,
max 329 over 2,452 chunks — three full passages alone can exceed 914 tokens, so trimming will occur.

### Adapter merge (P4b.11)

The paper says the adapters are merged into the 4-bit NF4 weights. `BioMedLMEngine`
(`backend/app/llm/biomedlm_local.py`, also used by `ml/inference_server/server.py`) calls PEFT
`merge_and_unload()` on the 4-bit model. That call dequantizes, adds the LoRA delta and
re-quantizes, which adds rounding error. The engine compares next-token predictions on a probe
prompt before and after the merge. If fewer than 95 % of positions agree (`merge_min_agreement`),
or the merge raises, it reloads and serves base + adapter **unmerged**, and records why in
`info()` (shown by `/healthz` on the server). Compute is float16, because a T4 has no bfloat16.
**None of this has run on a GPU yet.**

### Other implementation notes

- **Single-row classes (R2).** After de-duplication 46 diseases have one row, so they cannot be in
  both splits. They go to train only. 698 of the 773 classes are in the test split
  (`ml/reports/dataset_summary.json`). Macro metrics are averaged over the classes present in
  the test split.
- **Random Forest** is grown tree by tree with the same per-tree seeds that sklearn's
  `RandomForestClassifier(n_estimators=100, random_state=42)` would use. The full forest does not
  fit in RAM with 773 classes, so its test predictions are streamed and the model is not saved
  (`train_classifiers.py`).
- **Evidence cut-off** is checked on the best passage. The other m − 1 passages are returned even
  if they score below 0.40.
- **Explanation length**: Groq gets 200 completion tokens (Table III); BioMedLM gets 110 so the
  prompt budget holds.
- **Specialty table, red flags and aliases** were drafted by an AI agent and are not
  clinician-reviewed (`ml/reports/specialty_table_summary.json`).
