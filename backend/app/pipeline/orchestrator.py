"""The online pipeline (Fig. 3b) — 03-target-architecture.md §4, step by step (P5.11).

handle_chat(message, session_id):
  0  session from Redis (x bits, asked symptoms, turns; never text)
  1  red flags on the raw message — deterministic, first, never lowered later
  2  LLM phrase extraction, deterministic fallback on failure
  3  Eq. 1 matching (τ); x = session.x OR x_turn
  4  x.sum() == 0 → retrieve on the message; below the cut-off → OUT_OF_SCOPE (no explain
     call); otherwise a general answer from the passages, no predictions
  5  XGBoost P(d|x), D_k = top-k
  6  retrieve with q′ = q + names(D_k)
  7  below the cut-off → INSUFFICIENT_EVIDENCE (no explain call), predictions/doctors kept;
     else the generator writes text only (never parsed for diseases)
  8  specialty = h(top1); urgency = max(red flag, table urgency)
  9  follow-up question when x.sum() < 3 or P(top1) < 0.5 (≤ 3 per session)
 10  top-3 doctors of that specialty near (lat, lng)
 11  reply + disclaimer; emergency → hospital-now (or crisis-line) text first
 12  save session
Every stage is timed into ``medlink_pipeline_stage_seconds{stage}``.
"""

from __future__ import annotations

import inspect
import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from app import metrics
from app.config import Settings
from app.pipeline.contracts import Evidence, Hits, Prediction, RedFlag, SpecialtyRow, max_urgency
from app.pipeline.extractor import extract_phrases
from app.pipeline.followup import FollowUp, parse_answer, should_ask
from app.pipeline.session import ChatSession, SessionStore
from app.safety_text import (
    DISCLAIMER,
    EMERGENCY,
    INSUFFICIENT_EVIDENCE,
    OUT_OF_SCOPE,
    SELF_HARM,
    with_disclaimer,
)

log = logging.getLogger(__name__)

DEFAULT_SPECIALTY = "General Physician"
EMERGENCY_SPECIALTY = "Emergency Medicine"
SELF_HARM_SPECIALTY = "Psychiatry"
NO_RED_FLAG = RedFlag(level=None, kind=None)

# (specialty, lat, lng, limit) -> list of RecommendedDoctor-shaped dicts
DoctorFinder = Callable[[str, float | None, float | None, int], Awaitable[list[dict]]]


@contextmanager
def stage(name: str) -> Iterator[None]:
    t0 = time.perf_counter()
    try:
        yield
    finally:
        metrics.STAGE_SECONDS.labels(stage=name).observe(time.perf_counter() - t0)


