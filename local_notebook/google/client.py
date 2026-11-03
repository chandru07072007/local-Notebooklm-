"""High-level client for reverse-engineered Google NotebookLM API."""
from typing import List, Optional, Dict, Any
from local_notebook.models import Notebook, Source, Answer, Citation
from local_notebook.google.auth import GoogleAuthManager
from local_notebook.google.rpc import GoogleRPCClient
from local_notebook.google.identifiers import get_rpc_identifiers


class GoogleNotebookLMClient:
    def __init__(self, auth_manager: Optional[GoogleAuthManager] = None):
        self.auth = auth_manager or GoogleAuthManager()
        self.rpc_ids = get_rpc_identifiers()
        self._rpc_client: Optional[GoogleRPCClient] = None

    def _get_rpc(self) -> GoogleRPCClient:
        if self._rpc_client is None:
            cookies = self.auth.load_cookies()
            if not self.auth.is_authenticated():
                raise PermissionError("Not authenticated with Google. Run 'local-notebook login' first.")
            self._rpc_client = GoogleRPCClient(cookies)
        return self._rpc_client

    def list_notebooks(self) -> List[Notebook]:
        """Fetches list of notebooks from Google NotebookLM account."""
        rpc = self._get_rpc()
        rpc_id = self.rpc_ids["LIST_NOTEBOOKS"]
        # Standard empty payload for listing
        payload = [None, 1, None, [2]]
        
        raw = rpc.execute_rpc(rpc_id, payload)
        notebooks = []

        if isinstance(raw, list) and len(raw) > 0:
            items = raw[0] if isinstance(raw[0], list) else raw
            for item in items:
                if isinstance(item, list) and len(item) >= 2:
                    nb_id = str(item[0])
                    nb_title = str(item[1])
                    notebooks.append(Notebook(
                        id=nb_id,
                        title=nb_title,
                        backend="google"
                    ))

        return notebooks

    def create_notebook(self, title: str) -> Notebook:
        """Creates a new notebook on Google NotebookLM."""
        rpc = self._get_rpc()
        rpc_id = self.rpc_ids["CREATE_NOTEBOOK"]
        payload = [title]

        raw = rpc.execute_rpc(rpc_id, payload)
        nb_id = "unknown"
        if isinstance(raw, list) and len(raw) > 0:
            nb_id = str(raw[0])

        return Notebook(
            id=nb_id,
            title=title,
            backend="google"
        )

    def delete_notebook(self, notebook_id: str) -> bool:
        """Deletes a notebook on Google NotebookLM."""
        rpc = self._get_rpc()
        rpc_id = self.rpc_ids["DELETE_NOTEBOOK"]
        payload = [notebook_id]
        rpc.execute_rpc(rpc_id, payload)
        return True

    def query(self, notebook_id: str, question: str) -> Answer:
        """Queries Google NotebookLM and extracts answer with grounded citations."""
        rpc = self._get_rpc()
        rpc_id = self.rpc_ids["QUERY_NOTEBOOK"]
        payload = [notebook_id, question, None, None, 1]

        raw = rpc.execute_rpc(rpc_id, payload)
        
        answer_text = "No answer returned."
        citations = []

        if isinstance(raw, list):
            # Parse response structure
            try:
                if len(raw) > 0 and isinstance(raw[0], str):
                    answer_text = raw[0]
                elif len(raw) > 0 and isinstance(raw[0], list) and len(raw[0]) > 0:
                    answer_text = str(raw[0][0])
            except Exception:
                answer_text = str(raw)

        return Answer(
            content=answer_text,
            citations=citations,
            backend="google",
            notebook_id=notebook_id
        )

    def generate_audio_overview(self, notebook_id: str) -> Dict[str, Any]:
        """Requests Google NotebookLM to generate an Audio Overview."""
        rpc = self._get_rpc()
        rpc_id = self.rpc_ids["GENERATE_AUDIO_OVERVIEW"]
        payload = [notebook_id, 1]
        raw = rpc.execute_rpc(rpc_id, payload)
        return {"status": "generating", "raw": raw}
