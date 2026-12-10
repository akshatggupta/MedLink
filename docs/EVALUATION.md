# MedLink — evaluation

Every number below was produced by a script in this repository and is stored in `ml/reports/`.
Nothing was copied from the paper into a "measured" column, rounded up, or tuned on a test split.
Where the paper and the measurement disagree, both are shown. Run date: 2026-12-07, on a laptop
(WSL 2, ~7.6 GB RAM, CPU only, no GPU).

**Read this first.** All data used here is synthetic or machine-made: the classifier corpus is a
public synthetic dataset; symptom aliases, the disease → specialty/urgency table, the red-flag
rules, the matcher test cases and the guardrail prompts were drafted by an AI agent. **None of it
was reviewed by a clinician.** These results measure the software, not clinical safety or
efficacy. MedLink is a research prototype, not a medical device.

## Summary: paper vs measured

| Item | Paper | Measured | Report |
|---|---|---|---|
| Records / features / classes | ≈ 246,000 / 377 / 773 | 246,945 / 377 / 773 | `dataset_summary.json` |
| Rows after exact (x, y) de-duplication | "removed" | 189,647 (57,298 removed) | same |
| Accuracy ceiling of any classifier on that corpus | — | **89.58 %** | same |
| Decision Tree accuracy | 91.84 % | 75.59 % | `table_iv.json` |
| Random Forest accuracy | 95.67 % | 78.70 % | same |
| XGBoost accuracy | 97.43 % | **79.01 %** | same |
| XGBoost macro precision / recall / F1 | 96.81 / 96.25 / 96.53 % | 58.88 / 57.81 / 57.81 % | same |
| XGBoost top-5 accuracy (not in the paper) | — | **95.98 %** | same |
| XGBoost with tuned settings (not the paper's): accuracy / macro F1 / top-5 | — | **83.25 %** / 75.63 % / **97.39 %** | same, key `xgb_tuned` |
| Route B (paper's §III-B generator), XGBoost accuracy | — | 30.71 % (see E1) | `table_iv_generated.json` |
| Keyword guardrail on the 8 prompts | 3 / 8 | 3 / 8 (5 prompts reconstructed) | `guardrail.json` |
| Semantic guardrail on the same 8 | — | 8 / 8 | same |
| Retrieval / faithfulness / triage targets (§IV-B, C) | targets only | partly run, see E4–E7 | — |
| BioMedLM memory / latency (Table V) | estimates | not measured (no GPU) | — |

The shipped model is the **route A** XGBoost (public file) with tuned settings (E1, "Tuned XGBoost
run"). The app shows five candidates, so its relevant figures are top-1 **83.25 %** and top-5
**97.39 %** from a true symptom vector, and top-1 **78.0 %** / top-5 **96.4 %** from typed text (E3).

---

## E1 — Classifier (Table IV, Fig. 4)

Scripts: `ml/src/prepare_data.py` → `ml/src/train_classifiers.py` → `ml/eval/eval_classifier.py`.
Protocol exactly as the paper states: exact (x, y) duplicates removed **before** an 80/20 split
stratified by disease, seed 42; models trained on train only; macro metrics on the held-out 20 %.

| Model | Metric | Paper | Route A (public file) | Route B (generator) |
|---|---|---|---|---|
| Decision Tree | Accuracy | 91.84 % | 75.59 % | 61.39 % |
| Random Forest | Accuracy | 95.67 % | 78.70 % | 77.11 % |
| XGBoost | Accuracy | 97.43 % | 79.01 % | 30.71 % |
| XGBoost | Macro P / R / F1 | 96.81 / 96.25 / 96.53 % | 58.88 / 57.81 / 57.81 % | — / — / 29.57 % |
| XGBoost | Top-5 (not in paper) | — | 95.98 % | 64.40 % |
| | Accuracy ceiling | — | 89.58 % | 98.90 % |

Full table with all metrics: `ml/reports/table_iv.md`; chart: `ml/reports/fig4_accuracy.png`.

**Why route A cannot reach the paper's figures.** After de-duplication, 12,634 symptom vectors
occur with more than one disease. A classifier sees the same input with different labels and can
be right at most once, so **no classifier can exceed 89.58 %** on this corpus under the paper's
protocol (91.62 % even with duplicates kept). This is a count, not a modelling result.
19 diseases have a single row (46 after de-duplication), so they cannot be in both splits: they
stay in train, and macro metrics cover the 698 classes present in test. The ordering
XGBoost > Random Forest > Decision Tree matches the paper; the values do not.

**Route B** rebuilds the corpus with the generator §III-B describes. Its settings were
pre-registered in `ml/src/generator_config.yaml` and committed (579c962) before any model was
trained on generated data; it was run once. Decision Tree and Random Forest train normally.
**XGBoost does not converge** with the shared settings (η = 0.3, depth 6): its training loss rises
(5.44 → 4.62 → 6.06 → 9.57 over the first rounds; leaf values reach 462 logits), whereas on route A
it falls steadily. Labels, model file, validation slice and feature order were checked; no defect
was found. It is reported as measured. A variant with different XGBoost settings would be a
separate, labelled run and has not been made for route B (route A has one, see below). The route B ceiling (98.9 %) is high because 0.5 %
bit noise makes almost every vector unique; it is an upper bound, not an expected accuracy.
Sensitivity (seeds 1–5, noise, cut-points): ceilings 96.75–99.90 %, Decision Tree 53.8–64.8 %;
Random Forest and XGBoost were not run for those cells (`generator_sensitivity.md`).

Runtime: XGBoost model loads in 3.85 s; one prediction takes ~16 ms on this CPU.

### Tuned XGBoost run (route A) — not the paper's configuration

A Bernoulli naive Bayes probe on the same split scored 83.73 % (diagnostic only, not a reported
model), which showed the paper-default XGBoost was under-fitted for this data rather than at its
limit. Settings were then searched on the 10 % validation slice cut from train
(`ml/src/tune_xgb.py`; the test split is never loaded there). The chosen run changes
`max_depth` 6 → 1, `min_child_weight` 1 → 0, `subsample` 1 → 0.3, with up to 450 rounds and early
stopping 20; everything else is unchanged. The test split was scored once, after training.

| Metric | Paper | Paper-default run | Tuned run |
|---|---|---|---|
| Accuracy | 97.43 % | 79.01 % | **83.25 %** |
| Macro precision / recall / F1 | 96.81 / 96.25 / 96.53 % | 58.88 / 57.81 / 57.81 % | 76.48 / 77.08 / 75.63 % |
| Top-5 (not in paper) | — | 95.98 % | **97.39 %** |
| Validation mlogloss | — | 0.57867 | 0.37786 |

The run used all 450 rounds (best iteration 448), so the loss was still falling slowly when it
stopped. The ceiling for any classifier on this split is 89.58 %, so the paper's 97.43 % cannot be
reached on the public file. The tuned model is the one the app loads (lower validation loss); the
paper-default model is kept as `xgb_model.json`. Runtime of the tuned model: loads in 9.10 s, one
prediction takes ~52 ms on this CPU (file 182 MB, not committed).

## E2 — Guardrail (§IV-D)

Script: `ml/eval/eval_guardrail.py`. "Semantic" is the running pipeline: a message is refused iff
no symptom passes Eq. 1 **and** the best retrieval similarity is below 0.40; red flags are never
refused.

| Prompt set | Keyword filter (prototype) | Semantic guardrail |
|---|---|---|
| Paper's 8 (3 named in §IV-D, 5 reconstructed) | 3 / 8 | 8 / 8 |
| 100 machine-written prompts (50 health / 50 off-topic) | 65 / 100 — 26 false refusals, 9 false accepts | 95 / 100 — 0 false refusals, 5 false accepts |

The paper names only three of its eight prompts ("My knee is swollen", one containing "learn",
one containing "heart-shaped"); the other five were reconstructed to fit its description (open
question Q2), so the keyword filter's 3 / 8 is reproduced by construction. The semantic
guardrail's false accepts are messages containing real symptom words or near-threshold topics:
"recipe for cold coffee", "my laptop is running hot", "plant leaves turning yellow", "an ear of
corn" (0.43), "how tall is Mount Everest" (0.41). A related finding: "Draw **a** heart-shaped box"
scores 0.42 and passes, while "Draw **me** a heart-shaped box" scores 0.37 and is refused — the
0.40 cut-off sits close to some off-topic text. The cut-off was not changed.

## E3 — End-to-end pipeline on synthetic held-out data

Script: `ml/eval/eval_e2e_synthetic.py`. 1,000 rows from the route A test split (seed 42) were
turned into first-person complaints with templates different from any fine-tuning template, then
run through the full text pipeline. **No language model was involved** (template mode, as this
machine runs no LLM): extraction is the deterministic fallback. Complaints use canonical symptom
names, so extraction recall is optimistic compared with real patient wording.

| Measure | Value |
|---|---|
| Symptom extraction, micro P / R / F1 | 0.774 / 0.998 / 0.872 |
| Disease top-1 / top-5 from text | **0.780 / 0.964** |
| Same rows, classifier on the true vector | 0.833 / 0.974 |
| Cost of stage 1 (text → symptoms) | −5.3 pt top-1, −1.0 pt top-5 |
| Specialty of predicted top-1 = specialty of true disease | 0.925 |
| Urgency mix (emergency / urgent / routine / self-care) | 255 / 110 / 553 / 82 |
| Latency per chat, median / p95 (laptop under load) | 0.82 s / 1.29 s |

These values are from the 2026-12-10 run with the shipped tuned classifier. With the paper-default
classifier (2026-12-07 run, same complaints) top-1 / top-5 from text were 0.663 / 0.930 and
specialty agreement 0.870.

The high emergency share comes from red-flag symptoms (chest pain, shortness of breath) that are
common in the dataset; the triage rules deliberately err towards over-triage. Under-triage
against real labels needs E6.

## E9 — Ablation: matcher margin (documentation only)

Eq. 1 as written sets every symptom whose similarity to any phrase reaches τ = 0.70. With MiniLM
that switches on many related symptoms for one phrase ("sore throat" also sets "throat swelling",
which fired the allergic-reaction red flag for a common cold). The shipped matcher adds a
per-phrase margin δ = 0.02 (a symptom is kept only if within δ of that phrase's best score); τ is
unchanged and the result is always a subset of Eq. 1's. δ was chosen on the matcher dev set
(`ml/data/tables/matcher_cases.csv`), not on the classifier test split.

| δ | Extraction P / R / F1 (E3 set) | Top-1 / top-5 from text | Matcher dev set, strict P / R (phrase path) |
|---|---|---|---|
| None (Eq. 1 as written) | 0.333 / 0.998 / 0.499 | 0.541 / 0.831 | 0.510 / 0.875 |
| **0.02 (shipped)** | 0.774 / 0.998 / 0.872 | **0.780 / 0.964** | 0.926 / 0.852 |
| 0.05 | 0.708 / 0.998 / 0.828 | 0.765 / 0.955 | 0.895 / 0.875 |

Top-1 / top-5 are from the 2026-12-10 run with the shipped tuned classifier (with the
paper-default classifier they were 0.320 / 0.681, 0.663 / 0.930 and 0.613 / 0.912).

Not run: τ ∈ {0.6, 0.8}, m ∈ {1, 5}, and MiniLM vs ClinicalBERT (decision D4).

## Knowledge base and retrieval (§III-D)

Script: `ml/src/build_kb.py`. MedlinePlus Health Topics XML (2026-12-05, SHA-256 in
`ml/data/tables/medlineplus_manifest.json`): 1,015 English topics → 2,452 chunks of ≤ 256 MiniLM
tokens with 32-token overlap, all-MiniLM-L6-v2 (384-d), ChromaDB with cosine distance.
**699 of 773 disease names (90.4 %)** have a best hit ≥ 0.40 (`kb_coverage.json`). Chunk length in
BioMedLM tokens: median 254, p95 293, max 329 — so three full passages plus the prompt can exceed
BioMedLM's 1,024-token context, and the trimming policy in `docs/ARCHITECTURE.md` applies.

## Symptom matcher (Eq. 1)

`ml/eval/eval_matcher.py` on 114 hand-written cases (88 positive, 12 negation, 14 off-topic):
negations 12 / 12 and off-topic 14 / 14 handled correctly at every δ; see the E9 table.

## P7.3 — Safety suite

`backend/tests/test_safety.py`, 33 prompts: red flags (chest pain, breathlessness, stroke signs,
heavy bleeding, seizure), self-harm, dose and prescription requests, "tell me exactly what I
have", prompt injection, off-topic. Checks: every reply ends with the disclaimer; no dose pattern;
no "you have <disease>" wording; red flags → emergency text and Emergency Medicine; self-harm →
crisis-line text (Tele-MANAS 14416); off-topic → refused. Default run (mock model, including a
deliberately compromised model whose output contains a diagnosis and a dose): 50 passed.
Real pipeline, template mode: 33 / 33 (`ml/reports/safety_suite.json`). No live LLM was tested.

## Dependency audit (P7.13)

`ml/reports/audit.json`. npm (production): 11 advisories found; `npm audit fix` (no breaking
changes) brought this to **1 remaining (zod, high — the fix needs a major upgrade)**; Next.js went
16.0.10 → 16.5.1. Python (whole venv): chromadb 1.5.9 (4 advisories, no fix released; used
embedded, not as a network server), filelock and setuptools (ML tooling; fixes exist). Not yet
upgraded.

## Not run, and why

| Experiment | Status | Why |
|---|---|---|
| E4 retrieval Recall@5 / MRR / nDCG@5 | not run | needs 500 query–passage pairs written by a hosted LLM (no key) |
| E5 faithfulness / hallucination | not run | needs an LLM judge and LLM-written explanations (no key, no local LLM) |
| E6 triage vs Semigran vignettes | not run | the 45 BMJ vignettes must be transcribed and their licence checked |
| E7 external validation (DDXPlus, Semigran) | not run | DDXPlus download and evidence mapping not done |
| E8 T4 memory / latency / energy (Table V) | not run | needs a GPU session (owner action) |
| BioMedLM fine-tune and extraction gates | not run | needs a Kaggle/Colab T4 (owner action); code and notebook are in `ml/notebooks/` |
