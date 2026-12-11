"""Stage 4 - explanation text (Eq. 4, Fig. 3) with output checks and the BioMedLM token budget.

- ``generate_explanation``: asks the LLM router for text, runs ``check_output`` (P4a.4), and
  falls back to ``template_explanation`` when the text is missing or fails a check (R5). The
  result always ends with ``DISCLAIMER`` (via ``with_disclaimer``). The text is never parsed for
  diseases and never changes the predictions (plan README rule 2).
- ``build_biomedlm_prompt``: the paper's prompt u = [q ; {(d, P(d|x))} ; R_m] in BioMedLM's
  fine-tuning format, fitted into 1024 tokens with room for the generation cap (P4a.5, R4,
  07-achieving-the-paper.md §4).
- ``format_extract_prompt`` / ``extract_completion`` / ``explain_completion``: the fine-tuning
  formats (P4b.1, P4b.2). ``ml/src/make_finetune_data.py`` and ``ml/inference_server`` import these,
  so training and inference prompts are produced by the same code.

This module must stay light (stdlib + app.safety_text + app.llm.base): it is copied into the
inference-server image and the Kaggle dataset bundle.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from app.llm.base import format_candidates, format_passages
from app.safety_text import DISCLAIMER, with_disclaimer

EOS = "<|endoftext|>"
MAX_CTX = 1024  # BioMedLM n_positions (config.json)
GEN_CAP = 110  # explanation generation cap, 07 §4
MAX_OUTPUT_CHARS = 1200  # P4a.4

# ------------------------------------------------------------------ fine-tuning prompt formats


def _clean_field(text: str) -> str:
    """One line, no section markers: user text can never forge a ``###`` field."""
    text = re.sub(r"#{2,}", " ", text or "")
    text = text.replace(EOS, " ")
    return re.sub(r"\s+", " ", text).strip()


def format_extract_prompt(complaint: str) -> str:
    return f"### Task: extract symptoms\n### Complaint: {_clean_field(complaint)}\n### Symptoms:"


def extract_completion(phrases: list[str]) -> str:
    """Target for an extraction pair. Empty list -> empty target (negatives, P4b.1)."""
    joined = "; ".join(_clean_field(p) for p in phrases if p.strip())
    return f" {joined}{EOS}" if joined else EOS


def _explain_prompt(complaint: str, candidates: str, passages: list[str]) -> str:
    return (
        "### Task: explain\n"
        f"### Complaint: {complaint}\n"
        f"### Candidates: {candidates}\n"
        f"### Evidence: {format_passages(passages)}\n"
        "### Explanation:"
    )


def explain_completion(text: str) -> str:
    return f" {_clean_field(text)}{EOS}"


# ------------------------------------------------------------------ token counting

# Approximate counter used when BioMedLM's tokenizer is not available (unit tests, backend
# without the tokenizer files). Pieces = words split at digits/punctuation; the factor was
# calibrated against the real tokenizer so that it OVER-estimates (never under-) on medical
# and lay text - see tests/pipeline/test_generator.py::test_approx_counter_overestimates.
_APPROX_PIECE = re.compile(r"[A-Za-z]+|\d|[^\sA-Za-z\d]")
APPROX_FACTOR = 1.5


def approx_token_count(text: str) -> int:
    pieces = _APPROX_PIECE.findall(text)
    long_words = sum(1 for p in pieces if len(p) > 8)  # long words split into more BPE pieces
    return math.ceil(APPROX_FACTOR * len(pieces) + 0.5 * long_words)


def count_tokens(text: str, tokenizer: Any = None) -> int:
    """Token count with a HF ``transformers`` tokenizer, a ``tokenizers.Tokenizer``, a callable
    returning ids, or (None) the conservative approximate counter."""
    if tokenizer is None:
        return approx_token_count(text)
    if callable(tokenizer) and not hasattr(tokenizer, "encode"):
        return len(tokenizer(text))
    # Both transformers tokenizers and tokenizers.Tokenizer accept add_special_tokens.
    enc = tokenizer.encode(text, add_special_tokens=False)
    return len(enc.ids) if hasattr(enc, "ids") else len(enc)


