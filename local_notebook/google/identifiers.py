"""Google NotebookLM internal batchexecute RPC identifiers and dynamic overrides."""
import os
import json
from typing import Dict
from local_notebook.config import RPC_OVERRIDES_PATH

# Default known Boq RPC method identifiers for NotebookLM
DEFAULT_RPC_IDENTIFIERS: Dict[str, str] = {
    "LIST_NOTEBOOKS": "wXbhsf",
    "CREATE_NOTEBOOK": "CCqFvf",
    "GET_NOTEBOOK": "rLM1Ne",
    "DELETE_NOTEBOOK": "t2B1Je",
    "ADD_SOURCE_URL": "kFHgpd",
    "ADD_SOURCE_TEXT": "izT0H",
    "QUERY_NOTEBOOK": "j9eNId",
    "GENERATE_AUDIO_OVERVIEW": "b1s1Oc",
    "GET_AUDIO_STATUS": "s7kEId",
}


def get_rpc_identifiers() -> Dict[str, str]:
    """Loads RPC identifiers with file and environment overrides."""
    identifiers = DEFAULT_RPC_IDENTIFIERS.copy()

    # Load from local JSON override file if present
    if RPC_OVERRIDES_PATH.exists():
        try:
            with open(RPC_OVERRIDES_PATH, "r", encoding="utf-8") as f:
                file_overrides = json.load(f)
                identifiers.update(file_overrides)
        except Exception:
            pass

    # Load from environment variable NOTEBOOKLM_RPC_OVERRIDES
    env_overrides = os.getenv("NOTEBOOKLM_RPC_OVERRIDES")
    if env_overrides:
        try:
            parsed = json.loads(env_overrides)
            identifiers.update(parsed)
        except Exception:
            pass

    return identifiers


def set_rpc_override(method_name: str, rpc_id: str):
    """Saves a permanent RPC identifier override to ~/.local_notebook/rpc_overrides.json."""
    current = {}
    if RPC_OVERRIDES_PATH.exists():
        try:
            with open(RPC_OVERRIDES_PATH, "r", encoding="utf-8") as f:
                current = json.load(f)
        except Exception:
            current = {}

    current[method_name] = rpc_id
    with open(RPC_OVERRIDES_PATH, "w", encoding="utf-8") as f:
        json.dump(current, f, indent=2)
