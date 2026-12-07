"""P3.3 — token-window chunking at 256 tokens with 32-token overlap (MiniLM word-pieces).

How tokens are counted (so the embedder never silently truncates a chunk):
all-MiniLM-L6-v2 reads at most 256 word-pieces *including* [CLS] and [SEP]. A chunk is the
exact string the embedder sees: "<topic title>\\n<body window>". The 256-token budget is spent on
that whole input:

    2 (CLS, SEP) + len(title prefix) + len(body window) <= 256

so the body window holds 256 - 2 - len(prefix) word-pieces. Consecutive windows of the same
topic share 32 body word-pieces. Window edges are snapped to whole words (an end never splits a
word; a start moves back to the start of its word), so a full chunk is 256 tokens or a few
fewer, and the overlap is 32 or a few more — never more than 256, never less than 32. The last
window of a topic is shorter. ``chunk_doc`` re-encodes every chunk and asserts the bound.
"""

from __future__ import annotations

from functools import lru_cache

from tokenizers import Tokenizer

MINILM_REPO = "sentence-transformers/all-MiniLM-L6-v2"
CHUNK_TOKENS = (
    256  # including [CLS]/[SEP] and the title prefix = MiniLM's max_seq_length
)
OVERLAP_TOKENS = 32
N_SPECIAL = 2  # [CLS] ... [SEP]


@lru_cache(maxsize=1)
def minilm_tokenizer() -> Tokenizer:
    """tokenizer.json of all-MiniLM-L6-v2 from the HF hub, with truncation/padding disabled."""
    from huggingface_hub import hf_hub_download

    tok = Tokenizer.from_file(hf_hub_download(MINILM_REPO, "tokenizer.json"))
    tok.no_truncation()
    tok.no_padding()
    return tok


def n_tokens(tok: Tokenizer, text: str) -> int:
    """Word-pieces the embedder sees for `text`, special tokens included."""
    return len(tok.encode(text, add_special_tokens=True).ids)


def _windows(
    word_ids: list[int | None], budget: int, overlap: int
) -> list[tuple[int, int]]:
    n = len(word_ids)
    if n == 0:
        return []
    out: list[tuple[int, int]] = []
    s = 0
    while True:
        e = min(s + budget, n)
        if e < n:  # do not split a word at the end
            while (
                e > s + 1 and word_ids[e] is not None and word_ids[e] == word_ids[e - 1]
            ):
                e -= 1
        out.append((s, e))
        if e >= n:
            return out
        ns = max(e - overlap, 0)
        while ns > 0 and word_ids[ns] is not None and word_ids[ns] == word_ids[ns - 1]:
            ns -= 1  # start at the beginning of a word (overlap grows, never shrinks)
        if ns <= s:  # pathological: a single word longer than the step; force progress
            ns = e - overlap if e - overlap > s else e
        s = ns


def chunk_text(
    tok: Tokenizer,
    title: str,
    body: str,
    size: int = CHUNK_TOKENS,
    overlap: int = OVERLAP_TOKENS,
) -> list[str]:
    """Split `body` into title-prefixed chunks that each encode to <= `size` word-pieces."""
    prefix = f"{title}\n"
    n_prefix = len(tok.encode(prefix, add_special_tokens=False).ids)
    budget = size - N_SPECIAL - n_prefix
    if budget <= 2 * overlap:
        raise ValueError(f"title too long for a {size}-token chunk: {title!r}")
    enc = tok.encode(body, add_special_tokens=False)
    chunks = []
    for s, e in _windows(enc.word_ids, budget, overlap):
        text = prefix + body[enc.offsets[s][0] : enc.offsets[e - 1][1]]
        n = n_tokens(tok, text)
        if n > size:  # would be silently truncated by the embedder
            raise AssertionError(f"chunk of {title!r} has {n} > {size} tokens")
        chunks.append(text)
    return chunks


def chunk_doc(tok: Tokenizer, doc: dict, body: str) -> list[dict]:
    """Chunks of one document with metadata {doc_id, title, url, chunk_index}."""
    return [
        {
            "id": f"{doc['doc_id']}#{i}",
            "text": text,
            "metadata": {
                "doc_id": doc["doc_id"],
                "title": doc["title"],
                "url": doc["url"],
                "chunk_index": i,
                "source": doc.get("source", ""),
            },
        }
        for i, text in enumerate(chunk_text(tok, doc["title"], body))
    ]
