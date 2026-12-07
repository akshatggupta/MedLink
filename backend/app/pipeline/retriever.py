"""Stage 3 — retrieval over the knowledge base (§III-D, P3.6–P3.7).

ChromaDB persistent collection ``medlink_kb`` (cosine space), built by ``ml/src/build_kb.py``
from MedlinePlus Health Topics. Chroma returns cosine *distance*; similarity = 1 − distance.
If the best similarity is below ``min_sim`` (RAG_MIN_SIM, 0.40) the hits are marked
insufficient and the orchestrator answers with ``safety_text.INSUFFICIENT_EVIDENCE`` without
calling the LLM.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from app.pipeline.contracts import Hits, Source

log = logging.getLogger(__name__)

COLLECTION = "medlink_kb"
RAG_MIN_SIM = 0.40
# How many candidates to pull before de-duplicating by topic.
_CANDIDATES_PER_RESULT = 4


def stage3_query(complaint: str, disease_names: Sequence[str]) -> str:
    """q′ = q followed by the names of the diseases in D_k (Fig. 3, stage 3)."""
    q = complaint.strip()
    names = ", ".join(n.strip() for n in disease_names if n and n.strip())
    return f"{q} {names}".strip() if names else q


def _empty() -> Hits:
    return Hits(passages=[], sources=[], best=0.0, sufficient=False)


class ChromaRetriever:
    """contracts.Retriever over a persistent Chroma collection.

    ``embedder`` is anything with ``encode(list[str]) -> (n, 384) array`` (the shared
    ``app.pipeline.embedding.Embedder``); queries are embedded here, so the collection's own
    embedding function is never used.
    """

    def __init__(
        self,
        chroma_dir: Path,
        embedder: Any,
        min_sim: float = RAG_MIN_SIM,
        collection: str = COLLECTION,
    ) -> None:
        self.chroma_dir = Path(chroma_dir)
        self.embedder = embedder
        self.min_sim = min_sim
        self.collection_name = collection
        self._col = None

    def _collection(self):
        if self._col is not None:
            return self._col
        if not self.chroma_dir.is_dir():  # do not let PersistentClient create an empty dir
            log.warning("chroma dir %s missing; retrieval disabled", self.chroma_dir)
            return None
        try:
            import chromadb

            client = chromadb.PersistentClient(path=str(self.chroma_dir))
            self._col = client.get_collection(self.collection_name)
        except Exception as exc:  # noqa: BLE001 — missing collection, corrupt dir: never raise
            log.warning("chroma collection %r unavailable: %s", self.collection_name, exc)
            return None
        return self._col

    def search(self, text: str, m: int = 3) -> Hits:
        if not text or not text.strip() or m <= 0:
            return _empty()
        col = self._collection()
        if col is None:
            return _empty()
        try:
            count = col.count()
            if count == 0:
                return _empty()
            q = self.embedder.encode([text])[0].tolist()
            res = col.query(
                query_embeddings=[q],
                n_results=min(count, m * _CANDIDATES_PER_RESULT),
                include=["documents", "metadatas", "distances"],
            )
        except Exception as exc:  # noqa: BLE001 — retrieval must degrade, not crash
            log.warning("chroma query failed: %s", exc)
            return _empty()
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        rows = [(d, md or {}, 1.0 - float(dist)) for d, md, dist in zip(docs, metas, dists)]
        if not rows:
            return _empty()
        rows.sort(key=lambda r: r[2], reverse=True)
        best = rows[0][2]
        chosen = _dedupe_by_topic(rows, m, key=lambda r: r[1].get("doc_id") or r[1].get("url"))
        return Hits(
            passages=[d for d, _, _ in chosen],
            sources=[
                Source(title=str(md.get("title", "")), url=str(md.get("url", "")), similarity=s)
                for _, md, s in chosen
            ],
            best=best,
            sufficient=best >= self.min_sim,
        )


def _dedupe_by_topic(rows: list, m: int, key: Callable) -> list:
    """Keep the best chunk per topic, but only if that still leaves m results."""
    seen: set = set()
    unique = []
    for r in rows:
        k = key(r)
        if k in seen:
            continue
        seen.add(k)
        unique.append(r)
    return unique[:m] if len(unique) >= m else rows[:m]
