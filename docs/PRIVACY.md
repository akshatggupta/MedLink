# MedLink privacy and data handling

Status: research prototype, not a medical device, not clinically validated. This document
describes what the code does today (backend `app/`), not a legal opinion. It supports the DPDP
Act 2023 items listed in plan P7; legal review is the owner's responsibility.

## What is stored, and where

| Data | Where | How | Retention |
|---|---|---|---|
| Chat messages, symptoms text, predictions, replies | nowhere | never persisted (no chat table; `app/models.py`) | none |
| Chat session state: indices of matched symptoms, asked follow-ups, counters, random session id | Redis, key `chat:sess:<uuid>` | no message text, phrases or predictions (`pipeline/session.py`) | TTL `SESSION_TTL_SECONDS` (default 1800 s) |
| Account: email, name, role, password hash | Postgres `users` | password hashed with Argon2 | until account erasure |
| Phone number | Postgres `users.phone_enc` | Fernet field encryption (`app/crypto.py`) | until erasure |
| Consent timestamp and notice version | Postgres `users.consent_at`, `consent_version` | plain | until erasure |
| Appointments: doctor, slot, status | Postgres `appointments` | plain | kept; anonymised on patient erasure |
| Appointment notes | Postgres `appointments.notes_enc` | Fernet field encryption | removed on patient erasure |
| Doctor profile and schedule (public clinic data) | Postgres | plain | profile unlinked and hidden on doctor erasure |
| Audit log: actor id, action, entity, time | Postgres `audit_log` | no content | actor link cleared on erasure |
| Browser geolocation (lat/lng) | not stored | sent as query parameters to `/doctors` to sort by distance only | none |

Retention beyond the above is not automated: there is no scheduled purge of appointments or audit
rows. Defining retention periods for those is an open owner decision.

## Encryption

- In transit: TLS is terminated at the ingress (deployment, see `docs/DEPLOYMENT.md`). When
  `BACKEND_URL` is not localhost, cookies are `Secure` and HSTS is sent. The BioMedLM server is
  called with a bearer token (`BIOMEDLM_TOKEN`).
- At rest (application level): `phone_enc` and `notes_enc` use Fernet (AES-128-CBC with
  HMAC-SHA256) keyed by `FIELD_ENCRYPTION_KEY`. In production a missing key is a startup error;
  in dev/test an ephemeral key is generated (data unreadable after restart). Losing or rotating
  the key without re-encrypting makes these fields unreadable. Database volume encryption is a
  deployment matter and is not configured by this repository.
- Keys and secrets come only from environment/secrets, never from the frontend (`NEXT_PUBLIC_*`
  must not hold secrets).

## Logs and metrics

Logs are JSON to stdout (`app/logging_conf.py`). Code logs event names and non-identifying fields
only. A `RedactFilter` replaces extra fields named like user content (message, text, complaint,
symptoms, disease, email, phone, notes, token, password, cookie, ...) with `[redacted]` and masks
JWTs and bearer tokens in messages. Exception logs carry the exception type only. httpx logging
is kept at WARNING. Prometheus metrics carry counts and latencies, no identifiers.

## Cookies

| Cookie | Purpose | Flags | Lifetime |
|---|---|---|---|
| `medlink_access` | access JWT | HttpOnly, SameSite=Lax, path `/`, Secure when not localhost | `ACCESS_TOKEN_MINUTES` (15) |
| `medlink_refresh` | refresh JWT | HttpOnly, SameSite=Lax, path `/api/v1/auth`, Secure when not localhost | `REFRESH_TOKEN_DAYS` (7) |

Both are strictly necessary for sign-in; there are no analytics or advertising cookies in the
backend. Responses carry `X-Content-Type-Options`, `X-Frame-Options: DENY`,
`Referrer-Policy: no-referrer`, `Cache-Control: no-store`. CORS is limited to `CORS_ORIGINS`.
Message length is capped (1,000 characters) and login and chat endpoints are rate limited.

## Your rights (DPDP): `/api/v1/me`

- Access: `GET /me/export` returns the account, decrypted phone and notes, appointments, doctor
  profile and the audit entries for the caller. It states that chat messages are not stored.
- Correction: `PATCH /me` (name, phone).
- Erasure and consent withdrawal: `DELETE /me` cancels future scheduled appointments, sets
  `patient_id` and notes to null on all the caller's appointments (rows stay for the doctor's
  records, without a patient link), unlinks and hides a doctor profile, clears the actor on audit
  rows, deletes the user row and clears the auth cookies. Exports and deletions are audit-logged.
- Consent is taken at sign-up (version `CONSENT_VERSION`), with timestamp stored.

## Third parties

- `LLM_PROVIDER=groq`: the complaint text and retrieved passages are sent to Groq to phrase the
  reply. The sign-up notice must say so. Groq's own retention is governed by Groq's terms.
- `LLM_PROVIDER=biomedlm_remote` or `biomedlm_local`: text goes only to the project's own server.
- `LLM_PROVIDER=mock`: nothing leaves the process.
- Knowledge-base sources (MedlinePlus, MedQuAD) are fetched at build time; no user data is sent.

## Access by role

Patients see only their own account and appointments; doctors see only their own schedule and
the appointments booked with them; admins manage doctor verification; anonymous users can chat
and browse verified doctors but cannot book. Enforced in `app/deps.py` and the routers; tests live
in `backend/tests`. (The formal role x endpoint table of P7.8 is not yet written here.)

## Safety texts and helplines

All user-facing safety wording lives in `backend/app/safety_text.py`. The self-harm message
gives Tele-MANAS 14416 and 112.

**Owner to verify (P7.4):** confirm that Tele-MANAS 14416 is the current, correct national
helpline number and that the wording is acceptable before any public use. Not verified by the
authors of this document; verification date and result: ______.
