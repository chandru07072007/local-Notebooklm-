"""Grounded RAG Engine with strict inline citation tokens."""
import re
import os
import requests
from typing import List, Tuple, Dict
from local_notebook.models import Chunk, Citation, Answer, Source
from local_notebook.local.vector_store import VectorStore
from local_notebook.config import OLLAMA_BASE_URL, DEFAULT_LOCAL_MODEL, GEMINI_API_KEY, OPENAI_API_KEY


class GroundedRAG:
    def __init__(self, vector_store: VectorStore = None):
        self.vector_store = vector_store or VectorStore()

    def generate_answer(
        self,
        query: str,
        notebook_id: str,
        sources: List[Source],
        chunks: List[Chunk],
        top_k: int = 4
    ) -> Answer:
        """Runs vector search and generates a grounded response with citations [1], [2]."""
        if not chunks:
            return Answer(
                content="This notebook does not have any sources or content yet. Please add a source first.",
                citations=[],
                backend="local",
                notebook_id=notebook_id
            )

        source_map: Dict[str, Source] = {s.id: s for s in sources}
        retrieved: List[Tuple[Chunk, float]] = self.vector_store.retrieve(query, chunks, top_k=top_k)

        # Build context blocks
        context_blocks = []
        citation_reference_map: Dict[int, Tuple[Chunk, Source]] = {}

        for i, (chunk, _) in enumerate(retrieved, start=1):
            src = source_map.get(chunk.source_id)
            title = src.title if src else "Document"
            page_info = f", Page {chunk.page_number}" if chunk.page_number else ""
            context_blocks.append(f"[{i}] Source: \"{title}\"{page_info}\n{chunk.text}")
            citation_reference_map[i] = (chunk, src)

        context_str = "\n\n".join(context_blocks)

        system_prompt = (
            "You are a strict, grounded research assistant in the style of Google NotebookLM. "
            "Your task is to answer the user question based SOLELY on the provided sources below. "
            "Rules:\n"
            "1. Rely ONLY on the facts directly mentioned in the sources.\n"
            "2. Whenever you state a fact, immediately cite its source number using brackets, e.g. [1] or [1][2].\n"
            "3. If the answer cannot be found in the sources, clearly say that the provided documents do not contain this information."
        )

        user_prompt = f"Sources:\n{context_str}\n\nQuestion: {query}\n\nAnswer:"

        raw_answer = self._call_llm(system_prompt, user_prompt)
        
        # If LLM is not configured, generate a local extractive answer
        if not raw_answer:
            raw_answer = self._extractive_fallback(query, retrieved, source_map)

        # Extract citations from answer
        citations = self._extract_citations(raw_answer, citation_reference_map)

        return Answer(
            content=raw_answer,
            citations=citations,
            backend="local",
            notebook_id=notebook_id
        )

    def _call_llm(self, system_prompt: str, user_prompt: str) -> str:
        """Attempts to call Ollama, then Gemini/OpenAI API if available."""
        # 1. Try Ollama (local)
        try:
            resp = requests.post(
                f"{OLLAMA_BASE_URL}/api/generate",
                json={
                    "model": DEFAULT_LOCAL_MODEL,
                    "prompt": f"{system_prompt}\n\n{user_prompt}",
                    "stream": False
                },
                timeout=10
            )
            if resp.status_code == 200:
                data = resp.json()
                return data.get("response", "").strip()
        except Exception:
            pass

        # 2. Try Gemini API if key is set
        gemini_key = GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")
        if gemini_key:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={gemini_key}"
                payload = {
                    "contents": [{
                        "parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]
                    }]
                }
                resp = requests.post(url, json=payload, timeout=15)
                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates", [])
                    if candidates:
                        return candidates[0]["content"]["parts"][0]["text"].strip()
            except Exception:
                pass

        # 3. Try OpenAI API if key is set
        openai_key = OPENAI_API_KEY or os.getenv("OPENAI_API_KEY")
        if openai_key:
            try:
                resp = requests.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {openai_key}"},
                    json={
                        "model": "gpt-4o-mini",
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt}
                        ]
                    },
                    timeout=15
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return data["choices"][0]["message"]["content"].strip()
            except Exception:
                pass

        return ""

    def _extractive_fallback(
        self,
        query: str,
        retrieved: List[Tuple[Chunk, float]],
        source_map: Dict[str, Source]
    ) -> str:
        """Deterministic extractive grounded summarizer when no LLM server is running."""
        if not retrieved:
            return "No relevant information found in the notebook sources."

        paragraphs = []
        for i, (chunk, _) in enumerate(retrieved, start=1):
            src = source_map.get(chunk.source_id)
            title = src.title if src else "Source"
            # Take the first 2-3 most relevant sentences from chunk
            sentences = [s.strip() for s in re.split(r"(?<=[.!?]) +", chunk.text) if s.strip()]
            summary_sentences = sentences[:2]
            if summary_sentences:
                paragraphs.append(f"{' '.join(summary_sentences)} [{i}]")

        return (
            f"Based on the notebook sources regarding \"{query}\":\n\n" +
            "\n\n".join(paragraphs)
        )

    def _extract_citations(
        self,
        text: str,
        citation_reference_map: Dict[int, Tuple[Chunk, Source]]
    ) -> List[Citation]:
        """Extracts [1], [2] tokens and maps them to concrete citation metadata."""
        found_tokens = sorted(list(set(int(m) for m in re.findall(r"\[(\d+)\]", text))))
        citations: List[Citation] = []

        for num in found_tokens:
            if num in citation_reference_map:
                chunk, src = citation_reference_map[num]
                snippet = chunk.text[:200] + "..." if len(chunk.text) > 200 else chunk.text
                citations.append(Citation(
                    number=num,
                    source_id=chunk.source_id,
                    source_title=src.title if src else "Source",
                    snippet=snippet,
                    page_number=chunk.page_number
                ))

        return citations
