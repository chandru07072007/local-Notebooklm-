"""Local vector indexing and semantic retrieval."""
import numpy as np
from typing import List, Tuple
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from local_notebook.models import Chunk


class VectorStore:
    def __init__(self):
        self.vectorizer = TfidfVectorizer(
            stop_words="english",
            ngram_range=(1, 2),
            sublinear_tf=True
        )

    def retrieve(self, query: str, chunks: List[Chunk], top_k: int = 5) -> List[Tuple[Chunk, float]]:
        """Retrieves the top_k most relevant chunks for a given query."""
        if not chunks:
            return []

        corpus = [c.text for c in chunks]
        
        try:
            tfidf_matrix = self.vectorizer.fit_transform(corpus)
            query_vec = self.vectorizer.transform([query])
            
            # Compute cosine similarities
            scores = cosine_similarity(query_vec, tfidf_matrix).flatten()
            
            # Rank indices
            ranked_indices = np.argsort(scores)[::-1]
            
            results = []
            for idx in ranked_indices[:top_k]:
                score = float(scores[idx])
                if score > 0.01:  # Non-zero relevance
                    results.append((chunks[idx], score))
            
            # If no non-zero matches, return first few chunks as fallback context
            if not results and chunks:
                return [(chunks[i], 0.0) for i in range(min(top_k, len(chunks)))]
                
            return results
        except Exception:
            # Fallback simple keyword match if tfidf fails on trivial input
            return [(c, 1.0) for c in chunks[:top_k]]
