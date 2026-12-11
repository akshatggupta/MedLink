"""Sentence embedding E(.) used by Eq. 1 (matcher) and retrieval (§III-D).

all-MiniLM-L6-v2, 384-d, L2-normalised. Two interchangeable back ends:
  - "onnx" (default, used by the API): ChromaDB's bundled ONNX build — no PyTorch needed.
  - "st": sentence-transformers (used in ml/ tooling when PyTorch is available).
tests/pipeline/test_embedding.py asserts the two agree (cosine >= 0.99), because τ = 0.70 in
Eq. 1 depends on the embedding being the same one the paper names.
"""

from __future__ import annotations

import os
from functools import lru_cache

import numpy as np

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
DIM = 384


class Embedder:
    """encode(texts) -> float32 array (n, 384), each row L2-normalised."""

    def __init__(self, backend: str = "onnx") -> None:
        self.backend = backend
        if backend == "onnx":
            from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2

            self._fn = ONNXMiniLM_L6_V2()
        elif backend == "st":
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(MODEL_NAME, device="cpu")
        else:
            raise ValueError(f"unknown embedder backend {backend!r}")

    def encode(self, texts: list[str], batch_size: int = 64) -> np.ndarray:
        if not texts:
            return np.zeros((0, DIM), dtype=np.float32)
        if self.backend == "onnx":
            out = []
            for i in range(0, len(texts), batch_size):
                out.extend(self._fn(list(texts[i : i + batch_size])))
            arr = np.asarray(out, dtype=np.float32)
        else:
            arr = self._model.encode(
                list(texts), batch_size=batch_size, convert_to_numpy=True,
                normalize_embeddings=False, show_progress_bar=False,
            ).astype(np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return arr / norms

    # ChromaDB embedding-function compatibility, so a collection can use the same E(.)
    def __call__(self, input: list[str]) -> list[list[float]]:  # noqa: A002 (Chroma's name)
        return self.encode(list(input)).tolist()


@lru_cache(maxsize=2)
def get_embedder(backend: str | None = None) -> Embedder:
    """Process-wide singleton. Backend from arg, else env EMBEDDER_BACKEND, else 'onnx'."""
    return Embedder(backend or os.environ.get("EMBEDDER_BACKEND", "onnx"))
