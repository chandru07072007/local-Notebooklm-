"""Local Engine Facade coordinating storage, parsers, RAG, and Audio Overview."""
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
import requests
from local_notebook.config import (
    CHUNK_SIZE,
    CHUNK_OVERLAP,
    DEFAULT_LOCAL_MODEL,
    OLLAMA_BASE_URL,
    OLLAMA_EMBEDDING_MODEL,
)
from local_notebook.models import Notebook, Source, Answer, ChatTurn, Podcast
from local_notebook.local.storage import LocalStorage
from local_notebook.local.parsers import DocumentParser
from local_notebook.local.vector_store import VectorStore
from local_notebook.local.rag import GroundedRAG
from local_notebook.local.audio_overview import AudioOverviewGenerator


class LocalEngine:
    def __init__(self, db_path: Optional[Path] = None):
        self.storage = LocalStorage(db_path)
        self.vector_store = VectorStore(self.storage)
        self.rag = GroundedRAG(self.vector_store)
        self.podcast_generator = AudioOverviewGenerator()

    def create_notebook(self, title: str, description: str = "") -> Notebook:
        return self.storage.create_notebook(title, description, backend="local")

    def get_notebook(self, notebook_id: str) -> Optional[Notebook]:
        return self.storage.get_notebook(notebook_id)

    def list_notebooks(self) -> List[Notebook]:
        return self.storage.list_notebooks(backend="local")

    def delete_notebook(self, notebook_id: str) -> bool:
        return self.storage.delete_notebook(notebook_id)

    def add_source(
        self,
        notebook_id: str,
        path_or_url: str,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Source:
        notebook = self.storage.get_notebook(notebook_id)
        if not notebook:
            raise ValueError(f"Notebook with ID '{notebook_id}' does not exist.")

        if on_progress is not None:
            on_progress({"stage": "parsing", "detail": f"Reading {Path(path_or_url).name or path_or_url}..."})

        # Determine type
        if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
            source_type = "url"
            title, text, pages = DocumentParser.parse_url(path_or_url)
        else:
            file_path = Path(path_or_url)
            if not file_path.exists():
                raise FileNotFoundError(f"File not found: {path_or_url}")
            suffix = file_path.suffix.lower()
            if suffix == ".pdf":
                source_type = "pdf"
            elif suffix in (".md", ".markdown"):
                source_type = "markdown"
            else:
                source_type = "text"
            title, text, pages = DocumentParser.parse_file(file_path)

        source = self.storage.add_source(
            notebook_id=notebook_id,
            title=title,
            source_type=source_type,
            raw_text=text,
            path_or_url=path_or_url
        )

        chunks = DocumentParser.chunk_document(
            source_id=source.id,
            notebook_id=notebook_id,
            pages_or_sections=pages,
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP,
        )
        if on_progress is not None:
            on_progress({
                "stage": "chunking",
                "chunks": len(chunks),
                "detail": f"Chunked '{title}' into {len(chunks)} passage(s)",
            })
        self.storage.save_chunks(chunks)
        indexed = self.vector_store.index_chunks(chunks, on_progress=on_progress)
        if on_progress is not None:
            on_progress({
                "stage": "indexed",
                "chunks": len(chunks),
                "embedded": indexed,
                "detail": f"Indexed {len(chunks)} chunk(s) ({indexed} embedded)",
            })

        return source

    def list_sources(self, notebook_id: str) -> List[Source]:
        return self.storage.list_sources(notebook_id)

    def get_local_status(self, notebook_id: Optional[str] = None) -> Dict[str, Any]:
        """Checks Ollama server/model readiness and optional notebook index counts."""
        ollama_online = False
        available_models: List[str] = []
        try:
            resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=2)
            if resp.status_code == 200:
                ollama_online = True
                available_models = [
                    m.get("name", "") for m in resp.json().get("models", []) if m.get("name")
                ]
        except Exception:
            pass

        def _has_model(target: str) -> bool:
            base = target.split(":")[0]
            return any(m == target or m.split(":")[0] == base for m in available_models)

        chunk_count = 0
        embedded_count = 0
        if notebook_id:
            chunk_count = len(self.storage.get_chunks_for_notebook(notebook_id))
            embedded_count = len(
                self.storage.get_embeddings_for_notebook(notebook_id, OLLAMA_EMBEDDING_MODEL)
            )

        return {
            "ollama_online": ollama_online,
            "llm_model": DEFAULT_LOCAL_MODEL,
            "embed_model": OLLAMA_EMBEDDING_MODEL,
            "llm_ready": ollama_online and _has_model(DEFAULT_LOCAL_MODEL),
            "embed_ready": ollama_online and _has_model(OLLAMA_EMBEDDING_MODEL),
            "chunk_count": chunk_count,
            "embedded_count": embedded_count,
        }

    def query(
        self,
        notebook_id: str,
        question: str,
        top_k: int = 5,
        history: Optional[List[ChatTurn]] = None,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Answer:
        sources = self.storage.list_sources(notebook_id)
        chunks = self.storage.get_chunks_for_notebook(notebook_id)
        return self.rag.generate_answer(
            query=question,
            notebook_id=notebook_id,
            sources=sources,
            chunks=chunks,
            top_k=top_k,
            history=history,
            on_event=on_event,
        )

    def generate_audio_overview(self, notebook_id: str, output_path: Optional[str] = None) -> Podcast:
        notebook = self.storage.get_notebook(notebook_id)
        if not notebook:
            raise ValueError(f"Notebook with ID '{notebook_id}' does not exist.")

        sources = self.storage.list_sources(notebook_id)
        podcast = self.podcast_generator.create_podcast_sync(
            notebook_id=notebook_id,
            notebook_title=notebook.title,
            sources=sources,
            output_path=output_path
        )
        self.storage.save_podcast(podcast)
        return podcast
