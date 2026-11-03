"""Configuration management for local-notebook."""
import os
from pathlib import Path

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

# Local LLM Defaults
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
DEFAULT_LOCAL_MODEL = os.getenv("LOCAL_NOTEBOOK_MODEL", "llama3.2")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

# Local TTS Voice Defaults (Edge-TTS)
VOICE_HOST_1 = os.getenv("VOICE_HOST_1", "en-US-GuyNeural")       # Analytical / Deep-diver
VOICE_HOST_2 = os.getenv("VOICE_HOST_2", "en-US-JennyNeural")     # Dynamic / Conversational
