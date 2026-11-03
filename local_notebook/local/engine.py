"""Local Engine Facade coordinating storage, parsers, RAG, and Audio Overview."""
from pathlib import Path
from typing import List, Optional
from local_notebook.models import Notebook, Source, Answer, Podcast
from local_notebook.local.storage import LocalStorage
from local_notebook.local.parsers import DocumentParser
from local_notebook.local.vector_store import VectorStore
from local_notebook.local.rag import GroundedRAG
from local_notebook.local.audio_overview import AudioOverviewGenerator


class LocalEngine:
    def __init__(self, db_path: Optional[Path] = None):
        self.storage = LocalStorage(db_path)
        self.vector_store = VectorStore()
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

    def add_source(self, notebook_id: str, path_or_url: str) -> Source:
        notebook = self.storage.get_notebook(notebook_id)
        if not notebook:
            raise ValueError(f"Notebook with ID '{notebook_id}' does not exist.")

        # Determine type
        if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
            source_type = "url"
            title, text, pages = DocumentParser.parse_url(path_or_url)
        else:
            file_path = Path(path_or_url)
            if not file_path.exists():
                raise FileNotFoundError(f"File not found: {path_or_url}")
            source_type = "pdf" if file_path.suffix.lower() == ".pdf" else "text"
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
            pages_or_sections=pages
        )
        self.storage.save_chunks(chunks)

        return source

    def list_sources(self, notebook_id: str) -> List[Source]:
        return self.storage.list_sources(notebook_id)

    def query(self, notebook_id: str, question: str, top_k: int = 5) -> Answer:
        sources = self.storage.list_sources(notebook_id)
        chunks = self.storage.get_chunks_for_notebook(notebook_id)
        return self.rag.generate_answer(
            query=question,
            notebook_id=notebook_id,
            sources=sources,
            chunks=chunks,
            top_k=top_k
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