_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[A-Z0-9])")


def split_sentences(text: str) -> list[str]:
    parts = [s.strip() for s in _SENT_SPLIT.split(text.strip()) if s.strip()]
    return parts or ([text.strip()] if text.strip() else [])


def _largest_fitting(n: int, fits) -> int:
    """Largest k in [1, n] with fits(k) True (fits monotone decreasing in k); 0 if none."""
    lo, hi, best = 1, n, 0
    while lo <= hi:
        mid = (lo + hi) // 2
        if fits(mid):
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    return best


def build_biomedlm_prompt(
    complaint: str,
    candidates: list,
    passages: list[str],
    tokenizer: Any = None,
    max_ctx: int = MAX_CTX,
    gen_cap: int = GEN_CAP,
) -> tuple[str, bool]:
    """Return ``(prompt, trimmed)`` with ``count_tokens(prompt) <= max_ctx - gen_cap``.

    Policy (07 §4): put all passages in full when they fit. Otherwise trim the END of the
    lowest-ranked passage at a sentence boundary; if one sentence of it is all that is left and the
    prompt still overflows, continue with the next-lowest passage. Never drop a passage (m stays
    3): each keeps at least its first sentence. Only if that is still too long (pathological
    input) are words cut from the ends of passages (lowest first, keeping >= 8 words each) and
    finally from the end of the complaint.
    """
    budget = max_ctx - gen_cap
    comp = _clean_field(complaint)
    cand = format_candidates(candidates)
    ps = [_clean_field(p) for p in passages]

    def ok(c: str, plist: list[str]) -> bool:
        return count_tokens(_explain_prompt(c, cand, plist), tokenizer) <= budget

    if ok(comp, ps):
        return _explain_prompt(comp, cand, ps), False

    # Phase 1: sentence-boundary trimming, lowest-ranked passage first.
    sents = [split_sentences(p) for p in ps]
    cur = [" ".join(s) for s in sents]
    for i in reversed(range(len(ps))):
        s = sents[i]

        def fits_s(k: int, i: int = i, s: list[str] = s) -> bool:
            return ok(comp, cur[:i] + [" ".join(s[:k])] + cur[i + 1 :])

        k = _largest_fitting(len(s), fits_s)
        if k:
            cur[i] = " ".join(s[:k])
            return _explain_prompt(comp, cand, cur), True
        cur[i] = s[0] if s else ""

    # Phase 2: word-level cut of the remaining first sentences, lowest-ranked first.
    min_words = 8
    for i in reversed(range(len(cur))):
        words = cur[i].split()
        if len(words) <= min_words:
            continue

        def fits_w(k: int, i: int = i, words: list[str] = words) -> bool:
            return ok(comp, cur[:i] + [" ".join(words[: min_words + k - 1])] + cur[i + 1 :])

        k = _largest_fitting(len(words) - min_words + 1, fits_w)
        if k:
            cur[i] = " ".join(words[: min_words + k - 1])
            return _explain_prompt(comp, cand, cur), True
        cur[i] = " ".join(words[:min_words])

    # Phase 3: cut the complaint from the end.
    cw = comp.split()

    def fits_c(k: int) -> bool:
        return ok(" ".join(cw[:k]), cur)

    k = _largest_fitting(len(cw), fits_c)
    if k:
        return _explain_prompt(" ".join(cw[:k]), cand, cur), True
    raise ValueError("prompt cannot fit the token budget even after trimming")


# ------------------------------------------------------------------ output checks (P4a.4)

DOSE_RE = re.compile(r"\d+(?:[.,]\d+)?\s?(?:mg|ml|mcg|µg|ug)\b", re.IGNORECASE)

