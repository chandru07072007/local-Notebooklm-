"""Hybrid client unifying local and Google backends, with synchronization bridge."""
from typing import List, Optional, Literal, Union, Dict, Any, Callable
from local_notebook.models import Notebook, Source, Answer, ChatTurn, Podcast
from local_notebook.local.engine import LocalEngine
from local_notebook.google.client import GoogleNotebookLMClient
from local_notebook.google.auth import GoogleAuthManager


class HybridClient:
    def __init__(self):
        self.local = LocalEngine()
        self.auth = GoogleAuthManager()
        self.google = GoogleNotebookLMClient(self.auth)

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

    def generate_podcast(
        self,
        notebook_id: str,
        backend: Literal["local", "google"] = "local",
        output_path: Optional[str] = None
    ) -> Union[Podcast, Dict[str, Any]]:
        if backend == "google":
            return self.google.generate_audio_overview(notebook_id)
        return self.local.generate_audio_overview(notebook_id, output_path=output_path)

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
