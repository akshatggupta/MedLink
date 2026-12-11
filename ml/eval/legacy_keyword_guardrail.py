"""The released prototype's keyword guardrail, preserved verbatim (P0.10).

Copied from app/api/chat/route.ts at commit 4723b35 before that route is removed (P6).
P9 (E2) uses it to reproduce the paper's Sec. IV-D check (right on 3 of 8 prompts).
Behaviour: lower-case the message; it is "medical" if ANY keyword is a substring.
"""

from __future__ import annotations

MEDICAL_KEYWORDS: tuple[str, ...] = (
    "symptom", "pain", "fever", "headache", "sick", "disease", "treatment",
    "medicine", "doctor", "health", "injury", "hurt", "ache", "infection",
    "cough", "cold", "flu", "nausea", "vomit", "diarrhea", "rash", "swelling",
    "bleeding", "dizzy", "fatigue", "tired", "weak", "medication", "prescription",
    "diagnosis", "condition", "chest", "stomach", "throat", "ear", "eye",
    "allergy", "breathing", "heart", "blood", "pressure", "diabetes", "cancer",
    "covid", "vaccine", "virus", "bacteria", "medical", "hospital", "clinic",
    "should i see", "what causes", "how to treat", "is it normal", "remedy",
)

REFUSAL = (
    "I'm a medical assistant and can only help with health-related questions. "
    "Please ask me about symptoms, conditions, or general health concerns."
)


def is_medical_query(message: str) -> bool:
    """True if the legacy filter would pass the message to the LLM."""
    lower = message.lower()
    return any(k in lower for k in MEDICAL_KEYWORDS)
