"""Google reverse-engineered NotebookLM client package."""
from local_notebook.google.auth import GoogleAuthManager
from local_notebook.google.rpc import GoogleRPCClient
from local_notebook.google.client import GoogleNotebookLMClient
from local_notebook.google.identifiers import get_rpc_identifiers, set_rpc_override

__all__ = [
    "GoogleAuthManager",
    "GoogleRPCClient",
    "GoogleNotebookLMClient",
    "get_rpc_identifiers",
    "set_rpc_override",
]
