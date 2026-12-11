"""Local sentence embeddings via fastembed (ONNX Runtime; small, CPU/ARM friendly). Optional dependency."""
from __future__ import annotations

import logging
import threading

import numpy as np

log = logging.getLogger(__name__)

_lock = threading.Lock()
_models: dict[str, object] = {}
_unavailable: set[str] = set()


def get_embedder(model_name: str):
    """Return a callable texts -> np.ndarray[n, d] (L2-normalised), or None if fastembed is unavailable."""
    if model_name in _unavailable:
        return None
    with _lock:
        if model_name not in _models:
            try:
                from fastembed import TextEmbedding  # noqa: PLC0415 - optional, heavy import

                _models[model_name] = TextEmbedding(model_name=model_name)
                log.info("Loaded embedding model %s", model_name)
            except Exception as exc:  # noqa: BLE001 - missing package, no network for first download, ...
                log.warning("Embeddings disabled (%s): %s", model_name, exc)
                _unavailable.add(model_name)
                return None
    model = _models[model_name]

    def embed(texts: list[str]) -> np.ndarray:
        vecs = np.array(list(model.embed(texts)), dtype=np.float32)  # type: ignore[attr-defined]
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        return vecs / np.clip(norms, 1e-9, None)

    return embed


def to_bytes(vec: np.ndarray) -> bytes:
    return vec.astype(np.float32).tobytes()


def from_bytes(data: bytes) -> np.ndarray:
    return np.frombuffer(data, dtype=np.float32)


def knn_vote(query: np.ndarray, matrix: np.ndarray, labels: list[int], k: int) -> tuple[int | None, float]:
    """Similarity-weighted vote among the k nearest labelled vectors. Returns (label, best_similarity_of_label)."""
    if matrix.size == 0:
        return None, 0.0
    sims = matrix @ query
    top = np.argsort(-sims)[:k]
    scores: dict[int, float] = {}
    best: dict[int, float] = {}
    for i in top:
        lbl = labels[int(i)]
        scores[lbl] = scores.get(lbl, 0.0) + float(sims[i])
        best[lbl] = max(best.get(lbl, 0.0), float(sims[i]))
    winner = max(scores, key=scores.get)  # type: ignore[arg-type]
    return winner, best[winner]