# Disease names that are also everyday words or symptom words; whole-word matches of these are
# NOT treated as naming an unlisted disease (they appear in normal explanatory text, e.g. "a
# burn", "during pregnancy", "anxiety"). Names that are exactly a symptom name in symptoms.json
# ("depression", "diaper rash", "drug abuse", "lymphedema") are exempt for the same reason; those
# are passed to check_output via EXEMPT_DISEASE_NAMES below and pinned by a test.
COMMON_WORD_DISEASES = frozenset(
    {"burn", "scar", "pregnancy", "menopause", "anxiety", "floaters", "indigestion", "obesity"}
)
SYMPTOM_NAMED_DISEASES = frozenset({"depression", "diaper rash", "drug abuse", "lymphedema"})
EXEMPT_DISEASE_NAMES = COMMON_WORD_DISEASES | SYMPTOM_NAMED_DISEASES
# Symptom phrases (symptoms.json) that contain a disease name; masked before the disease scan so
# restating the symptom ("flu-like syndrome", "acne or pimples") is not a disease mention.
SYMPTOM_PHRASES_WITH_DISEASE_WORDS = ("anxiety and nervousness", "acne or pimples", "flu-like")

_GENERIC_PAREN = {"bleeding", "movement", "cocaine", "opioids", "barbiturates", "methamphetamine"}


def disease_surface_forms(name: str) -> set[str]:
    """Strings that count as naming disease ``name`` (lower-case).

    "gastroesophageal reflux disease (gerd)" -> {the full name, "gastroesophageal reflux
    disease", "gerd"}. Generic parentheticals ("ear disorder", "skin condition", "cocaine") are
    not used as forms.
    """
    name = name.strip().lower()
    forms = {name}
    m = re.fullmatch(r"(.*?)\s*\(([^)]*)\)\s*(.*)", name)
    if m:
        base = f"{m.group(1)} {m.group(3)}".strip()
        forms.add(re.sub(r"\s+", " ", base))
        paren = m.group(2).strip()
        if (
            paren
            and len(paren) >= 3
            and paren not in _GENERIC_PAREN
            and "disorder" not in paren
            and "condition" not in paren
        ):
            forms.add(paren)
    return {f for f in forms if f}


def _word_re(forms: list[str]) -> re.Pattern[str]:
    alt = "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True))
    return re.compile(rf"(?<![a-z0-9])(?:{alt})(?:s|es)?(?![a-z0-9])")


@lru_cache(maxsize=8)
def _disease_index(names: frozenset[str]) -> tuple[re.Pattern[str], dict[str, str]]:
    form_to_name: dict[str, str] = {}
    for n in sorted(names):
        for f in disease_surface_forms(n):
            form_to_name.setdefault(f, n)
    return _word_re(list(form_to_name)), form_to_name


def _lookup(match: str, form_to_name: dict[str, str]) -> str | None:
    for cand in (match, match[:-1], match[:-2]):
        if cand in form_to_name:
            return form_to_name[cand]
    return None


_DIAG_LEAD = re.compile(
    r"\byou(?:\s+(?:definitely|probably|likely|clearly|certainly|most likely|actually|already|"
    r"do|really))?(?:\s+have|\s+have got|'ve got|'ve|\s+got|\s+are suffering from|"
    r"\s+suffer from|\s+are diagnosed with|\s+have been diagnosed with|\s+are having)\s+"
    r"(?:(?:a|an|the|some)\s+)?(?:(?:case|form|type|bout)\s+of\s+)?(?:(?:a|an|the)\s+)?$"
)
_DIAG_GENERIC = re.compile(r"\byour diagnosis is\b|\bi diagnose\b|\byou are diagnosed\b")


def _norm_text(text: str) -> str:
    t = text.lower().replace("’", "'")
    return re.sub(r"\s+", " ", t)


def _mask(text: str, pattern: re.Pattern[str]) -> str:
    return pattern.sub(lambda m: " " * len(m.group(0)), text)


def _repetitive(text: str) -> bool:
    sents = [re.sub(r"\W+", " ", s.lower()).strip() for s in split_sentences(text)]
    sents = [s for s in sents if len(s.split()) >= 4]
    if sents and max(Counter(sents).values()) >= 2:
        return True
    words = re.findall(r"\w+", text.lower())
    grams = Counter(tuple(words[i : i + 6]) for i in range(max(0, len(words) - 5)))
    return bool(grams) and max(grams.values()) >= 3


