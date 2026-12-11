"""Deterministic, no-LLM symptom-phrase extractor and the shared negation helper.

03-target-architecture.md §4 step 2: when the language model fails or returns something
unparseable, the orchestrator falls back to ``fallback_phrases(message)``: split the message
into clauses on punctuation and conjunctions, drop the negated parts, and emit each surviving
clause plus its 1-4-word n-grams (deduplicated, capped). The phrases then go through the same
Eq. 1 matcher as LLM-extracted phrases, so τ = 0.70 is the only gate on what becomes a symptom.

The negation rule (``strip_negated``) is shared with ``matcher.py`` so both paths treat
"no fever" the same way: a negation cue negates the rest of its clause, up to
``NEGATION_WINDOW`` tokens after the cue. A cue directly followed by a normal body function
("no appetite", "not sleeping", "no energy") is *not* treated as negation, because there the
negation itself describes the symptom (decreased appetite, insomnia, fatigue).
"""

from __future__ import annotations

import re


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# Single- and multi-word cues, lower case, apostrophes normalised to "'".
NEGATION_CUES: tuple[str, ...] = (
    "no",
    "not",
    "without",
    "denies",
    "denied",
    "deny",
    "never",
    "don't have",
    "do not have",
    "dont have",
    "doesn't have",
    "does not have",
    "didn't have",
    "did not have",
    "haven't had",
    "have not had",
)
NEGATION_WINDOW = 5  # tokens after the cue that the cue negates (rest of clause, capped)

# Words that, right after a cue, mean the negation *is* the complaint ("no appetite").
_NORMAL_FUNCTION = _words(
    """appetite energy strength sleep sleeping slept rest rested period periods menses urine
    urinating peeing pee passing feeling feel sensation taste smell sex libido interest desire
    able hungry hunger well eating eat feeding growing gaining hearing breathing breathe getting
    moving"""
)
# Fillers allowed between the cue and the function word ("no real appetite", "not any energy").
_FILLERS = _words("a an any much the real enough my been really very")

_CONJUNCTIONS = ("but", "and", "however", "although", "though", "except", "yet", "also", "plus")
_CLAUSE_SPLIT = re.compile(
    r"[.,;:!?()\[\]\n\r\t/]+|\b(?:" + "|".join(_CONJUNCTIONS) + r")\b", flags=re.IGNORECASE
)
_TOKEN = re.compile(r"[a-z0-9]+(?:['-][a-z0-9]+)*")

_CUE_TOKENS: tuple[tuple[str, ...], ...] = tuple(
    sorted((tuple(c.split()) for c in NEGATION_CUES), key=len, reverse=True)
)

# Stop words for n-gram filtering: an n-gram may not start or end with one, and must contain
# at least one non-stop word. Deliberately small; body parts and verbs like "hurts" stay in.
STOPWORDS = _words(
    """a an the i i'm im i've ive i'd me my mine myself we our you your he she it it's its they
    them their is am are was were be been being have has had having do does did doing will would
    can could should shall may might must of in on at to for from by with about as into onto over
    under than then that this these those there here what which who whom when where why how all
    some any so very really just too also since ago for still even quite lot lots bit little
    since day days week weeks month months year years yesterday today morning night last past
    feel feeling felt get getting got keep keeps kept like or if while because now currently
    pretty kind sort since around always often sometimes hi hello please doctor help thanks"""
)
MAX_PHRASES = 60
MAX_NGRAM = 4

# N-gram rule against garbage matches (measured in ml/reports/matcher.json): an n-gram made
# only of location words ("ear", "lower back", "urine") or only of quality words ("swollen",
# "red itchy") names no particular symptom, yet it reaches τ against every alias that shares
# the word ("swollen" ~ "swollen ankles", "swollen glands", ...). Such n-grams are not emitted;
# the full clause still is, and mixed n-grams ("knee aches", "ear pain") are kept.
LOCATION_WORDS = _words(
    """head forehead face cheek cheeks eye eyes eyelid eyelids ear ears nose nostril nostrils
    mouth lip lips tongue tooth teeth gum gums jaw throat neck shoulder shoulders arm arms elbow
    elbows wrist wrists hand hands finger fingers thumb chest breast breasts nipple nipples heart
    lung lungs rib ribs back spine stomach tummy belly abdomen waist side sides hip hips groin
    pelvis bladder kidney kidneys penis scrotum testicle testicles balls vagina vulva anus bottom
    rectum leg legs thigh thighs knee knees calf calves ankle ankles foot feet toe toes heel heels
    skin scalp hair nails nail body muscle muscles joint joints bone bones gland glands lower upper
    left right whole front urine pee peeing urinate urinating poop pooping stool stools motion
    motions period periods mucus phlegm blood sweat vision voice"""
)
QUALITY_WORDS = _words(
    """swollen swelling puffy sore pain pains painful ache aches aching achy hurt hurts hurting
    itchy itching itch itches stiff stiffness tight tightness dry dryness red redness weak
    weakness numb lump lumps bump bumps mass bleeding bleed bleeds burning burns burn cramp cramps
    cramping spasm spasms killing pounding throbbing sharp dull severe bad terrible constant
    constantly frequent frequently heavy light lot discharge strange different up"""
)


