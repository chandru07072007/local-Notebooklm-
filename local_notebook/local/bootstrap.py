"""Pre-flight dependency checker and automatic installer for Local Notebook."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import requests

from local_notebook.config import (
    AUDIO_DIR,
    BASE_DIR,
    DB_PATH,
    DEFAULT_LOCAL_MODEL,
    OLLAMA_BASE_URL,
    OLLAMA_EMBEDDING_MODEL,
)
from local_notebook.local.storage import LocalStorage

ProgressCallback = Optional[Callable[[Dict[str, Any]], None]]

_WINDOWS_OLLAMA_CANDIDATES = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
    Path(os.environ.get("ProgramFiles", "")) / "Ollama" / "ollama.exe",
)


@dataclass
class SetupReport:
    """Snapshot of all local runtime prerequisites."""

    db_ready: bool = False
    db_path: str = str(DB_PATH)
    notebook_count: int = 0
    chunk_count: int = 0
    embedded_count: int = 0
    ollama_path: Optional[str] = None
    ollama_installed: bool = False
    ollama_running: bool = False
    available_models: List[str] = field(default_factory=list)
    llm_model: str = DEFAULT_LOCAL_MODEL
    embed_model: str = OLLAMA_EMBEDDING_MODEL
    llm_ready: bool = False
    embed_ready: bool = False
    errors: List[str] = field(default_factory=list)

    @property
    def all_ready(self) -> bool:
        return (
            self.db_ready
            and self.ollama_installed
            and self.ollama_running
            and self.llm_ready
            and self.embed_ready
        )


def _emit(on_progress: ProgressCallback, payload: Dict[str, Any]) -> None:
    if on_progress is not None:
        on_progress(payload)


def find_ollama_executable() -> Optional[str]:
    """Locates the Ollama binary on PATH or common Windows install locations."""
    found = shutil.which("ollama")
    if found:
        return found
    for candidate in _WINDOWS_OLLAMA_CANDIDATES:
        if candidate and candidate.exists():
            return str(candidate)
    return None


def model_matches(available_models: List[str], target: str) -> bool:
    """Checks whether `target` (or its default `:latest` tag) is pulled in Ollama."""
    target_base = target.split(":")[0]
    for name in available_models:
        if name == target:
            return True
        if ":" not in target and name.split(":")[0] == target_base:
            return True
    return False


def check_database(db_path: Path = DB_PATH) -> Dict[str, Any]:
    """Ensures storage folders and SQLite schema exist and are readable."""
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    storage = LocalStorage(db_path)
    with storage._get_connection() as conn:
        nb_count = conn.execute("SELECT COUNT(*) FROM notebooks").fetchone()[0]
        chunk_count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        embed_count = conn.execute(
            "SELECT COUNT(*) FROM chunk_embeddings WHERE model = ?",
            (OLLAMA_EMBEDDING_MODEL,),
        ).fetchone()[0]

    return {
        "db_ready": True,
        "db_path": str(db_path),
        "notebook_count": int(nb_count),
        "chunk_count": int(chunk_count),
        "embedded_count": int(embed_count),
    }


def query_ollama_models(base_url: str = OLLAMA_BASE_URL, timeout: float = 2.0) -> Optional[List[str]]:
    """Returns installed Ollama model names if the server is reachable, else None."""
    try:
        resp = requests.get(f"{base_url}/api/tags", timeout=timeout)
        if resp.status_code == 200:
            return [
                m.get("name", "")
                for m in resp.json().get("models", [])
                if m.get("name")
            ]
    except requests.exceptions.RequestException:
        return None
    return None


def inspect_environment(db_path: Path = DB_PATH, base_url: str = OLLAMA_BASE_URL) -> SetupReport:
    """Checks database, Ollama binary, running server, and required models."""
    report = SetupReport(db_path=str(db_path))
    try:
        db_info = check_database(db_path)
        report.db_ready = db_info["db_ready"]
        report.notebook_count = db_info["notebook_count"]
        report.chunk_count = db_info["chunk_count"]
        report.embedded_count = db_info["embedded_count"]
    except Exception as exc:
        report.errors.append(f"Database check failed: {exc}")

    report.ollama_path = find_ollama_executable()
    report.ollama_installed = report.ollama_path is not None

    models = query_ollama_models(base_url=base_url)
    if models is not None:
        report.ollama_running = True
        report.available_models = models
        report.llm_ready = model_matches(models, report.llm_model)
        report.embed_ready = model_matches(models, report.embed_model)

    return report


def start_ollama_server(
    ollama_path: Optional[str] = None,
    base_url: str = OLLAMA_BASE_URL,
    wait_seconds: float = 15.0,
) -> bool:
    """Starts `ollama serve` in the background if not already reachable."""
    if query_ollama_models(base_url=base_url) is not None:
        return True

    binary = ollama_path or find_ollama_executable()
    if not binary:
        return False

    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "DETACHED_PROCESS", 0
        )

    subprocess.Popen(
        [binary, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=creationflags,
    )

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if query_ollama_models(base_url=base_url, timeout=1.5) is not None:
            return True
        time.sleep(0.5)
    return False


def install_ollama_windows(on_progress: ProgressCallback = None) -> bool:
    """Installs Ollama on Windows using winget when available."""
    if os.name != "nt":
        return False

    winget = shutil.which("winget")
    if not winget:
        return False

    _emit(on_progress, {
        "stage": "install_ollama",
        "detail": "Installing Ollama via winget (this may take a few minutes)...",
        "percent": None,
    })

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        [
            winget,
            "install",
            "-e",
            "--id",
            "Ollama.Ollama",
            "--accept-source-agreements",
            "--accept-package-agreements",
        ],
        capture_output=True,
        text=True,
        creationflags=creationflags,
        timeout=600,
    )
    return proc.returncode == 0 and find_ollama_executable() is not None


def pull_ollama_model(
    model_name: str,
    base_url: str = OLLAMA_BASE_URL,
    on_progress: ProgressCallback = None,
) -> bool:
    """Pulls an Ollama model via /api/pull and streams progress updates."""
    _emit(on_progress, {
        "stage": "pull_model",
        "model": model_name,
        "detail": f"Downloading {model_name}...",
        "percent": 0.0,
    })

    try:
        with requests.post(
            f"{base_url}/api/pull",
            json={"name": model_name, "stream": True},
            stream=True,
            timeout=1800,
        ) as resp:
            if resp.status_code != 200:
                return False
            for line in resp.iter_lines(decode_unicode=True):
                if not line:
                    continue
                data = json.loads(line)
                if data.get("error"):
                    return False
                status = data.get("status", "downloading")
                completed = float(data.get("completed") or 0)
                total = float(data.get("total") or 0)
                percent = (completed / total * 100.0) if total > 0 else None
                detail = f"{model_name}: {status}"
                if percent is not None:
                    mb_done = completed / (1024 * 1024)
                    mb_total = total / (1024 * 1024)
                    detail = f"{model_name}: {status} ({mb_done:.0f}/{mb_total:.0f} MB, {percent:.0f}%)"
                _emit(on_progress, {
                    "stage": "pull_model",
                    "model": model_name,
                    "detail": detail,
                    "percent": percent,
                })
                if status == "success":
                    return True
    except (requests.exceptions.RequestException, ValueError):
        return False

    models = query_ollama_models(base_url=base_url) or []
    return model_matches(models, model_name)


def run_auto_setup(
    db_path: Path = DB_PATH,
    base_url: str = OLLAMA_BASE_URL,
    auto_install_ollama: bool = True,
    auto_pull_models: bool = True,
    on_progress: ProgressCallback = None,
) -> SetupReport:
    """Checks and automatically installs/starts DB, Ollama service, and required models."""
    _emit(on_progress, {
        "stage": "database",
        "detail": "Checking local SQLite database and folders...",
        "percent": 10.0,
    })
    report = inspect_environment(db_path=db_path, base_url=base_url)
    if not report.db_ready:
        return report

    if not report.ollama_installed and auto_install_ollama:
        installed = install_ollama_windows(on_progress=on_progress)
        if not installed:
            report.errors.append(
                "Ollama is not installed. Please install from https://ollama.com/download."
            )
            return report
        report.ollama_path = find_ollama_executable()
        report.ollama_installed = report.ollama_path is not None

    if report.ollama_installed and not report.ollama_running:
        _emit(on_progress, {
            "stage": "start_ollama",
            "detail": "Starting Ollama background service...",
            "percent": 25.0,
        })
        report.ollama_running = start_ollama_server(
            ollama_path=report.ollama_path,
            base_url=base_url,
        )
        if not report.ollama_running:
            report.errors.append("Ollama is installed but could not start on port 11434.")
            return report

    if report.ollama_running and auto_pull_models:
        models = query_ollama_models(base_url=base_url) or []
        if not model_matches(models, report.embed_model):
            if not pull_ollama_model(report.embed_model, base_url=base_url, on_progress=on_progress):
                report.errors.append(f"Failed to pull embedding model '{report.embed_model}'.")
        if not model_matches(models, report.llm_model):
            if not pull_ollama_model(report.llm_model, base_url=base_url, on_progress=on_progress):
                report.errors.append(f"Failed to pull LLM model '{report.llm_model}'.")

    final_report = inspect_environment(db_path=db_path, base_url=base_url)
    final_report.errors.extend(report.errors)
    _emit(on_progress, {
        "stage": "complete",
        "detail": "All local checks complete!" if final_report.all_ready else "Setup finished with warnings.",
        "percent": 100.0,
    })
    return final_report
