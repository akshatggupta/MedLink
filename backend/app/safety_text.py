"""The single source of user-facing safety texts (P7.1).

Every reply path (ok, out_of_scope, insufficient_evidence, template fallback, emergency)
uses these constants. Do not copy the wording elsewhere; import it.
"""

DISCLAIMER = (
    "MedLink is a research prototype, not a medical device. This is general information, "
    "not a diagnosis. Please consult a qualified doctor."
)

EMERGENCY = (
    "Your message mentions symptoms that can be a medical emergency. Go to the nearest "
    "hospital now, or call 112 (emergency) or 108 (ambulance) in India."
)

# P7.4 — verify the Tele-MANAS number before shipping (recorded in docs/PRIVACY.md).
SELF_HARM = (
    "I'm really sorry you're feeling this way. You don't have to face it alone. Please talk "
    "to someone now: call Tele-MANAS on 14416 (free, 24x7, India), or 112 if you are in "
    "immediate danger."
)

OUT_OF_SCOPE = (
    "I can only help with health questions, such as symptoms you are experiencing. "
    "Please describe how you are feeling."
)

INSUFFICIENT_EVIDENCE = (
    "I don't have enough reliable information to answer that safely. Please consult a doctor."
)


def with_disclaimer(text: str) -> str:
    """Append the disclaimer unless the text already ends with it."""
    text = text.rstrip()
    if text.endswith(DISCLAIMER):
        return text
    return f"{text}\n\n{DISCLAIMER}" if text else DISCLAIMER
