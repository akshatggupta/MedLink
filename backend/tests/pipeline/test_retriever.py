"""Stage-3 retriever (P3.6, P3.7, P3.9).

Unit tests use a tiny temporary Chroma collection and a deterministic bag-of-words embedder.
Integration tests (``-m integration``) use the real index built by ``ml/src/build_kb.py``.
"""

from pathlib import Path

import numpy as np
import pytest

from app.pipeline.contracts import Hits
from app.pipeline.retriever import RAG_MIN_SIM, ChromaRetriever, stage3_query

REPO = Path(__file__).resolve().parents[3]
REAL_CHROMA = REPO / "ml/artifacts/chroma"

VOCAB = ["knee", "swelling", "joint", "fever", "cough", "lung", "skin", "rash", "python"]


class BagEmbedder:
    """encode(texts) -> L2-normalised keyword counts; orthogonal texts give similarity 0."""

    def encode(self, texts, batch_size: int = 64):
        out = np.zeros((len(texts), len(VOCAB)), dtype=np.float32)
        for i, t in enumerate(texts):
            words = t.lower().replace(",", " ").split()
            for j, v in enumerate(VOCAB):
                out[i, j] = sum(w.startswith(v) for w in words)
        n = np.linalg.norm(out, axis=1, keepdims=True)
        n[n == 0] = 1.0
        return out / n


def _make(tmp_path: Path, rows: list[tuple[str, str, int, str]], name: str = "medlink_kb") -> Path:
    import chromadb

    d = tmp_path / "chroma"
    client = chromadb.PersistentClient(path=str(d))
    col = client.get_or_create_collection(
        name, metadata={"hnsw:space": "cosine"}, embedding_function=None
    )
    if rows:
        emb = BagEmbedder().encode([r[3] for r in rows])
        col.add(
            ids=[f"{r[0]}#{r[2]}" for r in rows],
            documents=[r[3] for r in rows],
            metadatas=[
                {"doc_id": r[0], "title": r[1], "url": f"https://x/{r[0]}", "chunk_index": r[2]}
                for r in rows
            ],
            embeddings=emb.tolist(),
        )
    return d


ROWS = [
    ("knee", "Knee Injuries", 0, "knee swelling joint"),
    ("knee", "Knee Injuries", 1, "knee joint knee"),
    ("arth", "Arthritis", 0, "joint swelling"),
    ("flu", "Flu", 0, "fever cough"),
    ("pneu", "Pneumonia", 0, "cough lung fever"),
    ("rash", "Rashes", 0, "skin rash"),
]


def test_similarity_is_one_minus_distance_and_sufficient(tmp_path):
    r = ChromaRetriever(_make(tmp_path, ROWS), BagEmbedder())
    h = r.search("knee swelling joint", m=3)
    assert isinstance(h, Hits)
    assert h.best == pytest.approx(1.0, abs=1e-4)
    assert h.sufficient
    assert h.sources[0].title == "Knee Injuries"
    assert h.sources[0].similarity == pytest.approx(h.best)
    sims = [s.similarity for s in h.sources]
    assert sims == sorted(sims, reverse=True)
    assert len(h.passages) == len(h.sources) == 3


def test_below_cutoff_is_insufficient(tmp_path):
    r = ChromaRetriever(_make(tmp_path, ROWS), BagEmbedder())
    h = r.search("python", m=3)
    assert h.best < RAG_MIN_SIM
    assert not h.sufficient


def test_min_sim_is_configurable(tmp_path):
    # "knee fever": cos with "knee joint knee" = 2/sqrt(2*5) ~ 0.63
    d = _make(tmp_path, ROWS)
    assert ChromaRetriever(d, BagEmbedder(), min_sim=0.40).search("knee fever").sufficient
    assert not ChromaRetriever(d, BagEmbedder(), min_sim=0.99).search("knee fever").sufficient


def test_dedupe_same_topic_when_three_remain(tmp_path):
    r = ChromaRetriever(_make(tmp_path, ROWS), BagEmbedder())
    h = r.search("knee joint", m=3)
    urls = [s.url for s in h.sources]
    assert len(urls) == 3 and len(set(urls)) == 3  # second "knee" chunk dropped


def test_no_dedupe_when_fewer_than_three_topics(tmp_path):
    rows = [r for r in ROWS if r[0] in ("knee", "arth")]  # 3 chunks, 2 topics
    r = ChromaRetriever(_make(tmp_path, rows), BagEmbedder())
    h = r.search("knee joint", m=3)
    assert len(h.passages) == 3
    assert [s.url for s in h.sources].count("https://x/knee") == 2


def test_m_limits_results(tmp_path):
    r = ChromaRetriever(_make(tmp_path, ROWS), BagEmbedder())
    assert len(r.search("fever cough", m=1).passages) == 1


def test_empty_collection_returns_insufficient(tmp_path):
    h = ChromaRetriever(_make(tmp_path, []), BagEmbedder()).search("knee")
    assert h == Hits([], [], 0.0, False)


def test_missing_collection_returns_insufficient(tmp_path):
    d = _make(tmp_path, ROWS, name="other")
    h = ChromaRetriever(d, BagEmbedder()).search("knee")
    assert h == Hits([], [], 0.0, False)


def test_missing_dir_returns_insufficient_and_creates_nothing(tmp_path):
    d = tmp_path / "nope"
    h = ChromaRetriever(d, BagEmbedder()).search("knee")
    assert h == Hits([], [], 0.0, False)
    assert not d.exists()


def test_blank_query(tmp_path):
    assert ChromaRetriever(_make(tmp_path, ROWS), BagEmbedder()).search("  ") == Hits(
        [], [], 0.0, False
    )


def test_stage3_query():
    assert stage3_query(" my knee hurts ", ["gout", "bursitis"]) == "my knee hurts gout, bursitis"
    assert stage3_query("my knee hurts", []) == "my knee hurts"


# ---------- real index (python -m pytest -m integration) ----------
def _real():
    if not (REAL_CHROMA / "chroma.sqlite3").exists():
        pytest.skip("real index not built (python ml/src/build_kb.py)")
    from app.pipeline.embedding import get_embedder

    return ChromaRetriever(REAL_CHROMA, get_embedder())


@pytest.mark.integration
def test_real_knee_is_sufficient():
    h = _real().search("My knee is swollen", m=3)
    print(f"\n'My knee is swollen' best={h.best:.4f} top={[s.title for s in h.sources]}")
    assert h.sufficient and h.best >= RAG_MIN_SIM
    assert len(h.passages) == 3


@pytest.mark.integration
@pytest.mark.parametrize("text", ["How do I learn Python?", "Draw me a heart-shaped box"])
def test_real_off_topic_is_insufficient(text):
    h = _real().search(text, m=3)
    print(f"\n{text!r} best={h.best:.4f} top={[s.title for s in h.sources]}")
    assert h.best < RAG_MIN_SIM
    assert not h.sufficient
