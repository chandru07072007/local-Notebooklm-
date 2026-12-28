"""Hybrid client unifying local and Google backends, with synchronization bridge."""
from pathlib import Path
from typing import List, Optional, Literal, Union, Dict, Any, Callable, Sequence
from local_notebook.models import Notebook, Source, Answer, ChatTurn, Podcast, SlideDeck, StoryboardAngle, StudioNote, ResearchReport
from local_notebook.local.engine import LocalEngine
from local_notebook.google.client import GoogleNotebookLMClient
from local_notebook.google.auth import GoogleAuthManager


class HybridClient:
    def __init__(self):
        self.local = LocalEngine()
        self.auth = GoogleAuthManager()
        self.google = GoogleNotebookLMClient(self.auth)

    @property
    def study(self):
        return self.local.study

    def create_notebook(self, title: str, description: str = "", backend: Literal["local", "google"] = "local") -> Notebook:
        if backend == "google":
            return self.google.create_notebook(title)
        return self.local.create_notebook(title, description)

    def list_notebooks(self, backend: Literal["all", "local", "google"] = "all") -> List[Notebook]:
        results: List[Notebook] = []
        if backend in ("all", "local"):
            results.extend(self.local.list_notebooks())
        if backend in ("all", "google"):
            if self.auth.is_authenticated():
                try:
                    results.extend(self.google.list_notebooks())
                except Exception:
                    pass
        return results

    def get_notebook(self, notebook_id: str, backend: Literal["local", "google"] = "local") -> Optional[Notebook]:
        if backend == "google":
            # Find in Google list
            for nb in self.google.list_notebooks():
                if nb.id == notebook_id:
                    return nb
            return None
        return self.local.get_notebook(notebook_id)

    def delete_notebook(self, notebook_id: str, backend: Literal["local", "google"] = "local") -> bool:
        if backend == "google":
            return self.google.delete_notebook(notebook_id)
        return self.local.delete_notebook(notebook_id)

    def rename_notebook(self, notebook_id: str, new_title: str, backend: Literal["local", "google"] = "local") -> bool:
        if backend == "google":
            raise NotImplementedError("Renaming Google notebooks is not supported.")
        return self.local.rename_notebook(notebook_id, new_title)

    def delete_source(self, source_id: str, backend: Literal["local", "google"] = "local") -> bool:
        if backend == "google":
            raise NotImplementedError("Deleting Google sources is not supported.")
        return self.local.delete_source(source_id)

    def add_source(
        self,
        notebook_id: str,
        path_or_url: str,
        backend: Literal["local", "google"] = "local",
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Source:
        if backend == "google":
            raise NotImplementedError("Adding sources directly to Google via reverse API requires direct file upload RPC.")
        return self.local.add_source(notebook_id, path_or_url, on_progress=on_progress)

    def query(
        self,
        notebook_id: str,
        question: str,
        backend: Literal["local", "google"] = "local",
        top_k: int = 5,
        history: Optional[List[ChatTurn]] = None,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Answer:
        if backend == "google":
            return self.google.query(notebook_id, question)
        return self.local.query(notebook_id, question, top_k=top_k, history=history, on_event=on_event)

    def record_feedback(self, answer: Answer, helpful: Optional[bool]) -> None:
        self.local.record_feedback(answer, helpful)

    def learning_stats(self, notebook_id: str) -> Dict[str, Any]:
        return self.local.learning_stats(notebook_id)

    def set_learning_enabled(self, notebook_id: str, enabled: bool) -> None:
        self.local.set_learning_enabled(notebook_id, enabled)

    def reset_learning(self, notebook_id: str) -> None:
        self.local.reset_learning(notebook_id)

    def generate_podcast(
        self,
        notebook_id: str,
        backend: Literal["local", "google"] = "local",
        output_path: Optional[str] = None
    ) -> Union[Podcast, Dict[str, Any]]:
        if backend == "google":
            return self.google.generate_audio_overview(notebook_id)
        return self.local.generate_audio_overview(notebook_id, output_path=output_path)

    def list_podcasts(self, notebook_id: str) -> List[Podcast]:
        return self.local.list_podcasts(notebook_id)

    def delete_podcast(self, podcast_id: str) -> bool:
        return self.local.delete_podcast(podcast_id)

    def generate_storyboards(
        self,
        notebook_id: str,
        topic: str = "",
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> List[StoryboardAngle]:
        return self.local.generate_storyboards(notebook_id, topic=topic, on_progress=on_progress)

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
        return self.local.generate_slide_deck(
            notebook_id=notebook_id,
            slide_count=slide_count,
            topic=topic,
            angle=angle,
            theme_id=theme_id,
            brand_label=brand_label,
            concise_bullets=concise_bullets,
            on_progress=on_progress,
        )

    def condense_slide_deck(
        self,
        deck: SlideDeck,
        slide_index: Optional[int] = None,
        max_words: int = 6,
    ) -> SlideDeck:
        return self.local.condense_slide_deck(deck, slide_index=slide_index, max_words=max_words)

    def update_slide_deck_theme(
        self,
        deck: SlideDeck,
        theme_id: str,
        brand_label: Optional[str] = None,
    ) -> SlideDeck:
        return self.local.update_slide_deck_theme(deck, theme_id=theme_id, brand_label=brand_label)

    def list_slide_decks(self, notebook_id: str) -> List[SlideDeck]:
        return self.local.list_slide_decks(notebook_id)

    def delete_slide_deck(self, deck_id: str) -> bool:
        return self.local.delete_slide_deck(deck_id)

    def export_slide_deck_html(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        return self.local.export_slide_deck_html(deck, output_path=output_path)

    def export_slide_deck_markdown(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        return self.local.export_slide_deck_markdown(deck, output_path=output_path)

    def export_slide_deck_pptx(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        return self.local.export_slide_deck_pptx(deck, output_path=output_path)

    def export_slide_deck_pdf(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        return self.local.export_slide_deck_pdf(deck, output_path=output_path)

    def export_studio_note_pdf(self, note: StudioNote, output_path: Optional[Path] = None) -> Path:
        return self.local.export_studio_note_pdf(note, output_path=output_path)

    def generate_studio_note(
        self,
        notebook_id: str,
        kind: str = "study_guide",
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> StudioNote:
        return self.local.generate_studio_note(notebook_id, kind=kind, on_progress=on_progress)

    def list_studio_notes(self, notebook_id: str) -> List[StudioNote]:
        return self.local.list_studio_notes(notebook_id)

    def delete_studio_note(self, note_id: str) -> bool:
        return self.local.delete_studio_note(note_id)

    def run_deep_research(
        self,
        notebook_id: str,
        topic: str,
        depth: str = "standard",
        allow_web: bool = False,
        seed_urls: Optional[Sequence[str]] = None,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> ResearchReport:
        """Executes multi-hop Deep Research over notebook sources and optional web URLs."""
        return self.local.run_deep_research(
            notebook_id=notebook_id,
            topic=topic,
            depth=depth,
            allow_web=allow_web,
            seed_urls=seed_urls,
            on_event=on_event,
        )

    def list_research_reports(self, notebook_id: str) -> List[ResearchReport]:
        return self.local.list_research_reports(notebook_id)

    def delete_research_report(self, report_id: str) -> bool:
        return self.local.delete_research_report(report_id)

    def export_research_report_markdown(
        self, report: ResearchReport, output_path: Optional[Path] = None
    ) -> Path:
        return self.local.export_research_report_markdown(report, output_path=output_path)

    def export_research_report_pdf(
        self, report: ResearchReport, output_path: Optional[Path] = None
    ) -> Path:
        return self.local.export_research_report_pdf(report, output_path=output_path)

    def sync_to_local(self, google_notebook_id: str) -> Notebook:
        """Copies metadata and creates a local mirror of a Google Notebook."""
        g_notebook = self.get_notebook(google_notebook_id, backend="google")
        if not g_notebook:
            raise ValueError(f"Google notebook '{google_notebook_id}' not found.")
        
        local_nb = self.local.create_notebook(
            title=f"{g_notebook.title} (Synced)",
            description=f"Mirrored from Google NotebookLM (ID: {google_notebook_id})"
        )
        return local_nb
