"""Configuration management for local-notebook."""
import os
import sys
from pathlib import Path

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
AUDIO_DIR = BASE_DIR / "podcasts"

# Ensure directories exist
BASE_DIR.mkdir(parents=True, exist_ok=True)
AUDIO_DIR.mkdir(parents=True, exist_ok=True)

# Google RPC endpoints
NOTEBOOKLM_BASE_URL = "https://notebooklm.google.com"
BATCHEXECUTE_URL = f"{NOTEBOOKLM_BASE_URL}/_/LabsTailwindUi/data/batchexecute"

# Local-only LLM defaults
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
DEFAULT_LOCAL_MODEL = os.getenv("LOCAL_NOTEBOOK_MODEL", "qwen2.5:7b")
OLLAMA_EMBEDDING_MODEL = os.getenv("LOCAL_NOTEBOOK_EMBEDDING_MODEL", "nomic-embed-text")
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
