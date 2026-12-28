"""Configuration management for local-notebook."""
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict

# Resource paths (supports PyInstaller frozen bundles and source checkouts)
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    APP_RESOURCE_DIR = Path(sys._MEIPASS)
else:
    APP_RESOURCE_DIR = Path(__file__).resolve().parent.parent
SAMPLES_DIR = APP_RESOURCE_DIR / "samples"
ASSETS_DIR = APP_RESOURCE_DIR / "assets"

# Paths
DEFAULT_BASE_DIR = Path.home() / ".local_notebook"
BASE_DIR = Path(os.getenv("LOCAL_NOTEBOOK_DIR", str(DEFAULT_BASE_DIR)))
DB_PATH = BASE_DIR / "local_notebook.db"
SESSION_PATH = BASE_DIR / "google_session.json"
RPC_OVERRIDES_PATH = BASE_DIR / "rpc_overrides.json"
SETTINGS_PATH = BASE_DIR / "settings.json"
AUDIO_DIR = BASE_DIR / "podcasts"
SLIDES_DIR = BASE_DIR / "slides"

# Ensure directories exist
BASE_DIR.mkdir(parents=True, exist_ok=True)
AUDIO_DIR.mkdir(parents=True, exist_ok=True)
SLIDES_DIR.mkdir(parents=True, exist_ok=True)

# Google RPC endpoints
NOTEBOOKLM_BASE_URL = "https://notebooklm.google.com"
BATCHEXECUTE_URL = f"{NOTEBOOKLM_BASE_URL}/_/LabsTailwindUi/data/batchexecute"

# Local-only LLM defaults & runtime settings ("native" default on Windows, or "docker")
RUNTIME_MODE = os.getenv("LOCAL_NOTEBOOK_RUNTIME", "native").lower()
OLLAMA_DOWNLOAD_URL = os.getenv(
    "LOCAL_NOTEBOOK_OLLAMA_DOWNLOAD_URL",
    "https://ollama.com/download/OllamaSetup.exe",
)
DOCKER_CONTAINER_NAME = os.getenv("LOCAL_NOTEBOOK_DOCKER_CONTAINER", "local-notebook-ollama")
DOCKER_OLLAMA_IMAGE = os.getenv("LOCAL_NOTEBOOK_DOCKER_IMAGE", "ollama/ollama:latest")
DOCKER_OLLAMA_VOLUME = os.getenv("LOCAL_NOTEBOOK_DOCKER_VOLUME", "local_notebook_ollama")
DOCKER_PRIMARY_PORT = int(os.getenv("LOCAL_NOTEBOOK_DOCKER_PORT", "11434"))
DOCKER_FALLBACK_PORT = int(os.getenv("LOCAL_NOTEBOOK_DOCKER_FALLBACK_PORT", "11435"))

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", f"http://localhost:{DOCKER_PRIMARY_PORT}")


def get_ollama_base_url() -> str:
    """Returns the currently active Ollama endpoint URL (host or Docker mapped port)."""
    return OLLAMA_BASE_URL


def set_ollama_base_url(url: str) -> None:
    """Updates the active Ollama endpoint URL dynamically at runtime."""
    global OLLAMA_BASE_URL
    OLLAMA_BASE_URL = url.rstrip("/")


DEFAULT_LOCAL_MODEL = os.getenv("LOCAL_NOTEBOOK_MODEL", "qwen3.5:4b")
LIGHT_LOCAL_MODEL = os.getenv(
    "LOCAL_NOTEBOOK_LIGHT_MODEL",
    "hf.co/prism-ml/Ternary-Bonsai-2-2B-gguf",
)


