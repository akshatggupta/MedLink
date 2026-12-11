"""P3.2–P3.5 — build the RAG knowledge base (§III-D) in one command.

    python ml/src/build_kb.py            # parse -> chunk -> embed -> Chroma -> reports

Steps
  1. Verify the MedlinePlus Health Topics zip against ml/data/tables/medlineplus_manifest.json
     (``--fetch`` downloads the newest one first via kb_fetch.py).
  2. Parse English topics -> ml/data/processed/kb_docs.jsonl.
  3. Chunk at 256 MiniLM word-pieces with 32 overlap (see kb_chunk.py for how tokens are
     counted) -> ml/artifacts/kb_chunks.jsonl.
  4. Embed with the shared all-MiniLM-L6-v2 embedder (384-d, L2-normalised, batches of <= 64)
     into the persistent Chroma collection ``medlink_kb`` (cosine space) at ml/artifacts/chroma.
  5. Chunk lengths in BioMedLM tokens (tokenizer files only, never the weights) and the build
     settings -> ml/reports/kb_summary.json.
  6. Coverage: best similarity per disease name (773) -> ml/reports/kb_coverage.json. If fewer
     than 70 % reach 0.40, MedQuAD (CC BY 4.0 subsets only) is added as a second source and
     coverage is measured again (``--no-medquad`` disables this). The 0.40 cut-off never moves.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.pipeline.embedding import DIM, MODEL_NAME, get_embedder
from app.pipeline.retriever import COLLECTION, RAG_MIN_SIM
from kb_chunk import CHUNK_TOKENS, OVERLAP_TOKENS, chunk_doc, minilm_tokenizer, n_tokens
from kb_fetch import DEFAULT_MANIFEST, fetch, sha256_file
from kb_parse import doc_body, parse_topics_zip

BIOMEDLM_REPO = "stanford-crfm/BioMedLM"
BIOMEDLM_TOKENIZER_FILES = ("vocab.json", "merges.txt", "tokenizer_config.json")
COVERAGE_TARGET = 0.70
BATCH = 64


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def open_collection(chroma_dir: Path, name: str = COLLECTION, reset: bool = True):
    """Persistent client + a fresh cosine-space collection (no embedding function attached)."""
    import chromadb

    if reset and chroma_dir.exists():
        shutil.rmtree(chroma_dir)
    chroma_dir.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(chroma_dir))
    col = client.get_or_create_collection(
        name, metadata={"hnsw:space": "cosine"}, embedding_function=None
    )
    return client, col


def index_chunks(col, chunks: list[dict], embedder, batch: int = BATCH) -> None:
    for i in range(0, len(chunks), batch):
        part = chunks[i : i + batch]
        emb = embedder.encode([c["text"] for c in part], batch_size=batch)
        col.add(
            ids=[c["id"] for c in part],
            documents=[c["text"] for c in part],
            metadatas=[c["metadata"] for c in part],
            embeddings=emb.tolist(),
        )
        if (i // batch) % 20 == 0:
            print(f"  indexed {i + len(part)}/{len(chunks)}", flush=True)


def biomedlm_token_stats(texts: list[str]) -> dict:
    """Distribution of chunk lengths in BioMedLM (GPT-2 BPE) tokens; tokenizer files only."""
    from huggingface_hub import hf_hub_download
    from tokenizers import Tokenizer
    from tokenizers.models import BPE
    from tokenizers.pre_tokenizers import ByteLevel

    paths = {f: hf_hub_download(BIOMEDLM_REPO, f) for f in BIOMEDLM_TOKENIZER_FILES}
    tok = Tokenizer(BPE.from_file(paths["vocab.json"], paths["merges.txt"]))
    tok.pre_tokenizer = ByteLevel(add_prefix_space=False)
    lens = np.array([len(tok.encode(t).ids) for t in texts])
    return _dist(lens) | {
        "tokenizer": f"{BIOMEDLM_REPO} (vocab.json + merges.txt only)"
    }


def _dist(lens: np.ndarray) -> dict:
    return {
        "min": int(lens.min()),
        "median": float(np.median(lens)),
        "mean": round(float(lens.mean()), 1),
        "p95": float(np.percentile(lens, 95)),
        "max": int(lens.max()),
    }


def coverage(col, embedder, diseases: list[str], min_sim: float = RAG_MIN_SIM) -> dict:
    best: list[tuple[str, float, str]] = []
    for i in range(0, len(diseases), BATCH):
        names = diseases[i : i + BATCH]
        q = embedder.encode(names, batch_size=BATCH).tolist()
        res = col.query(
            query_embeddings=q, n_results=1, include=["metadatas", "distances"]
        )
        for name, md, dist in zip(names, res["metadatas"], res["distances"]):
            best.append((name, 1.0 - float(dist[0]), md[0].get("title", "")))
    sims = np.array([b[1] for b in best])
    n_ok = int((sims >= min_sim).sum())
    return {
        "n_diseases": len(diseases),
        "min_sim": min_sim,
        "n_covered": n_ok,
        "coverage": round(n_ok / len(diseases), 4),
        "best_similarity": _dist(sims)
        | {"min": round(float(sims.min()), 4), "max": round(float(sims.max()), 4)},
        "per_disease": [
            {"disease": n, "best": round(s, 4), "top_title": t} for n, s, t in best
        ],
    }


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument(
        "--fetch", action="store_true", help="download the newest XML zip first"
    )
    ap.add_argument("--chroma", type=Path, default=REPO / "ml/artifacts/chroma")
    ap.add_argument(
        "--docs-out", type=Path, default=REPO / "ml/data/processed/kb_docs.jsonl"
    )
    ap.add_argument(
        "--chunks-out", type=Path, default=REPO / "ml/artifacts/kb_chunks.jsonl"
    )
    ap.add_argument("--summary", type=Path, default=REPO / "ml/reports/kb_summary.json")
    ap.add_argument(
        "--coverage", type=Path, default=REPO / "ml/reports/kb_coverage.json"
    )
    ap.add_argument(
        "--diseases", type=Path, default=REPO / "ml/artifacts/diseases.json"
    )
    ap.add_argument("--no-medquad", action="store_true", help="never add MedQuAD")
    ap.add_argument(
        "--force-medquad",
        action="store_true",
        help="add MedQuAD even if coverage is enough",
    )
    args = ap.parse_args()
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    t0 = time.time()

    if args.fetch:
        fetch(manifest=args.manifest)
    man = json.loads(args.manifest.read_text(encoding="utf-8"))
    zip_path = REPO / man["local_path"]
    sha = sha256_file(zip_path)
    if sha != man["sha256"]:
        sys.exit(f"SHA-256 mismatch for {zip_path}: {sha} != manifest {man['sha256']}")

    docs = parse_topics_zip(zip_path)
    print(f"parsed {len(docs)} English health topics", flush=True)
    tok = minilm_tokenizer()
    chunks = [c for d in docs for c in chunk_doc(tok, d, doc_body(d))]
    print(f"{len(chunks)} chunks", flush=True)

    embedder = get_embedder()
    _, col = open_collection(args.chroma)
    index_chunks(col, chunks, embedder)
    diseases = json.loads(args.diseases.read_text(encoding="utf-8"))
    cov_before = coverage(col, embedder, diseases)
    print(f"coverage (MedlinePlus only): {cov_before['coverage']:.2%}", flush=True)

    sources = [
        {
            "name": "MedlinePlus Health Topics",
            "file": man["file"],
            "sha256": man["sha256"],
            "file_date": man["file_date"],
            "n_topics": len(docs),
            "n_chunks": len(chunks),
            "attribution": man["attribution"],
        }
    ]
    all_docs, all_chunks, cov_after = list(docs), list(chunks), None
    if not args.no_medquad and (
        args.force_medquad or cov_before["coverage"] < COVERAGE_TARGET
    ):
        from kb_medquad import load_medquad

        mq_docs, mq_info = load_medquad()
        mq_chunks = [c for d in mq_docs for c in chunk_doc(tok, d, doc_body(d))]
        print(f"MedQuAD: {len(mq_docs)} docs, {len(mq_chunks)} chunks", flush=True)
        index_chunks(col, mq_chunks, embedder)
        cov_after = coverage(col, embedder, diseases)
        print(f"coverage (with MedQuAD): {cov_after['coverage']:.2%}", flush=True)
        sources.append(mq_info | {"n_docs": len(mq_docs), "n_chunks": len(mq_chunks)})
        all_docs += mq_docs
        all_chunks += mq_chunks

    write_jsonl(args.docs_out, all_docs)
    write_jsonl(args.chunks_out, all_chunks)
    texts = [c["text"] for c in all_chunks]
    minilm_lens = np.array([n_tokens(tok, t) for t in texts])
    summary = {
        "collection": COLLECTION,
        "chroma_dir": str(args.chroma.relative_to(REPO))
        if args.chroma.is_relative_to(REPO)
        else str(args.chroma),
        "distance": "cosine (similarity = 1 - distance)",
        "sources": sources,
        "n_topics": len(docs),
        "n_docs_total": len(all_docs),
        "n_chunks": col.count(),
        "chunk_size": CHUNK_TOKENS,
        "chunk_overlap": OVERLAP_TOKENS,
        "chunk_token_counting": (
            "MiniLM word-pieces incl. [CLS]/[SEP] and the title prefix; a chunk is the exact "
            "embedder input and is <= 256 so it is never truncated; edges snapped to whole words"
        ),
        "chunk_minilm_tokens": _dist(minilm_lens),
        "chunk_biomedlm_tokens": biomedlm_token_stats(texts),
        "embedding_model": MODEL_NAME,
        "embedding_backend": embedder.backend,
        "dim": DIM,
        "rag_min_sim": RAG_MIN_SIM,
        "coverage_before": cov_before["coverage"],
        "coverage_after": cov_after["coverage"] if cov_after else None,
        "build_seconds": round(time.time() - t0, 1),
    }
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    cov_report = {
        "threshold": RAG_MIN_SIM,
        "target": COVERAGE_TARGET,
        "query": "each disease name from ml/artifacts/diseases.json, top-1 chunk",
        "before": cov_before | {"sources": ["MedlinePlus"]},
        "after": (cov_after | {"sources": [s["name"] for s in sources]})
        if cov_after
        else None,
    }
    args.coverage.write_text(json.dumps(cov_report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "sources"}, indent=2))


if __name__ == "__main__":
    main()
