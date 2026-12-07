import numpy as np
import pytest

from app.pipeline.embedding import DIM, get_embedder

TEXTS = ["my head hurts", "headache", "sharp chest pain", "I can't breathe properly", "fever"]


def test_onnx_shape_and_norm():
    e = get_embedder("onnx").encode(TEXTS)
    assert e.shape == (len(TEXTS), DIM) and e.dtype == np.float32
    assert np.allclose(np.linalg.norm(e, axis=1), 1.0, atol=1e-5)


def test_empty_input():
    assert get_embedder("onnx").encode([]).shape == (0, DIM)


@pytest.mark.integration
def test_onnx_matches_sentence_transformers():
    a = get_embedder("onnx").encode(TEXTS)
    b = get_embedder("st").encode(TEXTS)
    assert np.all(np.sum(a * b, axis=1) >= 0.99)
