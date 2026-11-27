"""LlamaIndex-compatible node adapter for the local grounded retriever."""
from __future__ import annotations

from typing import List, Tuple

from local_notebook.models import Chunk
from local_notebook.local.vector_store import VectorStore

try:
    from llama_index.core.schema import NodeWithScore, QueryBundle, TextNode
except ImportError:  # Keep the local engine usable without optional RAG dependencies.
    NodeWithScore = None
    QueryBundle = None
    TextNode = None


class LlamaIndexRetriever:
    """Uses LlamaIndex nodes while keeping retrieval local and deterministic.

    The vector ranking remains the project's existing TF-IDF implementation.
    LlamaIndex supplies the interoperable node/query shape, which allows a
    future embedding or vector-store adapter without changing RAG citations.
    """

    def __init__(self, vector_store: VectorStore) -> None:
        self.vector_store = vector_store
        self.available = NodeWithScore is not None

    def retrieve_nodes(
        self,
        query: str,
        chunks: List[Chunk],
        top_k: int = 5,
    ) -> List["NodeWithScore"]:
        """Retrieves ranked LlamaIndex NodeWithScore objects for top-k chunks."""
        if not self.available or not query.strip():
            return []

        query_bundle = QueryBundle(query_str=query)
        ranked = self.vector_store.retrieve(query_bundle.query_str, chunks, top_k=top_k)
        return [
            NodeWithScore(
                node=TextNode(
                    id_=chunk.id,
                    text=chunk.text,
                    metadata={
                        "chunk_id": chunk.id,
                        "source_id": chunk.source_id,
                        "notebook_id": chunk.notebook_id,
                        "page_number": chunk.page_number,
                    },
                ),
                score=score,
            )
            for chunk, score in ranked
        ]

    def retrieve(
        self,
        query: str,
        chunks: List[Chunk],
        top_k: int = 5,
    ) -> List[Tuple[Chunk, float]]:
        if not query.strip():
            return []
        if not self.available:
            return self.vector_store.retrieve(query, chunks, top_k=top_k)

        chunks_by_id = {chunk.id: chunk for chunk in chunks}
        node_results = self.retrieve_nodes(query, chunks, top_k=top_k)
        return [
            (
                chunks_by_id[result.node.metadata["chunk_id"]],
                result.score or 0.0,
            )
            for result in node_results
        ]
