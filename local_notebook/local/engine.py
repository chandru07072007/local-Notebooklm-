"""Local Engine Facade coordinating storage, parsers, RAG, and Audio Overview."""
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
from local_notebook import config as app_config
from local_notebook.config import (
    CHUNK_SIZE,
    CHUNK_OVERLAP,
    SAMPLES_DIR,
)
from local_notebook.models import Notebook, Source, Answer, ChatTurn, Podcast, SlideDeck, StoryboardAngle, StudioNote, ResearchReport
from local_notebook.local.bootstrap import inspect_environment
from local_notebook.local.storage import LocalStorage
from local_notebook.local.study import StudyService
from local_notebook.local.parsers import DocumentParser
from local_notebook.local.vector_store import VectorStore
from local_notebook.local.rag import GroundedRAG
from local_notebook.local.audio_overview import AudioOverviewGenerator
from local_notebook.local.slide_deck import SlideDeckGenerator
from local_notebook.local.studio import StudioNoteGenerator
from local_notebook.local.deep_research import DeepResearchAgent


class LocalEngine:
    def __init__(self, db_path: Optional[Path] = None):
        self.storage = LocalStorage(db_path)
        self.study = StudyService(self.storage)
        self.vector_store = VectorStore(self.storage)
        self.rag = GroundedRAG(self.vector_store)
        self.podcast_generator = AudioOverviewGenerator()
        self.slide_generator = SlideDeckGenerator()
        self.studio_generator = StudioNoteGenerator()
        self.deep_research_agent = DeepResearchAgent(self.rag)

    def create_notebook(self, title: str, description: str = "") -> Notebook:
        return self.storage.create_notebook(title, description, backend="local")

    def get_notebook(self, notebook_id: str) -> Optional[Notebook]:
        return self.storage.get_notebook(notebook_id)

    def list_notebooks(self) -> List[Notebook]:
        return self.storage.list_notebooks(backend="local")

    def delete_notebook(self, notebook_id: str) -> bool:
        return self.storage.delete_notebook(notebook_id)

    def rename_notebook(self, notebook_id: str, new_title: str) -> bool:
        return self.storage.rename_notebook(notebook_id, new_title)

    def delete_source(self, source_id: str) -> bool:
        return self.storage.delete_source(source_id)

    def get_source_chunk_stats(self, notebook_id: str):
        return self.storage.get_source_chunk_stats(notebook_id, app_config.get_embedding_model())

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

    def get_local_status(
        self,
        notebook_id: Optional[str] = None,
        runtime_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Checks database, Ollama server/model readiness, and notebook index counts."""
        kwargs: Dict[str, Any] = {"db_path": self.storage.db_path}
        if runtime_mode is not None:
            kwargs["runtime_mode"] = runtime_mode
        report = inspect_environment(**kwargs)

        chunk_count = report.chunk_count
        embedded_count = report.embedded_count
        if notebook_id:
            chunk_count = len(self.storage.get_chunks_for_notebook(notebook_id))
            embedded_count = len(
                self.storage.get_embeddings_for_notebook(notebook_id, app_config.get_embedding_model())
            )

        return {
            "runtime_mode": report.runtime_mode,
            "db_ready": report.db_ready,
            "db_path": report.db_path,
            "docker_installed": report.docker_installed,
            "docker_running": report.docker_running,
            "container_running": report.container_running,
            "ollama_url": report.ollama_url,
            "ollama_installed": report.ollama_installed,
            "ollama_online": report.ollama_running,
            "llm_model": app_config.get_local_model(),
            "embed_model": app_config.get_embedding_model(),
            "llm_ready": report.llm_ready,
            "embed_ready": report.embed_ready,
            "all_ready": report.all_ready,
            "detected_llms": report.detected_llms,
            "detected_embeds": report.detected_embeds,
            "reused_existing_llm": report.reused_existing_llm,
            "reused_existing_embed": report.reused_existing_embed,
            "chunk_count": chunk_count,
            "embedded_count": embedded_count,
        }

    def seed_sample_notebook(
        self,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Notebook]:
        """Creates a starter notebook from the bundled sample document if present."""
        sample_file = SAMPLES_DIR / "quantum_computing.md"
        if not sample_file.exists():
            return None
        nb = self.create_notebook(
            "Quantum Computing Starter",
            "Bundled sample research notebook",
        )
        self.add_source(nb.id, str(sample_file), on_progress=on_progress)
        return nb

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

    def record_feedback(self, answer: Answer, helpful: Optional[bool]) -> None:
        """Set, change or undo (None) the rating of a grounded local answer."""
        if answer.backend != "local" or not answer.citations or not answer.learning:
            raise ValueError("This answer is not eligible for retrieval feedback.")
        self.storage.record_feedback(answer.notebook_id, answer.learning, helpful)

    def set_learning_enabled(self, notebook_id: str, enabled: bool) -> None:
        self.storage.set_learning_enabled(notebook_id, enabled)

    def reset_learning(self, notebook_id: str) -> None:
        self.storage.reset_learning(notebook_id)

    def learning_stats(self, notebook_id: str) -> Dict[str, Any]:
        enabled, counts = self.storage.learning_counts(notebook_id)
        total = sum(sum(pair) for pair in counts.values())
        helpful = sum(pair[0] for pair in counts.values())

        def success(name: str) -> float:
            wins, losses = counts[name]
            return (wins + 1) / (wins + losses + 2)

        return {
            "enabled": enabled, "total": total, "helpful": helpful,
            "helpful_percent": round(100 * helpful / total, 1) if total else None,
            "best_strategy": max(counts, key=success) if helpful else None,
        }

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

    def list_podcasts(self, notebook_id: str) -> List[Podcast]:
        return self.storage.list_podcasts(notebook_id)

    def delete_podcast(self, podcast_id: str) -> bool:
        return self.storage.delete_podcast(podcast_id)

    def generate_storyboards(
        self,
        notebook_id: str,
        topic: str = "",
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> List[StoryboardAngle]:
        notebook = self.storage.get_notebook(notebook_id)
        if not notebook:
            raise ValueError(f"Notebook with ID '{notebook_id}' does not exist.")
        sources = self.storage.list_sources(notebook_id)
        chunks = self.storage.get_chunks_for_notebook(notebook_id)
        return self.slide_generator.generate_storyboards(
            notebook_id=notebook_id,
            notebook_title=notebook.title,
            sources=sources,
            chunks=chunks,
            topic=topic,
            on_progress=on_progress,
        )

    def generate_slide_deck(
        self,
        notebook_id: str,
        slide_count: int = 7,
        topic: str = "",
        angle: Optional[StoryboardAngle] = None,
        theme_id: str = "midnight_plum",
        brand_label: str = "LOCAL NOTEBOOK",
        concise_bullets: bool = True,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> SlideDeck:
        notebook = self.storage.get_notebook(notebook_id)
        if not notebook:
            raise ValueError(f"Notebook with ID '{notebook_id}' does not exist.")
        sources = self.storage.list_sources(notebook_id)
        chunks = self.storage.get_chunks_for_notebook(notebook_id)
        deck = self.slide_generator.generate_deck(
            notebook_id=notebook_id,
            notebook_title=notebook.title,
            sources=sources,
            chunks=chunks,
            slide_count=slide_count,
            topic=topic,
            angle=angle,
            theme_id=theme_id,
            brand_label=brand_label,
            concise_bullets=concise_bullets,
            on_progress=on_progress,
        )
        return self.storage.save_slide_deck(deck)

    def condense_slide_deck(
        self,
        deck: SlideDeck,
        slide_index: Optional[int] = None,
        max_words: int = 6,
    ) -> SlideDeck:
        updated = self.slide_generator.condense_deck_bullets(
            deck,
            slide_index=slide_index,
            max_words=max_words,
        )
        return self.storage.save_slide_deck(updated)

    def update_slide_deck_theme(
        self,
        deck: SlideDeck,
        theme_id: str,
        brand_label: Optional[str] = None,
    ) -> SlideDeck:
        updated = deck.model_copy(
            update={
                "theme_id": theme_id,
                "brand_label": (brand_label.strip() if brand_label and brand_label.strip() else deck.brand_label),
            }
        )
        return self.storage.save_slide_deck(updated)

    def list_slide_decks(self, notebook_id: str) -> List[SlideDeck]:
        return self.storage.list_slide_decks(notebook_id)

    def delete_slide_deck(self, deck_id: str) -> bool:
        return self.storage.delete_slide_deck(deck_id)

    def export_slide_deck_html(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        return self.slide_generator.export_html(deck, output_path=output_path)

    def export_slide_deck_markdown(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        return self.slide_generator.export_markdown(deck, output_path=output_path)

    def export_slide_deck_pptx(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        return self.slide_generator.export_pptx(deck, output_path=output_path)

    def export_slide_deck_pdf(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        return self.slide_generator.export_pdf(deck, output_path=output_path)

    def export_studio_note_pdf(self, note: StudioNote, output_path: Optional[Path] = None) -> Path:
        return self.studio_generator.export_pdf(note, output_path=output_path)

    def generate_studio_note(
        self,
        notebook_id: str,
        kind: str = "study_guide",
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> StudioNote:
        notebook = self.storage.get_notebook(notebook_id)
        if not notebook:
            raise ValueError(f"Notebook with ID '{notebook_id}' does not exist.")
        sources = self.storage.list_sources(notebook_id)
        chunks = self.storage.get_chunks_for_notebook(notebook_id)
        note = self.studio_generator.generate_note(
            notebook_id=notebook_id,
            notebook_title=notebook.title,
            sources=sources,
            chunks=chunks,
            kind=kind,
            on_progress=on_progress,
        )
        return self.storage.save_studio_note(note)

    def list_studio_notes(self, notebook_id: str) -> List[StudioNote]:
        return self.storage.list_studio_notes(notebook_id)

    def delete_studio_note(self, note_id: str) -> bool:
        return self.storage.delete_studio_note(note_id)

    def run_deep_research(
        self,
        notebook_id: str,
        topic: str,
        depth: str = "standard",
        allow_web: bool = False,
        seed_urls: Optional[Sequence[str]] = None,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> ResearchReport:
        notebook = self.storage.get_notebook(notebook_id)
        if not notebook:
            raise ValueError(f"Notebook with ID '{notebook_id}' does not exist.")
        sources = self.storage.list_sources(notebook_id)
        chunks = self.storage.get_chunks_for_notebook(notebook_id)
        report = self.deep_research_agent.run_research(
            notebook_id=notebook_id,
            topic=topic,
            sources=sources,
            chunks=chunks,
            depth=depth,
            allow_web=allow_web,
            seed_urls=seed_urls,
            ingest_url_fn=lambda url: self.add_source(notebook_id, url),
            reload_corpus_fn=lambda: (
                self.storage.list_sources(notebook_id),
                self.storage.get_chunks_for_notebook(notebook_id),
            ),
            on_event=on_event,
        )
        return self.storage.save_research_report(report)

    def list_research_reports(self, notebook_id: str) -> List[ResearchReport]:
        return self.storage.list_research_reports(notebook_id)

    def delete_research_report(self, report_id: str) -> bool:
        return self.storage.delete_research_report(report_id)

    def export_research_report_markdown(
        self, report: ResearchReport, output_path: Optional[Path] = None
    ) -> Path:
        return self.deep_research_agent.export_markdown(report, output_path=output_path)

    def export_research_report_pdf(
        self, report: ResearchReport, output_path: Optional[Path] = None
    ) -> Path:
        return self.deep_research_agent.export_pdf(report, output_path=output_path)
