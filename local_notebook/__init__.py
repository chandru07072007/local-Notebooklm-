"""Local Notebook: Hybrid Local & Reverse-Engineered Google NotebookLM."""
from local_notebook.hybrid import HybridClient
from local_notebook.local.engine import LocalEngine
from local_notebook.google.client import GoogleNotebookLMClient
from local_notebook.google.auth import GoogleAuthManager
from local_notebook.models import Notebook, Source, Chunk, Citation, Answer, ChatTurn, Podcast

__version__ = "0.1.0"
__all__ = [
    "HybridClient",
    "LocalEngine",
    "GoogleNotebookLMClient",
    "GoogleAuthManager",
    "Notebook",
    "Source",
    "Chunk",
    "Citation",
    "Answer",
    "ChatTurn",
    "Podcast",
]