def load_user_settings(path: Path = SETTINGS_PATH) -> Dict[str, Any]:
    """Loads persisted user runtime preferences if present."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_user_settings(updates: Dict[str, Any], path: Path = SETTINGS_PATH) -> Dict[str, Any]:
    """Merges and persists user runtime preferences."""
    current = load_user_settings(path)
    current.update(updates)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


def get_local_model() -> str:
    """Returns the currently selected local LLM model name."""
    return DEFAULT_LOCAL_MODEL


def set_local_model(model: str) -> None:
    """Updates the active local LLM model name at runtime."""
    global DEFAULT_LOCAL_MODEL
    if model and model.strip():
        DEFAULT_LOCAL_MODEL = model.strip()


OLLAMA_EMBEDDING_MODEL = os.getenv("LOCAL_NOTEBOOK_EMBEDDING_MODEL", "nomic-embed-text")


def get_embedding_model() -> str:
    """Returns the currently active local embedding model name."""
    return OLLAMA_EMBEDDING_MODEL


def set_embedding_model(model: str) -> None:
    """Updates the active local embedding model name at runtime."""
    global OLLAMA_EMBEDDING_MODEL
    if model and model.strip():
        OLLAMA_EMBEDDING_MODEL = model.strip()


def apply_saved_settings() -> Dict[str, Any]:
    """Applies saved settings.json preferences when env vars do not override them."""
    saved = load_user_settings()
    if "llm_model" in saved and not os.getenv("LOCAL_NOTEBOOK_MODEL"):
        set_local_model(str(saved["llm_model"]))
    if "embed_model" in saved and not os.getenv("LOCAL_NOTEBOOK_EMBEDDING_MODEL"):
        set_embedding_model(str(saved["embed_model"]))
    if "runtime_mode" in saved and not os.getenv("LOCAL_NOTEBOOK_RUNTIME"):
        global RUNTIME_MODE
        RUNTIME_MODE = str(saved["runtime_mode"]).lower()
    return saved


apply_saved_settings()
OLLAMA_TIMEOUT = float(os.getenv("LOCAL_NOTEBOOK_LLM_TIMEOUT", "120"))
OLLAMA_EMBED_TIMEOUT = float(os.getenv("LOCAL_NOTEBOOK_EMBED_TIMEOUT", "30"))
EMBED_BATCH_SIZE = int(os.getenv("LOCAL_NOTEBOOK_EMBED_BATCH_SIZE", "32"))
CHUNK_SIZE = int(os.getenv("LOCAL_NOTEBOOK_CHUNK_SIZE", "600"))
CHUNK_OVERLAP = int(os.getenv("LOCAL_NOTEBOOK_CHUNK_OVERLAP", "100"))
HYBRID_DENSE_WEIGHT = float(os.getenv("LOCAL_NOTEBOOK_DENSE_WEIGHT", "0.65"))
HYBRID_SPARSE_WEIGHT = float(os.getenv("LOCAL_NOTEBOOK_SPARSE_WEIGHT", "0.35"))
MIN_DENSE_MATCH = float(os.getenv("LOCAL_NOTEBOOK_MIN_DENSE_MATCH", "0.60"))
LOCAL_ONLY = os.getenv("LOCAL_NOTEBOOK_LOCAL_ONLY", "1").lower() not in ("0", "false", "no")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "") if not LOCAL_ONLY else ""
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "") if not LOCAL_ONLY else ""

# Local TTS Voice Defaults (Edge-TTS)
VOICE_HOST_1 = os.getenv("VOICE_HOST_1", "en-US-GuyNeural")       # Analytical / Deep-diver
VOICE_HOST_2 = os.getenv("VOICE_HOST_2", "en-US-JennyNeural")     # Dynamic / Conversational

# Deep Research Agent Defaults
DEEP_RESEARCH_DEFAULT_DEPTH = os.getenv("LOCAL_NOTEBOOK_RESEARCH_DEPTH", "standard")
DEEP_RESEARCH_MAX_CHUNKS = int(os.getenv("LOCAL_NOTEBOOK_RESEARCH_MAX_CHUNKS", "18"))
DEEP_RESEARCH_ALLOW_WEB = os.getenv("LOCAL_NOTEBOOK_RESEARCH_WEB", "0").lower() in ("1", "true", "yes")
DEEP_RESEARCH_TIMEOUT = float(os.getenv("LOCAL_NOTEBOOK_DEEP_RESEARCH_TIMEOUT", str(OLLAMA_TIMEOUT)))