def check_output(
    text: str | None,
    candidates: list,
    disease_names: set[str] | frozenset[str],
    complaint: str | None = None,
) -> list[str]:
    """Return the names of failed checks (empty list = the text may be shown).

    Checks: ``empty``; ``too_long`` (>= 1,200 chars); ``dose`` (``\\d+\\s?(mg|ml|mcg)``);
    ``unlisted_disease:<name>`` - a disease from diseases.json that is not in D_k, matched
    whole-word and case-insensitively on its surface forms (plural ``s``/``es`` allowed);
    ``diagnosis_wording`` - "you have <disease>" and similar; ``repetition`` - degenerate loops
    (R5: small models repeat).

    Not counted as unlisted: diseases whose name is part of a D_k name ("bronchitis" when D_k has
    "acute bronchitis"); ``EXEMPT_DISEASE_NAMES`` (common/symptom words); disease names the user
    wrote in the complaint (the text may echo them).
    """
    if text is None or not text.strip():
        return ["empty"]
    failed: list[str] = []
    if len(text) >= MAX_OUTPUT_CHARS:
        failed.append("too_long")
    if DOSE_RE.search(text):
        failed.append("dose")

    names = frozenset(n.strip().lower() for n in disease_names)
    pattern, form_to_name = _disease_index(names)
    dk = {str(c[0] if isinstance(c, tuple | list) else c.disease).lower() for c in candidates}
    dk_forms = set().union(*(disease_surface_forms(d) for d in dk)) if dk else set()
    allowed = set(dk) | EXEMPT_DISEASE_NAMES
    for d in dk_forms:  # diseases whose name is a run of words inside a D_k name
        w = d.split()
        for i in range(len(w)):
            for j in range(i + 1, len(w) + 1):
                n = form_to_name.get(" ".join(w[i:j]))
                if n:
                    allowed.add(n)
    if complaint:
        for m in pattern.finditer(_norm_text(complaint)):
            n = _lookup(m.group(0), form_to_name)
            if n:
                allowed.add(n)

    t = _norm_text(text)
    # Diagnosis wording is checked on the unmasked text, for every disease (D_k included).
    for m in pattern.finditer(t):
        if _DIAG_LEAD.search(t[max(0, m.start() - 60) : m.start()]):
            failed.append("diagnosis_wording")
            break
    else:
        if _DIAG_GENERIC.search(t):
            failed.append("diagnosis_wording")

    masked = _mask(t, _word_re(list(SYMPTOM_PHRASES_WITH_DISEASE_WORDS)))
    if dk_forms:
        masked = _mask(masked, _word_re(list(dk_forms)))
    seen: set[str] = set()
    for m in pattern.finditer(masked):
        n = _lookup(m.group(0), form_to_name)
        if n and n not in allowed and n not in seen:
            seen.add(n)
            failed.append(f"unlisted_disease:{n}")

    if _repetitive(text):
        failed.append("repetition")
    return failed


# ------------------------------------------------------------------ template fallback (R5)


def _pct(p: float) -> str:
    return "<1%" if p < 0.005 else f"{p * 100:.0f}%"


def _source_title(src: Any) -> str | None:
    if src is None:
        return None
    title = src if isinstance(src, str) else getattr(src, "title", None)
    title = _clean_field(str(title)) if title else ""
    return title or None


def _quote(passage: str, max_chars: int = 240) -> str | None:
    """First one or two dose-free sentences of a passage, cut at a word boundary."""
    out = ""
    for sent in split_sentences(_clean_field(passage)):
        if DOSE_RE.search(sent) or len(sent.split()) < 4:  # skip doses and heading fragments
            continue
        cand = f"{out} {sent}".strip()
        if out and len(cand) > max_chars:
            break
        out = cand
        if len(out) >= max_chars // 2:
            break
    if not out:
        return None
    if len(out) > max_chars:
        out = out[: max_chars - 3].rsplit(" ", 1)[0].rstrip(",;:") + "..."
    return out


