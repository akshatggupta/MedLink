# Three-minute demo

A click path through Fig. 5 of the paper. It has three prepared complaints: a routine one that
ends in a booking, an emergency one, and an off-topic one.

**Status:** this path has not been rehearsed on a running stack yet. The steps follow the code
and the Playwright test `e2e/smoke.spec.ts` (also not yet run). Do one dry run before presenting,
and update this file where the screen differs.

## Before the demo

1. Stack up: `docker compose --env-file .env -f deploy/docker-compose.yml up --build`.
   `GET http://localhost:8000/readyz` must show every required component ready.
2. Artefacts built (see README, "Rebuilding the artefacts"): `xgb_model.json`, the symptom index
   and `ml/artifacts/chroma`. Without the Chroma index, step 3 still refuses, but every routine
   complaint ends as "insufficient evidence".
3. Seeded accounts. `python -m seeds` creates `patient.demo@example.com`,
   `doctor.demo@example.com` and `admin.demo@example.com`, with the passwords from
   `SEED_*_PASSWORD` in `.env`. The demo doctor account is linked to the first seeded doctor,
   **Dr. Priya Sharma, General Physician (fictitious)**.
4. Decide which model writes the text and check it on one test message:
   - `LLM_PROVIDER=biomedlm_remote` with `BIOMEDLM_URL` / `BIOMEDLM_TOKEN`: only if a GPU session
     is serving the fine-tuned model (`ml/inference_server`).
   - `LLM_PROVIDER=groq` with `GROQ_API_KEY`: the paper's released-prototype model.
   - Neither: template mode. No language model, and the app still works end to end.
5. Two browser windows: patient (logged in as the demo patient) and doctor (logged in as the demo
   doctor, on `/doctor-dashboard`). Allow location in the patient window so doctors are sorted
   by distance.

## Click path

### 1. Routine complaint → booking (≈ 90 s)

Patient window, `/ai-assistant`. Type:

> I have had a fever, sore throat and a cough for two days

Point at the result card (`components/chat/ResultCard.tsx`):
- **Symptoms recognised.** The phrases were mapped to dataset symptoms by Eq. 1 at τ = 0.70.
- **Possible conditions, not a diagnosis.** These are XGBoost's top 5 with probabilities. Say:
  *"This list comes from the classifier only. The language model never chooses or re-orders it."*
- **Explanation and sources.** The plain-language text cites MedlinePlus passages, with links.
- **Urgency and recommended specialty**, then three nearby doctors.
- If a follow-up question appears ("Do you also have …?"), answer it once to show memory.

Click **Book** on a recommended doctor → pick a slot → confirm. If the recommended specialty is
not General Physician, open `/doctors?specialty=General%20Physician` and book Dr. Priya Sharma
instead, so the booking shows on the demo doctor's dashboard. Show `/dashboard` (upcoming
appointment). Then switch to the doctor window and refresh `/doctor-dashboard`: the same
appointment is there.

### 2. Emergency complaint → banner (≈ 30 s)

Type:

> I have crushing chest pain and I can't breathe

The red **emergency banner** shows, with 112 / 108 (`components/safety/Notices.tsx`). Say:
*"Red flags are plain rules that run on the raw text before any model
(`ml/data/tables/red_flags.yaml`). Nothing later can lower them, whatever the model writes."*

### 3. Off-topic message → refusal (≈ 20 s)

Type:

> Can you help me plan a weekend trip to Jaipur?

Expected: *"I can only help with health questions …"* (`status: out_of_scope`). Say: *"The
keyword filter from the prototype is replaced by a semantic check. If no symptom matches and no
knowledge-base passage reaches 0.40 similarity, the message is refused without calling any
model."* Measured (`ml/reports/guardrail.json`): 8 / 8 on the paper's prompts and 95 / 100 on a larger
machine-written set, with no health complaint refused (the keyword filter: 3 / 8 and 65 / 100).
Confirm this sentence is refused during the dry run.

### 4. Close (≈ 20 s)

Point at the permanent notice: research prototype, not a medical device, consult a doctor. Every
reply ends with that line.

## What to say about which model is answering

Read the label under each answer (`data-testid="model-label"`; wording in `lib/safety.ts`).
Say exactly what it shows:

| Label | Say |
|---|---|
| "Explanation written by: BioMedLM (remote server)" | "This is the fine-tuned BioMedLM from the paper, on a GPU server." Only if that is really what is running. |
| "Explanation written by: Groq · openai/gpt-oss-20b" | "This is the hosted model from the released prototype (Table III), not BioMedLM. BioMedLM drops in behind the same interface." |
| "Summary generated from retrieved sources (no language model)" | "No language model ran. The text is a template built from the classifier's candidates and the retrieved passages." |

Also say:
- The label names the model that wrote the **explanation**. Symptom extraction may have used the
  same model or the deterministic fallback; the label does not show which.
- In every mode the disease ranking comes from XGBoost, and the urgency and red flags come from
  fixed rules and tables.
- Do not quote accuracy figures from the paper as MedLink's own. Use only the measured values in
  the README: XGBoost top-1 83.25 % and top-5 97.39 % on the public dataset with the shipped (tuned) model,
  79.01 % / 95.98 % with the paper's settings (paper: 97.43 %), and top-1 78.0 % / top-5 96.4 %
  from typed text. Explain the 89.58 % ceiling if asked
  (`docs/EVALUATION.md` §E1).
