"""Grounded RAG Engine with strict inline citation tokens and multi-turn support."""
import json
import re
import os
import requests
from typing import Any, Callable, Dict, List, Optional, Tuple
from local_notebook.models import Chunk, Citation, Answer, Source, ChatTurn
from local_notebook.local.vector_store import VectorStore
from local_notebook.local.learning import RetrievalContext, classify
from local_notebook.local.llama_retriever import LlamaIndexRetriever
from local_notebook import config as app_config
from local_notebook.config import (
    OLLAMA_TIMEOUT,
    GEMINI_API_KEY,
    OPENAI_API_KEY,
    LOCAL_ONLY,
)


class GroundedRAG:
    _MAX_HISTORY_TURNS = 6

    def __init__(self, vector_store: VectorStore = None):
        self.vector_store = vector_store or VectorStore()
        self.retriever = LlamaIndexRetriever(self.vector_store)

    @staticmethod
    def _emit(on_event: Optional[Callable[[Dict[str, Any]], None]], event: Dict[str, Any]) -> None:
        if on_event is not None:
            on_event(event)

    def generate_answer(
        self,
        query: str,
        notebook_id: str,
        sources: List[Source],
        chunks: List[Chunk],
        top_k: int = 4,
        history: Optional[List[ChatTurn]] = None,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Answer:
        """Runs vector search and generates a grounded response with citations [1], [2]."""
        if not chunks:
            return Answer(
                content="This notebook does not have any sources or content yet. Please add a source first.",
                citations=[],
                backend="local",
                notebook_id=notebook_id
            )

        if history:
            self._emit(on_event, {
                "type": "step",
                "step": "understanding",
                "status": "running",
                "detail": "Understanding follow-up question from conversation...",
            })
            retrieval_query = self._contextualize_query(query, history)
            self._emit(on_event, {
                "type": "step",
                "step": "understanding",
                "status": "done",
                "detail": f"Search query: {retrieval_query}",
            })
        else:
            retrieval_query = query

        source_map: Dict[str, Source] = {s.id: s for s in sources}
        self._emit(on_event, {
            "type": "step",
            "step": "searching",
            "status": "running",
            "detail": f"Searching {len(chunks)} chunks (TF-IDF + {app_config.get_embedding_model()})...",
        })
        context = RetrievalContext(classify(query))
        retrieved: List[Tuple[Chunk, float]] = self.retriever.retrieve(
            retrieval_query, chunks, top_k=top_k, context=context
        )
        matches = [
            {
                "title": source_map[c.source_id].title if c.source_id in source_map else "Document",
                "page": c.page_number,
                "score": round(score, 2),
            }
            for c, score in retrieved
        ]
        self._emit(on_event, {
            "type": "step",
            "step": "searching",
            "status": "done",
            "detail": f"Found {len(retrieved)} relevant passage(s)",
            "matches": matches,
        })

        if not retrieved:
            self._emit(on_event, {
                "type": "step",
                "step": "verifying",
                "status": "done",
                "detail": "No matching passages found in notebook sources",
            })
            return Answer(
                content=(
                    "## Answer\n\n"
                    "The provided notebook sources do not contain information that answers this question."
                ),
                citations=[],
                backend="local",
                notebook_id=notebook_id,
            )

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
            "3. If the answer cannot be found in the sources, clearly say that the provided documents do not contain this information.\n"
            "4. Format the response in Markdown like ChatGPT: start with a concise '## Answer' heading, "
            "use '###' subheadings only when they improve organization, and use bullet points for lists."
        )

        user_prompt = f"Sources:\n{context_str}\n\nQuestion: {query}\n\nAnswer:"

        self._emit(on_event, {
            "type": "step",
            "step": "generating",
            "status": "running",
            "detail": f"Drafting grounded answer with {app_config.get_local_model()}...",
        })
        token_cb = (lambda delta: self._emit(on_event, {"type": "token", "delta": delta})) if on_event else None
        raw_answer = self._call_llm(system_prompt, user_prompt, history=history, on_token=token_cb)

        # If LLM is not configured, generate a local extractive answer
        if not raw_answer:
            raw_answer = self._extractive_fallback(retrieval_query, retrieved, source_map)
            if token_cb is not None:
                token_cb(raw_answer)

        self._emit(on_event, {
            "type": "step",
            "step": "generating",
            "status": "done",
            "detail": "Response drafted",
        })

        # Extract citations from answer
        citations = self._extract_citations(raw_answer, citation_reference_map)
        self._emit(on_event, {
            "type": "step",
            "step": "verifying",
            "status": "done",
            "detail": f"Verified {len(citations)} grounded citation(s)",
        })

        return Answer(
            content=raw_answer,
            learning=context.decision if citations else None,
            citations=citations,
            backend="local",
            notebook_id=notebook_id
        )

    def _contextualize_query(self, query: str, history: List[ChatTurn]) -> str:
        """Rewrites a follow-up question into a standalone retrieval query using history."""
        recent_turns = history[-4:]
        history_text = "\n".join(f"{t.role.capitalize()}: {t.content}" for t in recent_turns)
        messages = [
            {
                "role": "system",
                "content": (
                    "Rewrite the follow-up question into a concise standalone search query "
                    "using the conversation history. Output ONLY the rewritten query."
                ),
            },
            {
                "role": "user",
                "content": f"Conversation:\n{history_text}\n\nFollow-up question: {query}",
            },
        ]
        rewritten = self._post_ollama_chat(messages, timeout=min(OLLAMA_TIMEOUT, 30.0))
        if rewritten:
            return rewritten.splitlines()[0].strip().strip('"')

        last_user = next((t.content for t in reversed(recent_turns) if t.role == "user"), "")
        return f"{last_user} {query}".strip() if last_user else query

    def _post_ollama_chat(self, messages: List[Dict[str, str]], timeout: float) -> str:
        """Posts a chat completion request to Ollama /api/chat."""
        try:
            resp = requests.post(
                f"{app_config.get_ollama_base_url()}/api/chat",
                json={
                    "model": app_config.get_local_model(),
                    "messages": messages,
                    "stream": False,
                },
                timeout=timeout,
            )
            if resp.status_code == 200:
                data = resp.json()
                message = data.get("message") or {}
                content = message.get("content") or data.get("response", "")
                return content.strip()
        except Exception:
            pass
        return ""

    def _stream_ollama_chat(
        self,
        messages: List[Dict[str, str]],
        timeout: float,
        on_token: Callable[[str], None],
    ) -> str:
        """Streams chat completion deltas from Ollama /api/chat."""
        parts: List[str] = []
        try:
            with requests.post(
                f"{app_config.get_ollama_base_url()}/api/chat",
                json={
                    "model": app_config.get_local_model(),
                    "messages": messages,
                    "stream": True,
                },
                stream=True,
                timeout=timeout,
            ) as resp:
                if resp.status_code != 200:
                    return ""
                for line in resp.iter_lines(decode_unicode=True):
                    if not line:
                        continue
                    data = json.loads(line)
                    delta = (data.get("message") or {}).get("content") or ""
                    if delta:
                        parts.append(delta)
                        on_token(delta)
                    if data.get("done"):
                        break
        except Exception:
            return "".join(parts).strip()
        return "".join(parts).strip()

    def _call_llm(
        self,
        system_prompt: str,
        user_prompt: str,
        history: Optional[List[ChatTurn]] = None,
        on_token: Optional[Callable[[str], None]] = None,
    ) -> str:
        """Uses Ollama /api/chat locally, with optional cloud fallback when LOCAL_ONLY is disabled."""
        messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
        if history:
            for turn in history[-self._MAX_HISTORY_TURNS:]:
                messages.append({"role": turn.role, "content": turn.content})
        messages.append({"role": "user", "content": user_prompt})

        # 1. Try Ollama (local)
        if on_token is not None:
            ollama_reply = self._stream_ollama_chat(messages, timeout=OLLAMA_TIMEOUT, on_token=on_token)
        else:
            ollama_reply = self._post_ollama_chat(messages, timeout=OLLAMA_TIMEOUT)
        if ollama_reply:
            return ollama_reply

        if LOCAL_ONLY:
            return ""

        # 2. Try Gemini API if cloud fallback is explicitly enabled
        gemini_key = GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")
        if gemini_key:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={gemini_key}"
                history_block = ""
                if history:
                    history_block = "\n".join(
                        f"{t.role.capitalize()}: {t.content}" for t in history[-self._MAX_HISTORY_TURNS:]
                    ) + "\n\n"
                payload = {
                    "contents": [{
                        "parts": [{"text": f"{system_prompt}\n\n{history_block}{user_prompt}"}]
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
                        "messages": messages,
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
        """Deterministic query-aware extractive summarizer when no LLM server is running."""
        if not retrieved:
            return "No relevant information found in the notebook sources."

        query_terms = {w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) >= 3}
        paragraphs = []
        for i, (chunk, _) in enumerate(retrieved, start=1):
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", chunk.text) if s.strip()]
            if not sentences:
                continue

            if query_terms:
                scored = sorted(
                    enumerate(sentences),
                    key=lambda item: (
                        len(query_terms & set(re.findall(r"[a-z0-9]+", item[1].lower()))),
                        -item[0],
                    ),
                    reverse=True,
                )
                selected_indices = sorted(idx for idx, _ in scored[:2])
                summary_sentences = [sentences[idx] for idx in selected_indices]
            else:
                summary_sentences = sentences[:2]

            paragraphs.append(f"{' '.join(summary_sentences)} [{i}]")

        return (
            "## Answer\n\n"
            f"Based on the notebook sources regarding \"{query}\":\n\n" +
            "\n".join(f"- {paragraph}" for paragraph in paragraphs)
        )

    def _extract_citations(
        self,
        text: str,
        citation_reference_map: Dict[int, Tuple[Chunk, Source]]
    ) -> List[Citation]:
        """Extracts [1], [1][2], and [1, 2] tokens and maps them to citation metadata."""
        found_nums = set()
        for group in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", text):
            for num_str in group.split(","):
                found_nums.add(int(num_str.strip()))

        citations: List[Citation] = []
        for num in sorted(found_nums):
            if num in citation_reference_map:
                chunk, src = citation_reference_map[num]
                snippet = " ".join(chunk.text.split())
                snippet = snippet[:200] + "..." if len(snippet) > 200 else snippet
                citations.append(Citation(
                    number=num,
                    source_id=chunk.source_id,
                    source_title=src.title if src else "Source",
                    snippet=snippet,
                    page_number=chunk.page_number
                ))

        return citations