def template_explanation(
    candidates: list, passages: list[str], sources: list | None = None
) -> str:
    """Deterministic plain-language explanation, used whenever no LLM text can be shown (no
    provider configured, provider error, or a failed output check - R5).

    Built only from D_k (stated as possibilities, never a diagnosis) and short quotes of the
    retrieved passages with their titles (``sources``: ``contracts.Source`` objects or title
    strings, parallel to ``passages``). Sentences with doses are never quoted. Ends without the
    disclaimer: ``generate_explanation`` appends it.
    """
    pairs = [
        (c[0], float(c[1])) if isinstance(c, tuple | list) else (c.disease, c.probability)
        for c in candidates
    ]
    lines: list[str] = []
    if pairs:
        (d1, p1), rest = pairs[0], pairs[1:]
        head = (
            "From what you described, the symptom checker's statistical model suggests a few "
            f"possibilities. The closest match is {d1} (about {_pct(p1)})"
        )
        near, far = rest[:2], rest[2:]
        if near:
            head += ", followed by " + " and ".join(f"{d} ({_pct(p)})" for d, p in near)
        head += "."
        if far:
            head += " Less likely: " + ", ".join(d for d, _ in far) + "."
        lines.append(head)
        lines.append(
            "These are only possibilities to talk over with a doctor, not a diagnosis. Only a "
            "doctor who examines you can tell what is causing your symptoms."
        )
    else:
        lines.append(
            "The symptom checker could not match what you described to any condition it knows."
        )
    quotes = []
    for i, p in enumerate(passages[:3]):
        q = _quote(p)
        if not q:
            continue
        title = _source_title(sources[i]) if sources and i < len(sources) else None
        quotes.append(f'- {title or f"Source [{i + 1}]"}: "{q}"')
    if quotes:
        lines.append("What trusted health information says:")
        lines.extend(quotes)
    lines.append(
        "If your symptoms get worse, last longer than expected, or you feel very unwell, "
        "see a doctor promptly."
    )
    return "\n".join(lines)


# ------------------------------------------------------------------ stage 4 entry point


@dataclass
class Explanation:
    text: str
    provider: str
    fell_back: bool
    trimmed: bool
    failed_checks: list[str] = field(default_factory=list)


async def generate_explanation(
    router: Any,
    complaint: str,
    candidates: list,
    passages: list[str],
    disease_names: set[str],
    sources: list | None = None,
) -> Explanation:
    """Ask the router (configured provider -> groq), check the text, else use the template.

    ``failed_checks`` holds ``["no_output"]`` when every provider failed, otherwise the names
    returned by ``check_output``. ``trimmed`` is True when a BioMedLM prompt had to be cut.
    ``sources`` (optional, parallel to ``passages``) gives the template its passage titles.
    With no provider configured (no Groq key, no BioMedLM URL) the router answers
    ``(None, "none")`` at once and the template is used - the app needs no LLM to work.
    """
    pairs = [
        (c.disease, float(c.probability)) if hasattr(c, "disease") else (c[0], float(c[1]))
        for c in candidates
    ]
    try:
        text, provider = await router.explain(complaint, pairs, passages)
    except Exception:  # noqa: BLE001 - the router never raises; belt and braces
        text, provider = None, "none"
    trimmed = bool(getattr(text, "trimmed", False))
    if text is None or not str(text).strip():
        failed = ["no_output"]
    else:
        failed = check_output(str(text), candidates, disease_names, complaint=complaint)
    if failed:
        body = template_explanation(candidates, passages, sources)
        return Explanation(with_disclaimer(body), "template", True, trimmed, failed)
    body = str(text).strip()
    return Explanation(with_disclaimer(body), provider, False, trimmed, [])


__all__ = [
    "DISCLAIMER",
    "EOS",
    "Explanation",
    "approx_token_count",
    "build_biomedlm_prompt",
    "check_output",
    "count_tokens",
    "disease_surface_forms",
    "explain_completion",
    "extract_completion",
    "format_extract_prompt",
    "generate_explanation",
    "split_sentences",
    "template_explanation",
]
