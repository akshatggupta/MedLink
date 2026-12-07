"""Prometheus metrics (P5.16). Labels carry no user identifiers — only bounded enums."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

STAGE_SECONDS = Histogram(
    "medlink_pipeline_stage_seconds",
    "Time spent in each pipeline stage",
    ["stage"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20),
)
CHAT_STATUS = Counter("medlink_chat_status_total", "Chat replies by status", ["status"])
LLM_PROVIDER = Counter("medlink_llm_provider_total", "Which provider produced text", ["provider"])
LLM_FALLBACK = Counter("medlink_llm_fallback_total", "LLM calls that fell back to another path")
URGENCY = Counter("medlink_urgency_total", "Urgency levels returned", ["level"])
BOOKINGS = Counter("medlink_bookings_total", "Booking attempts by result", ["result"])
PROMPT_TRIMMED = Counter(
    "medlink_prompt_trimmed_total", "Explain prompts whose last passage was trimmed to fit"
)
OUTPUT_CHECK_FAILED = Counter(
    "medlink_output_check_failed_total", "Generated texts replaced by the template", ["check"]
)
COMPONENT_READY = Gauge("medlink_component_ready", "1 when a pipeline component is loaded", ["component"])

# Stage names used as label values (bounded set)
STAGES = (
    "session_load", "red_flags", "extract", "match", "classify", "retrieve",
    "explain", "triage", "followup", "doctors", "session_save", "total",
)
CHECK_LABELS = (
    "no_output", "empty", "too_long", "dose", "diagnosis_wording", "repetition",
    "unlisted_disease", "other",
)
