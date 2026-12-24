"""Local hybrid retrieval with persistent SQLite embeddings and TF-IDF."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple
import numpy as np
import requests
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from local_notebook.models import Chunk
from local_notebook.local.learning import RetrievalContext
from local_notebook import config as app_config
from local_notebook.config import (
    EMBED_BATCH_SIZE,
    HYBRID_DENSE_WEIGHT,
    HYBRID_SPARSE_WEIGHT,
    MIN_DENSE_MATCH,
    OLLAMA_EMBED_TIMEOUT,
)

if TYPE_CHECKING:
    from local_notebook.local.storage import LocalStorage


class VectorStore:
    def __init__(self, storage: Optional[LocalStorage] = None):
        self.storage = storage
        self._sparse_cache: Dict[str, Tuple[Tuple[str, ...], TfidfVectorizer, object]] = {}
        self._dense_vectors: Dict[Tuple[str, str], np.ndarray] = {}
        self._dense_available: Optional[bool] = None

    def retrieve(self, query: str, chunks: List[Chunk], top_k: int = 5,
                 context: Optional[RetrievalContext] = None) -> List[Tuple[Chunk, float]]:
        """Retrieves chunks with calibrated local hybrid dense/sparse scoring."""
        if not chunks or not query.strip():
            return []

        notebook_id = chunks[0].notebook_id
        chunk_key = tuple(f"{c.id}:{c.text}" for c in chunks)
        sparse_scores = self._sparse_scores(notebook_id, query, chunks, chunk_key)
        dense_scores = self._dense_scores(notebook_id, query, chunks)

        sparse_clamped = np.clip(sparse_scores, 0.0, 1.0)
        if dense_scores is None:
            scores = sparse_clamped
            ranked_indices = np.argsort(scores)[::-1][:top_k]
            return [
                (chunks[idx], float(scores[idx]))
                for idx in ranked_indices
                if scores[idx] > 0.01
            ]

        dense_clamped = np.clip(dense_scores, 0.0, 1.0)
        if float(np.max(sparse_clamped)) <= 0.01 and float(np.max(dense_clamped)) < MIN_DENSE_MATCH:
            return []

        dense_weight, sparse_weight = HYBRID_DENSE_WEIGHT, HYBRID_SPARSE_WEIGHT
        if context is not None and self.storage is not None:
            enabled, counts = self.storage.learning_counts(notebook_id, context.category)
            if enabled:
                dense_weight, sparse_weight = context.select(counts)
        scores = sparse_weight * sparse_clamped + dense_weight * dense_clamped
        ranked_indices = np.argsort(scores)[::-1]
        results: List[Tuple[Chunk, float]] = []
        for idx in ranked_indices:
            if len(results) >= top_k:
                break
            if scores[idx] > 0.01 and (sparse_clamped[idx] > 0.01 or dense_clamped[idx] >= MIN_DENSE_MATCH):
                results.append((chunks[idx], float(scores[idx])))
        return results

    def index_chunks(
        self,
        chunks: List[Chunk],
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> int:
        """Computes and persists embeddings for any unindexed chunks."""
        if not chunks:
            return 0
        self._dense_available = None
        notebook_id = chunks[0].notebook_id
        _, newly_indexed = self._ensure_chunk_embeddings(
            notebook_id, chunks, on_progress=on_progress
        )
        return newly_indexed

    def _sparse_scores(
        self,
        notebook_id: str,
        query: str,
        chunks: List[Chunk],
        chunk_key: Tuple[str, ...],
    ) -> np.ndarray:
        try:
            cached = self._sparse_cache.get(notebook_id)
            if not cached or cached[0] != chunk_key:
                vectorizer = TfidfVectorizer(
                    stop_words="english",
                    ngram_range=(1, 2),
                    sublinear_tf=True,
                )
                matrix = vectorizer.fit_transform([c.text for c in chunks])
                self._sparse_cache[notebook_id] = (chunk_key, vectorizer, matrix)
            _, vectorizer, tfidf_matrix = self._sparse_cache[notebook_id]
            query_vec = vectorizer.transform([query])
            return cosine_similarity(query_vec, tfidf_matrix).flatten()
        except ValueError:
            return np.zeros(len(chunks), dtype=float)

    def _ensure_chunk_embeddings(
        self,
        notebook_id: str,
        chunks: List[Chunk],
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Tuple[Optional[np.ndarray], int]:
        """Loads persisted embeddings and embeds only missing chunks in batches."""
        model = app_config.get_embedding_model()

        if self.storage is not None:
            persisted = self.storage.get_embeddings_for_notebook(notebook_id, model)
            for cid, vec in persisted.items():
                self._dense_vectors[(cid, model)] = vec

        missing = [c for c in chunks if (c.id, model) not in self._dense_vectors]
        newly_indexed = 0
        if missing:
            if self._dense_available is False:
                return None, 0
            embeddings = self._embed_batched(
                [c.text for c in missing],
                on_progress=on_progress,
                model=model,
            )
            if embeddings is None:
                self._dense_available = False
                return None, 0

            self._dense_available = True
            to_persist: List[Tuple[str, str, str, np.ndarray]] = []
            for chunk, vec in zip(missing, embeddings):
                self._dense_vectors[(chunk.id, model)] = vec
                to_persist.append((chunk.id, chunk.notebook_id, model, vec))
            if self.storage is not None and to_persist:
                self.storage.save_embeddings(to_persist)
            newly_indexed = len(missing)

        matrix = np.vstack([self._dense_vectors[(c.id, model)] for c in chunks])
        return matrix, newly_indexed

    def _dense_scores(
        self,
        notebook_id: str,
        query: str,
        chunks: List[Chunk],
    ) -> Optional[np.ndarray]:
        """Returns Ollama cosine scores, or None when embeddings are unavailable."""
        corpus_matrix, _ = self._ensure_chunk_embeddings(notebook_id, chunks)
        if corpus_matrix is None:
            return None

        query_embedding = self._embed([query])
        if query_embedding is None:
            return None

        return cosine_similarity(query_embedding, corpus_matrix).flatten()

    def _embed_batched(
        self,
        texts: List[str],
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
        model: Optional[str] = None,
    ) -> Optional[np.ndarray]:
        model = model or app_config.get_embedding_model()
        if not texts:
            return None
        batch_size = max(1, EMBED_BATCH_SIZE)
        total = len(texts)
        total_batches = (total + batch_size - 1) // batch_size
        batches: List[np.ndarray] = []
        for batch_idx, start in enumerate(range(0, total, batch_size), start=1):
            batch_texts = texts[start:start + batch_size]
            if on_progress is not None:
                on_progress({
                    "stage": "embedding",
                    "done": start,
                    "total": total,
                    "batch": batch_idx,
                    "batches": total_batches,
                    "model": model,
                    "detail": f"Embedding batch {batch_idx}/{total_batches} ({start}/{total} chunks) with {model}...",
                })
            batch_vecs = self._embed(batch_texts)
            if batch_vecs is None:
                return None
            batches.append(batch_vecs)
            if on_progress is not None:
                done = min(total, start + len(batch_texts))
                on_progress({
                    "stage": "embedding",
                    "done": done,
                    "total": total,
                    "batch": batch_idx,
                    "batches": total_batches,
                    "model": model,
                    "detail": f"Embedded {done}/{total} chunks with {model}",
                })
        return np.vstack(batches)

    def _embed(self, texts: List[str], model: Optional[str] = None) -> Optional[np.ndarray]:
        embed_model = model or app_config.get_embedding_model()
        try:
            response = requests.post(
                f"{app_config.get_ollama_base_url()}/api/embed",
                json={"model": embed_model, "input": texts},
                timeout=OLLAMA_EMBED_TIMEOUT,
            )
        except requests.exceptions.RequestException:
            return None

        if response.status_code != 200:
            return None

        try:
            embeddings = response.json().get("embeddings")
            matrix = np.asarray(embeddings, dtype=float)
        except (TypeError, ValueError):
            return None

        if matrix.ndim != 2 or matrix.shape[0] != len(texts):
            return None
        return matrix