def is_vague(tokens: list[str]) -> bool:
    """True for an n-gram that is purely location or purely quality (see above)."""
    return all(t in LOCATION_WORDS for t in tokens) or all(t in QUALITY_WORDS for t in tokens)


def _normalise(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'").replace("`", "'")
    return re.sub(r"\s+", " ", text.strip().lower())


def tokenize(text: str) -> list[str]:
    """Lower-case word tokens; apostrophes and inner hyphens are kept ("can't", "flu-like")."""
    return _TOKEN.findall(_normalise(text))


def split_clauses(text: str) -> list[str]:
    """Split on punctuation and coordinating conjunctions; empty pieces are dropped."""
    parts = _CLAUSE_SPLIT.split(_normalise(text))
    return [p.strip() for p in parts if p and p.strip()]


def _cue_at(tokens: list[str], i: int) -> int:
    """Length of the negation cue starting at tokens[i], or 0."""
    for cue in _CUE_TOKENS:
        if tuple(tokens[i : i + len(cue)]) == cue:
            return len(cue)
    return 0


def _is_functional(tokens: list[str], j: int) -> bool:
    """True if a normal-function word follows position j (after at most two fillers)."""
    for k in range(j, min(j + 3, len(tokens))):
        if tokens[k] in _NORMAL_FUNCTION:
            return True
        if tokens[k] not in _FILLERS:
            return False
    return False


def surviving_segments(clause_tokens: list[str]) -> list[list[str]]:
    """Token runs of one clause that are not inside a negation scope."""
    segments: list[list[str]] = []
    current: list[str] = []
    i = 0
    n = len(clause_tokens)
    while i < n:
        cue_len = _cue_at(clause_tokens, i)
        if cue_len and not _is_functional(clause_tokens, i + cue_len):
            if current:
                segments.append(current)
                current = []
            i += cue_len + NEGATION_WINDOW  # skip the cue and the tokens it negates
            continue
        current.append(clause_tokens[i])
        i += 1
    if current:
        segments.append(current)
    return segments


def has_negation(text: str) -> bool:
    toks = tokenize(text)
    return any(
        _cue_at(toks, i) and not _is_functional(toks, i + _cue_at(toks, i))
        for i in range(len(toks))
    )


def strip_negated(text: str) -> str:
    """Remove negated spans. Returns the text unchanged when it has no negation cue, the
    surviving words when it has, and "" when everything was negated ("no fever" -> "")."""
    if not has_negation(text):
        return text.strip()
    kept: list[str] = []
    for clause in split_clauses(text):
        for seg in surviving_segments(tokenize(clause)):
            kept.append(" ".join(seg))
    return " ".join(kept).strip()


def has_content(tokens: list[str]) -> bool:
    return any(t not in STOPWORDS for t in tokens)


def fallback_phrases(text: str, max_phrases: int = MAX_PHRASES) -> list[str]:
    """Clauses (negated parts removed) followed by their 1..4-word n-grams.

    N-grams must not start or end with a stop word, so "my head hurts" yields the clause itself
    and "head hurts" but not "my head"; purely-location or purely-quality n-grams ("head",
    "hurts") are dropped (``is_vague``). Order: all clauses, then n-grams by length 1, 2, 3, 4
    in text order; deduplicated; at most ``max_phrases``.
    """
    units: list[list[str]] = []
    for clause in split_clauses(text):
        for seg in surviving_segments(tokenize(clause)):
            if has_content(seg):
                units.append(seg)

    out: list[str] = []
    seen: set[str] = set()

    def add(tokens: list[str]) -> None:
        phrase = " ".join(tokens)
        if phrase and phrase not in seen:
            seen.add(phrase)
            out.append(phrase)

    for seg in units:
        add(seg)
    for n in range(1, MAX_NGRAM + 1):
        for seg in units:
            for i in range(len(seg) - n + 1):
                gram = seg[i : i + n]
                if gram[0] in STOPWORDS or gram[-1] in STOPWORDS:
                    continue
                if (n == 1 and len(gram[0]) < 3) or is_vague(gram):
                    continue
                add(gram)
    return out[:max_phrases]