async def _maybe_await(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


# ------------------------------------------------------------------ components
REQUIRED = ("red_flags", "matcher", "classifier", "specialty_table")
OPTIONAL = ("retriever", "llm", "followup")


@dataclass
class Components:
    """Everything the pipeline needs, loaded once at startup. Missing pieces stay None and
    are reported by /readyz with the reason; the rest of the API keeps serving."""

    settings: Settings
    symptoms: list[str] = field(default_factory=list)
    diseases: list[str] = field(default_factory=list)
    red_flags: Any = None
    matcher: Any = None
    classifier: Any = None
    retriever: Any = None
    specialty_table: Any = None
    llm: Any = None
    followup: Any = None
    llm_detail: str = ""
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def ready(self) -> bool:
        return all(getattr(self, c) is not None for c in REQUIRED) and bool(self.symptoms)

    def status(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {
            "vocabulary": {
                "ready": bool(self.symptoms and self.diseases),
                "required": True,
                "detail": self.errors.get("vocabulary")
                or f"{len(self.symptoms)} symptoms, {len(self.diseases)} diseases",
            }
        }
        for c in REQUIRED + OPTIONAL:
            ok = getattr(self, c) is not None
            out[c] = {
                "ready": ok,
                "required": c in REQUIRED,
                "detail": "loaded" if ok else self.errors.get(c, "not loaded"),
            }
        # template mode is a supported configuration, not a failure (no LLM on weak hardware)
        out["llm"] = {
            "ready": True,
            "required": False,
            "mode": "llm" if self.llm is not None else "template",
            "detail": self.llm_detail or ("loaded" if self.llm is not None else "none (template mode)"),
        }
        return out


def _try(comps: Components, name: str, fn: Callable[[], Any]) -> Any:
    try:
        obj = fn()
        metrics.COMPONENT_READY.labels(component=name).set(1)
        return obj
    except Exception as exc:  # noqa: BLE001 — fault isolation: record and continue
        comps.errors[name] = f"{type(exc).__name__}: {exc}"
        metrics.COMPONENT_READY.labels(component=name).set(0)
        log.error("component_load_failed", extra={"component": name, "reason": comps.errors[name]})
        return None


def build_llm(settings: Settings) -> tuple[Any, str]:
    """The LLM router, or (None, reason) when no provider can run at all — e.g. LLM_PROVIDER=groq
    without GROQ_API_KEY and no GPU. Then the app runs in template mode: deterministic phrase
    extraction (fallback_phrases) and the template explanation; nothing blocks on a network call."""
    from app.llm.base import UnavailableProvider
    from app.llm.router import build_router

    router = build_router(
        settings.llm_provider, settings.groq_api_key, settings.groq_model,
        settings.biomedlm_url, settings.biomedlm_token,
    )
    chain = list(getattr(router, "chain", []) or [])
    usable = [p for p in chain if not isinstance(p, UnavailableProvider)]
    if chain and not usable:
        reasons = "; ".join(getattr(p, "reason", p.name) for p in chain)
        return None, f"none (template mode): {reasons}"
    return router, "loaded: " + " -> ".join(p.name for p in usable or chain)


def load_components(settings: Settings) -> Components:
    """Load every artefact once (P5.10). Each failure is isolated and explained."""
    comps = Components(settings=settings)
    art = Path(settings.artifacts_dir)
    tables = Path(settings.tables_dir)

    def vocab() -> tuple[list[str], list[str]]:
        sym = json.loads((art / "symptoms.json").read_text(encoding="utf-8"))
        dis = json.loads((art / "diseases.json").read_text(encoding="utf-8"))
        return sym, dis

    v = _try(comps, "vocabulary", vocab)
    if v:
        comps.symptoms, comps.diseases = v

    def red_flags():
        from app.pipeline.triage import RedFlagRules

        return RedFlagRules.load(tables / "red_flags.yaml")

    def specialty():
        from app.pipeline.specialty import SpecialtyTable

        return SpecialtyTable.load(tables / "disease_specialty.csv")

    comps.red_flags = _try(comps, "red_flags", red_flags)
    comps.specialty_table = _try(comps, "specialty_table", specialty)

    embedder = _try(comps, "embedder", lambda: __import__(
        "app.pipeline.embedding", fromlist=["get_embedder"]).get_embedder())

    def matcher():
        if embedder is None:
            raise RuntimeError("embedder not loaded: " + comps.errors.get("embedder", ""))
        from app.pipeline.matcher import SymptomMatcher

        return SymptomMatcher(art, embedder, settings.tau)

    comps.matcher = _try(comps, "matcher", matcher)

    def classifier():
        from app.pipeline.classifier import XGBClassifier

        if not comps.symptoms:
            raise RuntimeError("vocabulary not loaded")
        name = settings.xgb_model_file or (
            "xgb_model_tuned.json" if (art / "xgb_model_tuned.json").exists() else "xgb_model.json")
        return XGBClassifier(art / name, comps.diseases, len(comps.symptoms))

    comps.classifier = _try(comps, "classifier", classifier)

    def retriever():
        if embedder is None:
            raise RuntimeError("embedder not loaded")
        chroma = Path(settings.chroma_dir)
        if not chroma.is_dir():
            raise FileNotFoundError(f"Chroma directory not found: {chroma} (run ml/src/build_kb.py)")
        from app.pipeline.retriever import ChromaRetriever

        r = ChromaRetriever(chroma, embedder, settings.rag_min_sim, collection=settings.chroma_collection)
        if hasattr(r, "_collection") and r._collection() is None:
            raise RuntimeError(f"collection {settings.chroma_collection!r} not found in {chroma}")
        return r

    comps.retriever = _try(comps, "retriever", retriever)

    try:
        comps.llm, detail = build_llm(settings)
        metrics.COMPONENT_READY.labels(component="llm").set(1 if comps.llm else 0)
    except Exception as exc:  # noqa: BLE001
        comps.llm, detail = None, f"none (template mode): {type(exc).__name__}: {exc}"
    comps.llm_detail = detail
    if comps.llm is None:
        log.warning("llm_template_mode", extra={"reason": detail})

    def followup():
        from app.pipeline.followup import FollowUpPolicy

        return FollowUpPolicy.load(art / "symptom_given_disease.npy", comps.symptoms, comps.diseases)

    comps.followup = _try(comps, "followup", followup)
    return comps


# ------------------------------------------------------------------ result
@dataclass
class ChatResult:
    session_id: str | None
    status: str
    reply: str
    llm_provider: str
    symptoms: list[Evidence] = field(default_factory=list)
    all_symptoms_in_session: list[str] = field(default_factory=list)
    predictions: list[Prediction] = field(default_factory=list)
    specialty: str | None = None
    urgency: str | None = None
    follow_up: FollowUp | None = None
    sources: list[dict] = field(default_factory=list)
    recommended_doctors: list[dict] = field(default_factory=list)
    disclaimer: str = DISCLAIMER

    def as_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "status": self.status,
            "reply": self.reply,
            "llm_provider": self.llm_provider,
            "symptoms": [
                {"name": e.symptom, "matched_from": e.phrase, "score": round(float(e.score), 4)}
                for e in self.symptoms
            ],
            "all_symptoms_in_session": self.all_symptoms_in_session,
            "predictions": [
                {"disease": p.disease, "probability": float(p.probability)} for p in self.predictions
            ],
            "specialty": self.specialty,
            "urgency": self.urgency,
            "follow_up": (
                {"symptom": self.follow_up.symptom, "question": self.follow_up.question}
                if self.follow_up else None
            ),
            "sources": self.sources,
            "recommended_doctors": self.recommended_doctors,
            "disclaimer": self.disclaimer,
        }


class PipelineUnavailable(RuntimeError):
    pass


def _combine_red(a: RedFlag, b: RedFlag) -> RedFlag:
    """Red flags only ever add up: emergency from either side stays; self-harm wins the text."""
    if a.level is None:
        return b
    if b.level is None:
        return a
    kind = "self_harm" if "self_harm" in (a.kind, b.kind) else (a.kind or b.kind)
    return RedFlag(level=max_urgency(a.level, b.level), kind=kind,
                   reasons=tuple(dict.fromkeys(a.reasons + b.reasons)))


def _sources(hits: Hits) -> list[dict]:
    return [
        {"title": s.title, "url": s.url, "similarity": round(float(s.similarity), 4)}
        for s in hits.sources
    ]


def _empty_hits() -> Hits:
    return Hits(passages=[], sources=[], best=0.0, sufficient=False)


# ------------------------------------------------------------------ orchestrator
class Orchestrator:
    def __init__(self, comps: Components, sessions: SessionStore | None,
                 find_doctors: DoctorFinder | None = None) -> None:
        self.c = comps
        self.s = comps.settings
        self.sessions = sessions
        self.find_doctors = find_doctors
        self.sym_index = {s: i for i, s in enumerate(comps.symptoms)}
        self.disease_set = frozenset(comps.diseases)

    # -- helpers -------------------------------------------------------
    def _check_ready(self) -> None:
        if not self.c.ready:
            missing = [k for k, v in self.c.status().items() if v["required"] and not v["ready"]]
            raise PipelineUnavailable("pipeline components not loaded: " + ", ".join(missing))

    def _red(self, text: str, matched: list[str]) -> RedFlag:
        with stage("red_flags"):
            return self.c.red_flags.check(text, matched)

    def _retrieve(self, text: str) -> Hits:
        if self.c.retriever is None:
            return _empty_hits()
        with stage("retrieve"):
            try:
                return self.c.retriever.search(text, m=self.s.top_m)
            except Exception as exc:  # noqa: BLE001
                log.warning("retrieve_failed", extra={"exc_type": type(exc).__name__})
                return _empty_hits()

    async def _explain(self, complaint: str, preds: list[Prediction],
                       passages: list[str]) -> tuple[str, str]:
        """Stage 4, one explanation request. Counts medlink_llm_provider_total once and
        medlink_llm_fallback_total at most once per request (same unit, for the alert ratio)."""
        text, provider, fell_back = await self._explain_inner(complaint, preds, passages)
        metrics.LLM_PROVIDER.labels(provider=provider).inc()
        if fell_back:
            metrics.LLM_FALLBACK.inc()
        return text, provider

    async def _explain_inner(self, complaint: str, preds: list[Prediction],
                             passages: list[str]) -> tuple[str, str, bool]:
        """Returns (text, provider, fell_back). Text only — never parsed for diseases."""
        from app.pipeline.generator import generate_explanation, template_explanation

        if self.c.llm is None:  # template mode: no provider configured that can run
            with stage("explain"):
                return with_disclaimer(template_explanation(list(preds), passages)), "template", False
        with stage("explain"):
            try:
                exp = await _maybe_await(generate_explanation(
                    self.c.llm, complaint, list(preds), passages, self.disease_set,
                ))
            except Exception as exc:  # noqa: BLE001 — never lose the reply over stage 4
                log.warning("explain_failed", extra={"exc_type": type(exc).__name__})
                return with_disclaimer(template_explanation(list(preds), passages)), "template", True
        if getattr(exp, "trimmed", False):
            metrics.PROMPT_TRIMMED.inc()
        for chk in getattr(exp, "failed_checks", ()) or ():
            name = str(chk).split(":", 1)[0]  # "unlisted_disease:<name>" -> no names in labels
            label = name if name in metrics.CHECK_LABELS else "other"
            metrics.OUTPUT_CHECK_FAILED.labels(check=label).inc()
        return exp.text, exp.provider, bool(getattr(exp, "fell_back", False))

    def _specialty_row(self, disease: str) -> SpecialtyRow | None:
        try:
            return self.c.specialty_table.lookup(disease)
        except Exception:  # noqa: BLE001 — unknown disease: fall back to General Physician
            log.warning("specialty_lookup_missing")
            return None

    def _urgency(self, red: RedFlag, row: SpecialtyRow | None) -> str:
        try:
            from app.pipeline.triage import triage_urgency

            level = triage_urgency(red, row)
        except Exception:  # noqa: BLE001
            level = max_urgency(red.level, row.urgency if row else None)
        # never lower a red flag, whatever the table or a later stage says
        return max_urgency(level, red.level)

    async def _doctors(self, specialty: str | None, lat: float | None, lng: float | None) -> list[dict]:
        if not specialty or self.find_doctors is None:
            return []
        with stage("doctors"):
            try:
                return await self.find_doctors(specialty, lat, lng, 3)
            except Exception as exc:  # noqa: BLE001 — doctor search must not sink the reply
                log.warning("doctor_search_failed", extra={"exc_type": type(exc).__name__})
                return []

    @staticmethod
    def _finish_text(text: str, urgency: str | None, red: RedFlag) -> str:
        text = with_disclaimer(text)
        if urgency == "emergency":
            lead = SELF_HARM if red.kind == "self_harm" else EMERGENCY
            text = f"{lead}\n\n{text}"
        return text

    def _record(self, res: ChatResult) -> ChatResult:
        metrics.CHAT_STATUS.labels(status=res.status).inc()
        if res.urgency:
            metrics.URGENCY.labels(level=res.urgency).inc()
        return res

    # -- public --------------------------------------------------------
    async def handle_chat(self, message: str, session_id: str | None = None,
                          lat: float | None = None, lng: float | None = None,
                          follow_up_answer: tuple[str, bool] | None = None) -> ChatResult:
        self._check_ready()
        t0 = time.perf_counter()
        try:
            return await self._handle_chat(message, session_id, lat, lng, follow_up_answer)
        finally:
            metrics.STAGE_SECONDS.labels(stage="total").observe(time.perf_counter() - t0)

    async def _handle_chat(self, message, session_id, lat, lng, follow_up_answer) -> ChatResult:
        # 0 — session
        with stage("session_load"):
            session = (await self.sessions.load(session_id) if self.sessions
                       else ChatSession(id="", x=np.zeros(len(self.c.symptoms), dtype=np.uint8)))

        # 1 — red flags on the raw text, before any model runs
        red = self._red(message, [])

        # follow-up answer from the previous turn ("yes" sets the pending bit)
        if session.pending:
            ans = None
            if follow_up_answer and follow_up_answer[0] == session.pending:
                ans = follow_up_answer[1]
            else:
                ans = parse_answer(message)
            if ans is True and session.pending in self.sym_index:
                session.x[self.sym_index[session.pending]] = 1
            session.pending = None

        # 2 — extraction (LLM, deterministic fallback)
        with stage("extract"):
            ext = await extract_phrases(self.c.llm, message)
        # (extraction fallback is not counted in medlink_llm_fallback_total: that counter and
        # medlink_llm_provider_total both count explanation requests, so their ratio is a rate)

        # 3 — Eq. 1, then conversation memory
        with stage("match"):
            m = self.c.matcher.match(ext.phrases)
        x_turn = np.asarray(m.x, dtype=np.uint8)
        x = (session.x | x_turn).astype(np.uint8)
        session.x = x
        all_syms = [self.c.symptoms[i] for i in np.flatnonzero(x)]
        # symptom-based red flags (e.g. matched "sharp chest pain"), on the whole session
        red = _combine_red(red, self._red(message, all_syms))

        res = await self._after_match(message, x, m.evidence, red, session, lat, lng)
        res.all_symptoms_in_session = all_syms

        # 12 — save session (bits/asked/counters only)
        session.turns += 1
        if self.sessions:
            with stage("session_save"):
                await self.sessions.save(session)
        return self._record(res)

    async def predict(self, symptom_names: list[str], lat: float | None = None,
                      lng: float | None = None) -> ChatResult:
        """POST /predict: structured symptoms → stages 2–4 (skips stage 1)."""
        self._check_ready()
        x = np.zeros(len(self.c.symptoms), dtype=np.uint8)
        for s in symptom_names:
            x[self.sym_index[s]] = 1
        names = [self.c.symptoms[i] for i in np.flatnonzero(x)]
        complaint = "Symptoms: " + ", ".join(names)
        red = self._red(complaint, names)
        ev = [Evidence(phrase=n, symptom=n, score=1.0) for n in names]
        session = ChatSession(id="", x=x)
        res = await self._after_match(complaint, x, ev, red, session, lat, lng, allow_followup=False)
        res.session_id = None
        res.all_symptoms_in_session = names
        return self._record(res)

    async def _after_match(self, message: str, x: np.ndarray, evidence: list[Evidence],
                           red: RedFlag, session: ChatSession, lat, lng,
                           allow_followup: bool = True) -> ChatResult:
        base = dict(session_id=session.id or None, symptoms=list(evidence))

        # 4 — nothing matched: semantic guardrail on the message alone
        if int(x.sum()) == 0:
            hits = self._retrieve(message)
            from app.pipeline.guardrail import semantic_scope

            scope = semantic_scope(0, hits)
            if red.level is not None:
                # a red-flag message is never refused: send the emergency text and doctors
                specialty = SELF_HARM_SPECIALTY if red.kind == "self_harm" else EMERGENCY_SPECIALTY
                doctors = await self._doctors(specialty, lat, lng)
                return ChatResult(
                    **base, status="ok", llm_provider="template",
                    reply=self._finish_text("", "emergency", red), urgency="emergency",
                    specialty=specialty, recommended_doctors=doctors,
                    sources=_sources(hits) if hits.sufficient else [],
                )
            if scope == "out_of_scope":
                return ChatResult(**base, status="out_of_scope", llm_provider="template",
                                  reply=with_disclaimer(OUT_OF_SCOPE))
            # in scope, no symptoms: a general answer from the passages, no predictions
            text, provider = await self._explain(message, [], hits.passages)
            return ChatResult(**base, status="ok", llm_provider=provider,
                              reply=with_disclaimer(text), sources=_sources(hits))

        # 5 — Eq. 2
        with stage("classify"):
            preds = self.c.classifier.top_k(x, k=self.s.top_k)

        # 6 — retrieval with q′ = q + names(D_k)
        names = [p.disease for p in preds]
        try:
            from app.pipeline.retriever import stage3_query

            q2 = stage3_query(message, names)
        except ImportError:
            q2 = f"{message} {', '.join(names)}"
        hits = self._retrieve(q2)

        # 7 — explanation, or the fixed insufficient-evidence text (no LLM call)
        if not hits.sufficient:
            status, text, provider = "insufficient_evidence", INSUFFICIENT_EVIDENCE, "template"
        else:
            status = "ok"
            text, provider = await self._explain(message, preds, hits.passages)

        # 8 — specialty (Eq. 3) and urgency
        with stage("triage"):
            row = self._specialty_row(preds[0].disease)
            specialty = row.specialty if row else DEFAULT_SPECIALTY
            urgency = self._urgency(red, row)
            # Safety deviation from Eq. 3 (documented in docs/ARCHITECTURE.md): when a red flag
            # fired, the recommendation follows the red flag, not h(top1). Crushing chest pain
            # must point to emergency care even if the classifier's top-1 is a rib condition.
            if red.level is not None and red.kind == "self_harm":
                specialty = SELF_HARM_SPECIALTY
            elif red.level is not None:
                specialty = EMERGENCY_SPECIALTY

        # 9 — follow-up question
        follow = None
        if (allow_followup and self.c.followup is not None and should_ask(x, preds)
                and session.followups < self.s.max_followups):
            with stage("followup"):
                follow = self.c.followup.next_question(x, preds, session.asked)
            if follow:
                session.asked.append(follow.symptom)
                session.pending = follow.symptom
                session.followups += 1

        # 10 — doctors; 11 — disclaimer and emergency text
        doctors = await self._doctors(specialty, lat, lng)
        return ChatResult(
            **base, status=status, llm_provider=provider,
            reply=self._finish_text(text, urgency, red), predictions=preds,
            specialty=specialty, urgency=urgency, follow_up=follow,
            sources=_sources(hits) if hits.sufficient else [], recommended_doctors=doctors,
        )
