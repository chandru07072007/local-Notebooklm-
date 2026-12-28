"""Pre-flight dependency checker and Docker-first auto-installer for Local Notebook."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from local_notebook import config as app_config
from local_notebook.config import (
    AUDIO_DIR,
    BASE_DIR,
    DB_PATH,
    DEFAULT_LOCAL_MODEL,
    DOCKER_CONTAINER_NAME,
    DOCKER_FALLBACK_PORT,
    DOCKER_OLLAMA_IMAGE,
    DOCKER_OLLAMA_VOLUME,
    DOCKER_PRIMARY_PORT,
    LIGHT_LOCAL_MODEL,
    OLLAMA_DOWNLOAD_URL,
    RUNTIME_MODE,
    load_user_settings,
    save_user_settings,
)
from local_notebook.local.storage import LocalStorage

ProgressCallback = Optional[Callable[[Dict[str, Any]], None]]

_WINDOWS_OLLAMA_CANDIDATES = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
    Path(os.environ.get("ProgramFiles", "")) / "Ollama" / "ollama.exe",
)

_WINDOWS_DOCKER_CLI_CANDIDATES = (
    Path(os.environ.get("ProgramFiles", "")) / "Docker" / "Docker" / "resources" / "bin" / "docker.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "DockerDesktop" / "resources" / "bin" / "docker.exe",
)

_WINDOWS_DOCKER_DESKTOP_CANDIDATES = (
    Path(os.environ.get("ProgramFiles", "")) / "Docker" / "Docker" / "Docker Desktop.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "DockerDesktop" / "Docker Desktop.exe",
)


@dataclass(frozen=True)
class RecommendedModel:
    """Curated starter chat model metadata shown when no local model is installed."""

    name: str
    provider: str
    context_window: str
    size_label: str
    speed_label: str
    license_name: str
    ollama_tag: str


RECOMMENDED_MODELS: Tuple[RecommendedModel, ...] = (
    RecommendedModel(
        name="Qwen3.5 4B Vision",
        provider="Alibaba",
        context_window="262K (1M)",
        size_label="4.3 GB",
        speed_label="~63 (Q4)",
        license_name="Apache 2.0",
        ollama_tag="qwen3.5:4b",
    ),
    RecommendedModel(
        name="Bonsai 2 2B 1.58-bit",
        provider="Prism ML",
        context_window="262K",
        size_label="1.3 GB",
        speed_label="~200+ (Ternary)",
        license_name="Apache 2.0",
        ollama_tag="hf.co/prism-ml/Ternary-Bonsai-2-2B-gguf",
    ),
    RecommendedModel(
        name="Bonsai 2 4B 1.58-bit",
        provider="Prism ML",
        context_window="262K",
        size_label="2.5 GB",
        speed_label="~155 (Ternary)",
        license_name="Apache 2.0",
        ollama_tag="hf.co/prism-ml/Ternary-Bonsai-2-4B-gguf",
    ),
    RecommendedModel(
        name="Bonsai 2 9B 1.58-bit",
        provider="Prism ML",
        context_window="262K",
        size_label="3.5 GB",
        speed_label="~87 (Ternary)",
        license_name="Apache 2.0",
        ollama_tag="hf.co/prism-ml/Ternary-Bonsai-2-9B-gguf",
    ),
    RecommendedModel(
        name="Ministral 3 3B Vision",
        provider="Mistral AI",
        context_window="256K",
        size_label="6.4 GB",
        speed_label="~65 (Q4)",
        license_name="Apache 2.0",
        ollama_tag="ministral-3:3b",
    ),
    RecommendedModel(
        name="Gemma 3 4B Vision",
        provider="Google",
        context_window="128K",
        size_label="5.2 GB",
        speed_label="~53 (QAT)",
        license_name="Gemma Terms",
        ollama_tag="gemma3:4b-it-qat",
    ),
)


@dataclass
class SetupReport:
    """Snapshot of all local runtime prerequisites (DB, Docker/Ollama, models)."""

    runtime_mode: str = RUNTIME_MODE
    db_ready: bool = False
    db_path: str = str(DB_PATH)
    notebook_count: int = 0
    chunk_count: int = 0
    embedded_count: int = 0
    docker_path: Optional[str] = None
    docker_installed: bool = False
    docker_running: bool = False
    container_name: str = DOCKER_CONTAINER_NAME
    container_exists: bool = False
    container_running: bool = False
    ollama_url: str = app_config.get_ollama_base_url()
    ollama_path: Optional[str] = None
    ollama_installed: bool = False
    ollama_running: bool = False
    available_models: List[str] = field(default_factory=list)
    detected_llms: List[str] = field(default_factory=list)
    detected_embeds: List[str] = field(default_factory=list)
    llm_model: str = field(default_factory=app_config.get_local_model)
    embed_model: str = field(default_factory=app_config.get_embedding_model)
    llm_ready: bool = False
    embed_ready: bool = False
    reused_existing_llm: bool = False
    reused_existing_embed: bool = False
    errors: List[str] = field(default_factory=list)

    @property
    def has_multiple_llms(self) -> bool:
        return len(self.detected_llms) >= 2

    @property
    def all_ready(self) -> bool:
        if self.runtime_mode == "docker":
            return (
                self.db_ready
                and self.docker_installed
                and self.docker_running
                and self.container_running
                and self.ollama_running
                and self.llm_ready
                and self.embed_ready
            )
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


def _no_window_flags() -> int:
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def find_ollama_executable() -> Optional[str]:
    """Locates the native Ollama binary if present."""
    found = shutil.which("ollama")
    if found:
        return found
    for candidate in _WINDOWS_OLLAMA_CANDIDATES:
        if candidate and candidate.exists():
            return str(candidate)
    return None


def find_docker_executable() -> Optional[str]:
    """Locates the Docker CLI binary on PATH or standard Windows install locations."""
    found = shutil.which("docker")
    if found:
        return found
    for candidate in _WINDOWS_DOCKER_CLI_CANDIDATES:
        if candidate and candidate.exists():
            return str(candidate)
    return None


def find_docker_desktop_app() -> Optional[str]:
    """Locates Docker Desktop GUI executable on Windows."""
    for candidate in _WINDOWS_DOCKER_DESKTOP_CANDIDATES:
        if candidate and candidate.exists():
            return str(candidate)
    return None


def is_docker_running(docker_path: Optional[str] = None, timeout: float = 5.0) -> bool:
    """Checks whether the Docker daemon is responsive."""
    binary = docker_path or find_docker_executable()
    if not binary:
        return False
    try:
        proc = subprocess.run(
            [binary, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            creationflags=_no_window_flags(),
            timeout=timeout,
        )
        return proc.returncode == 0
    except (subprocess.SubprocessError, OSError):
        return False


def is_port_free(port: int, host: str = "127.0.0.1") -> bool:
    """Checks whether a TCP port is currently free to bind."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        if sock.connect_ex((host, port)) == 0:
            return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def inspect_docker_container(
    docker_path: Optional[str] = None,
    container_name: str = DOCKER_CONTAINER_NAME,
) -> Tuple[bool, bool, Optional[int]]:
    """Returns (exists, running, mapped_host_port) for the managed Ollama container."""
    binary = docker_path or find_docker_executable()
    if not binary:
        return False, False, None

    try:
        proc = subprocess.run(
            [binary, "inspect", container_name],
            capture_output=True,
            text=True,
            creationflags=_no_window_flags(),
            timeout=5,
        )
        if proc.returncode != 0:
            return False, False, None
        info = json.loads(proc.stdout)[0]
    except (subprocess.SubprocessError, ValueError, IndexError, OSError):
        return False, False, None

    running = bool((info.get("State") or {}).get("Running"))
    mapped_port: Optional[int] = None
    ports = (info.get("NetworkSettings") or {}).get("Ports") or {}
    bindings = ports.get("11434/tcp") or (
        ((info.get("HostConfig") or {}).get("PortBindings") or {}).get("11434/tcp")
    )
    if bindings and isinstance(bindings, list):
        host_port = bindings[0].get("HostPort")
        if host_port and str(host_port).isdigit():
            mapped_port = int(host_port)
    return True, running, mapped_port


_EMBEDDING_MODEL_HINTS = (
    "nomic-embed",
    "mxbai-embed",
    "bge-",
    "all-minilm",
    "snowflake-arctic-embed",
    "embeddinggemma",
    "paraphrase",
    "embed",
)

_LLM_PRIORITY = (
    "qwen3.5:4b",
    "hf.co/prism-ml/Ternary-Bonsai-2-9B-gguf",
    "hf.co/prism-ml/Ternary-Bonsai-2-4B-gguf",
    "hf.co/prism-ml/Ternary-Bonsai-2-2B-gguf",
    "ministral-3:3b",
    "gemma3:4b-it-qat",
    "qwen2.5:7b",
    "qwen2.5:3b",
    "qwen2.5",
    "qwen3",
    "llama3.2",
    "llama3.1",
    "llama3",
    "gemma2",
    "gemma3",
    "mistral",
    "phi4",
    "phi3",
    "deepseek",
)

_EMBED_PRIORITY = (
    "nomic-embed-text",
    "mxbai-embed-large",
    "bge-m3",
    "all-minilm",
    "snowflake-arctic-embed",
)


def get_recommended_models() -> Tuple[RecommendedModel, ...]:
    """Returns the curated starter chat models recommended when none are installed."""
    return RECOMMENDED_MODELS


def find_recommended_model(tag: str) -> Optional[RecommendedModel]:
    """Finds metadata for a recommended model tag (case-insensitive)."""
    lowered = tag.strip().lower()
    lowered_base = lowered.split(":")[0]
    for item in RECOMMENDED_MODELS:
        item_lower = item.ollama_tag.lower()
        if item_lower == lowered or (":" not in item_lower and item_lower == lowered_base):
            return item
    return None


def format_recommended_model_label(item: RecommendedModel) -> str:
    """Formats a human-readable display string for a recommended starter model."""
    return (
        f"{item.name}  ({item.provider}, {item.size_label}, "
        f"{item.context_window} ctx, {item.speed_label}, {item.license_name})"
    )


def is_embedding_model_name(name: str) -> bool:
    """Returns True when an Ollama model name belongs to an embedding model family."""
    lowered = name.lower()
    return any(hint in lowered for hint in _EMBEDDING_MODEL_HINTS)


def classify_ollama_models(available_models: List[str]) -> Tuple[List[str], List[str]]:
    """Splits installed Ollama models into (chat_llms, embedding_models)."""
    llms: List[str] = []
    embeds: List[str] = []
    for name in available_models:
        if not name:
            continue
        if is_embedding_model_name(name):
            embeds.append(name)
        else:
            llms.append(name)
    return llms, embeds


def resolve_installed_model(available_models: List[str], target: str) -> Optional[str]:
    """Returns the canonical installed tag matching `target` (case-insensitive)."""
    target_clean = target.strip().lower()
    if not target_clean:
        return None
    target_base = target_clean.split(":")[0]
    for name in available_models:
        if name.lower() == target_clean:
            return name
    if ":" not in target_clean:
        for name in available_models:
            if name.lower().split(":")[0] == target_base:
                return name
    return None


def _pick_by_priority(candidates: List[str], preferred: Optional[str], priorities: Tuple[str, ...]) -> Optional[str]:
    if not candidates:
        return None
    if preferred:
        resolved = resolve_installed_model(candidates, preferred)
        if resolved:
            return resolved
    for prefix in priorities:
        prefix_lower = prefix.lower()
        for name in candidates:
            name_lower = name.lower()
            if (
                name_lower == prefix_lower
                or name_lower.startswith(f"{prefix_lower}:")
                or name_lower.split(":")[0] == prefix_lower
            ):
                return name
    return candidates[0]


def pick_best_system_models(
    available_models: List[str],
    preferred_llm: Optional[str] = None,
    preferred_embed: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Selects the best installed chat LLM and embedding model on the system."""
    llms, embeds = classify_ollama_models(available_models)
    best_llm = _pick_by_priority(llms, preferred_llm, _LLM_PRIORITY)
    best_embed = _pick_by_priority(embeds, preferred_embed, _EMBED_PRIORITY)
    return best_llm, best_embed


def model_matches(available_models: List[str], target: str) -> bool:
    """Checks whether `target` (or its default `:latest` tag) is pulled in Ollama."""
    return resolve_installed_model(available_models, target) is not None


def check_database(db_path: Path = DB_PATH) -> Dict[str, Any]:
    """Ensures storage folders and SQLite schema exist and are readable."""
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    embed_model = app_config.get_embedding_model()
    storage = LocalStorage(db_path)
    with storage._get_connection() as conn:
        nb_count = conn.execute("SELECT COUNT(*) FROM notebooks").fetchone()[0]
        chunk_count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        embed_count = conn.execute(
            "SELECT COUNT(*) FROM chunk_embeddings WHERE model = ?",
            (embed_model,),
        ).fetchone()[0]

    return {
        "db_ready": True,
        "db_path": str(db_path),
        "notebook_count": int(nb_count),
        "chunk_count": int(chunk_count),
        "embedded_count": int(embed_count),
    }


def query_ollama_models(
    base_url: Optional[str] = None,
    timeout: float = 2.0,
) -> Optional[List[str]]:
    """Returns installed Ollama model names if the server is reachable, else None."""
    target_url = (base_url or app_config.get_ollama_base_url()).rstrip("/")
    try:
        resp = requests.get(f"{target_url}/api/tags", timeout=timeout)
        if resp.status_code == 200:
            return [
                m.get("name", "")
                for m in resp.json().get("models", [])
                if m.get("name")
            ]
    except requests.exceptions.RequestException:
        return None
    return None


def detect_gpu_vram_gb() -> Optional[float]:
    """Returns dedicated NVIDIA GPU VRAM in GB if nvidia-smi is available, else None."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return None
    try:
        proc = subprocess.run(
            [smi, "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            creationflags=_no_window_flags(),
            timeout=3,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            mb = max(float(line.strip()) for line in proc.stdout.splitlines() if line.strip())
            return round(mb / 1024.0, 1)
    except (subprocess.SubprocessError, ValueError, OSError):
        pass
    return None


def recommended_local_model() -> Tuple[str, str]:
    """Recommends a starter model from the curated catalog based on GPU VRAM."""
    vram_gb = detect_gpu_vram_gb()
    if vram_gb is not None and vram_gb >= 5.5:
        model_id = app_config.get_local_model() if os.getenv("LOCAL_NOTEBOOK_MODEL") else DEFAULT_LOCAL_MODEL
        meta = find_recommended_model(model_id)
        if meta is not None:
            return (
                model_id,
                f"Standard ({meta.name}, {meta.size_label}, {meta.context_window} ctx) — {vram_gb:.1f} GB GPU detected",
            )
        return (
            model_id,
            f"Standard ({model_id}) — {vram_gb:.1f} GB GPU detected",
        )
    light_id = LIGHT_LOCAL_MODEL
    meta = find_recommended_model(light_id)
    if meta is not None:
        return (
            light_id,
            f"Light & Fast ({meta.name}, {meta.size_label}, {meta.speed_label}) — recommended for laptop / CPU",
        )
    return (
        light_id,
        f"Light & Fast ({light_id}) — recommended for laptop / CPU",
    )


def _apply_detected_models(
    report: SetupReport,
    models: List[str],
    allow_adopt_llm: bool,
    allow_adopt_embed: bool,
) -> None:
    report.ollama_running = True
    report.available_models = models
    llms, embeds = classify_ollama_models(models)
    report.detected_llms = llms
    report.detected_embeds = embeds

    if allow_adopt_llm and not model_matches(models, report.llm_model) and llms:
        picked_llm, _ = pick_best_system_models(models, preferred_llm=report.llm_model)
        if picked_llm:
            report.llm_model = picked_llm
            report.reused_existing_llm = True
            app_config.set_local_model(picked_llm)

    if allow_adopt_embed and not model_matches(models, report.embed_model) and embeds:
        _, picked_embed = pick_best_system_models(models, preferred_embed=report.embed_model)
        if picked_embed:
            report.embed_model = picked_embed
            report.reused_existing_embed = True
            app_config.set_embedding_model(picked_embed)

    report.llm_ready = model_matches(models, report.llm_model)
    report.embed_ready = model_matches(models, report.embed_model)


def inspect_environment(
    db_path: Path = DB_PATH,
    base_url: Optional[str] = None,
    runtime_mode: str = RUNTIME_MODE,
    llm_model: Optional[str] = None,
    embed_model: Optional[str] = None,
    adopt_existing_models: bool = True,
) -> SetupReport:
    """Checks database, Docker/Ollama runtime, installed system models, and readiness."""
    active_url = (base_url or app_config.get_ollama_base_url()).rstrip("/")
    selected_llm = llm_model or app_config.get_local_model()
    selected_embed = embed_model or app_config.get_embedding_model()
    report = SetupReport(
        runtime_mode=runtime_mode,
        db_path=str(db_path),
        ollama_url=active_url,
        llm_model=selected_llm,
        embed_model=selected_embed,
    )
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

    if runtime_mode == "docker":
        report.docker_path = find_docker_executable()
        report.docker_installed = report.docker_path is not None
        if report.docker_installed:
            report.docker_running = is_docker_running(report.docker_path)
            if report.docker_running:
                exists, running, mapped_port = inspect_docker_container(
                    report.docker_path, report.container_name
                )
                report.container_exists = exists
                report.container_running = running
                if mapped_port and base_url is None:
                    active_url = f"http://localhost:{mapped_port}"
                    app_config.set_ollama_base_url(active_url)
                    report.ollama_url = active_url

        if report.container_running:
            models = query_ollama_models(base_url=active_url)
            if models is not None:
                _apply_detected_models(
                    report,
                    models,
                    allow_adopt_llm=adopt_existing_models and llm_model is None,
                    allow_adopt_embed=adopt_existing_models and embed_model is None,
                )
    else:
        models = query_ollama_models(base_url=active_url)
        if models is not None:
            _apply_detected_models(
                report,
                models,
                allow_adopt_llm=adopt_existing_models and llm_model is None,
                allow_adopt_embed=adopt_existing_models and embed_model is None,
            )

    return report


def _stream_command(
    cmd: List[str],
    stage: str,
    on_progress: ProgressCallback = None,
    timeout: int = 900,
) -> int:
    """Runs a subprocess and streams CR/LF-delimited output lines into `on_progress`."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
        creationflags=_no_window_flags(),
    )
    deadline = time.monotonic() + timeout
    last_emit = 0.0
    if proc.stdout is not None:
        buf = bytearray()
        while True:
            ch = proc.stdout.read(1)
            if not ch:
                break
            if ch in (b"\n", b"\r"):
                line = buf.decode("utf-8", errors="replace").strip()
                buf.clear()
                if line and not set(line) <= set("-\\|/ "):
                    now = time.monotonic()
                    is_progress_tick = ch == b"\r" and ("Downloading" in line or "Extracting" in line)
                    if not is_progress_tick or (now - last_emit) >= 1.5:
                        last_emit = now
                        _emit(on_progress, {
                            "stage": stage,
                            "detail": line[:95],
                            "log": f"  {line}",
                            "level": "info",
                            "percent": None,
                        })
            else:
                buf.extend(ch)
            if time.monotonic() > deadline:
                proc.kill()
                _emit(on_progress, {
                    "stage": stage,
                    "detail": "Command timed out.",
                    "log": f"[ERR] Command timed out after {timeout}s: {' '.join(cmd)}",
                    "level": "err",
                    "percent": None,
                })
                return 1
        if buf:
            line = buf.decode("utf-8", errors="replace").strip()
            if line:
                _emit(on_progress, {
                    "stage": stage,
                    "detail": line[:95],
                    "log": f"  {line}",
                    "level": "info",
                    "percent": None,
                })

    rc = proc.wait(timeout=30)
    if rc != 0:
        _emit(on_progress, {
            "stage": stage,
            "detail": f"Command exited with code {rc}",
            "log": f"[ERR] Command failed (exit {rc}): {' '.join(cmd)}",
            "level": "err",
            "percent": None,
        })
    return rc


def install_docker_desktop_windows(on_progress: ProgressCallback = None) -> bool:
    """Installs Docker Desktop on Windows via winget."""
    if os.name != "nt":
        return False

    winget = shutil.which("winget")
    if not winget:
        _emit(on_progress, {
            "stage": "install_docker",
            "detail": "winget not found on PATH.",
            "log": "[ERR] winget.exe not found. Install Docker Desktop from https://www.docker.com/products/docker-desktop/",
            "level": "err",
            "percent": None,
        })
        return False

    cmd = [
        winget,
        "install",
        "-e",
        "--id",
        "Docker.DockerDesktop",
        "--accept-source-agreements",
        "--accept-package-agreements",
    ]
    _emit(on_progress, {
        "stage": "install_docker",
        "detail": "Installing Docker Desktop via winget...",
        "log": f"$ {' '.join(cmd)}",
        "level": "cmd",
        "percent": None,
    })

    rc = _stream_command(cmd, stage="install_docker", on_progress=on_progress, timeout=900)
    exe = find_docker_executable()
    if rc == 0 and exe:
        _emit(on_progress, {
            "stage": "install_docker",
            "detail": f"Installed Docker CLI: {exe}",
            "log": f"[OK] Docker binary installed: {exe}",
            "level": "ok",
            "percent": 20.0,
        })
        return True
    return False


def start_docker_desktop_windows(
    docker_path: Optional[str] = None,
    wait_seconds: float = 45.0,
    on_progress: ProgressCallback = None,
) -> bool:
    """Starts Docker Desktop on Windows and waits for the Docker engine."""
    binary = docker_path or find_docker_executable()
    if is_docker_running(binary):
        return True

    desktop_exe = find_docker_desktop_app()
    if not desktop_exe:
        return False

    _emit(on_progress, {
        "stage": "start_docker",
        "detail": "Starting Docker Desktop...",
        "log": f'$ start "{desktop_exe}"',
        "level": "cmd",
        "percent": 20.0,
    })
    subprocess.Popen(
        [desktop_exe],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=_no_window_flags(),
    )

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if is_docker_running(binary):
            _emit(on_progress, {
                "stage": "start_docker",
                "detail": "Docker engine is running.",
                "log": "[OK] Docker daemon ready",
                "level": "ok",
                "percent": 25.0,
            })
            return True
        time.sleep(1.5)
    return False


def _choose_docker_port() -> int:
    if is_port_free(DOCKER_PRIMARY_PORT):
        return DOCKER_PRIMARY_PORT
    return DOCKER_FALLBACK_PORT


def _wait_for_ollama_api(
    base_url: str,
    wait_seconds: float = 45.0,
    on_progress: ProgressCallback = None,
    stage: str = "container",
) -> bool:
    deadline = time.monotonic() + wait_seconds
    started = time.monotonic()
    last_log = 0.0
    while time.monotonic() < deadline:
        if query_ollama_models(base_url=base_url, timeout=1.5) is not None:
            return True
        elapsed = int(time.monotonic() - started)
        if on_progress is not None and elapsed >= 3 and (elapsed - last_log) >= 5:
            last_log = elapsed
            _emit(on_progress, {
                "stage": stage,
                "detail": f"Waiting for Ollama API at {base_url} ({elapsed}s)...",
                "log": f"  [WAIT] Waiting for Ollama API at {base_url} ({elapsed}s)...",
                "level": "info",
                "percent": 36.0,
            })
        time.sleep(0.5)
    return False


def ensure_docker_ollama_container(
    docker_path: Optional[str] = None,
    on_progress: ProgressCallback = None,
) -> Optional[str]:
    """Pulls/creates/starts the managed `local-notebook-ollama` container and returns its URL."""
    binary = docker_path or find_docker_executable()
    if not binary:
        return None

    exists, running, mapped_port = inspect_docker_container(binary, DOCKER_CONTAINER_NAME)
    if exists and running and mapped_port:
        url = f"http://localhost:{mapped_port}"
        if _wait_for_ollama_api(url, wait_seconds=10.0):
            app_config.set_ollama_base_url(url)
            _emit(on_progress, {
                "stage": "container",
                "detail": f"Docker Ollama running at {url}",
                "log": f"[OK] Container '{DOCKER_CONTAINER_NAME}' running at {url}",
                "level": "ok",
                "percent": 35.0,
            })
            return url

    if exists and not running:
        start_cmd = [binary, "start", DOCKER_CONTAINER_NAME]
        _emit(on_progress, {
            "stage": "container",
            "detail": f"Starting container {DOCKER_CONTAINER_NAME}...",
            "log": f"$ {' '.join(start_cmd)}",
            "level": "cmd",
            "percent": 30.0,
        })
        proc = subprocess.run(
            start_cmd,
            capture_output=True,
            text=True,
            creationflags=_no_window_flags(),
            timeout=30,
        )
        if proc.returncode == 0:
            port = mapped_port or DOCKER_PRIMARY_PORT
            url = f"http://localhost:{port}"
            if _wait_for_ollama_api(url, wait_seconds=15.0):
                app_config.set_ollama_base_url(url)
                _emit(on_progress, {
                    "stage": "container",
                    "detail": f"Started {DOCKER_CONTAINER_NAME} at {url}",
                    "log": f"[OK] Container '{DOCKER_CONTAINER_NAME}' active at {url}",
                    "level": "ok",
                    "percent": 35.0,
                })
                return url
        else:
            # Remove stopped container if its port conflicted, then recreate on fallback port.
            subprocess.run(
                [binary, "rm", "-f", DOCKER_CONTAINER_NAME],
                capture_output=True,
                creationflags=_no_window_flags(),
                timeout=15,
            )

    host_port = _choose_docker_port()
    if host_port != DOCKER_PRIMARY_PORT:
        _emit(on_progress, {
            "stage": "container",
            "detail": f"Port {DOCKER_PRIMARY_PORT} busy; using Docker port {host_port}",
            "log": f"[INFO] Port {DOCKER_PRIMARY_PORT} is already in use; binding Docker Ollama to port {host_port}",
            "level": "warn",
            "percent": 28.0,
        })

    # Ensure image is pulled with live progress.
    img_check = subprocess.run(
        [binary, "image", "inspect", DOCKER_OLLAMA_IMAGE],
        capture_output=True,
        creationflags=_no_window_flags(),
        timeout=10,
    )
    if img_check.returncode != 0:
        pull_cmd = [binary, "pull", DOCKER_OLLAMA_IMAGE]
        _emit(on_progress, {
            "stage": "container",
            "detail": f"Pulling Docker image {DOCKER_OLLAMA_IMAGE}...",
            "log": f"$ {' '.join(pull_cmd)}",
            "level": "cmd",
            "percent": 30.0,
        })
        if _stream_command(pull_cmd, stage="container", on_progress=on_progress, timeout=900) != 0:
            return None

    base_run_cmd = [
        binary,
        "run",
        "-d",
        "--name",
        DOCKER_CONTAINER_NAME,
        "--restart",
        "unless-stopped",
        "-p",
        f"{host_port}:11434",
        "-v",
        f"{DOCKER_OLLAMA_VOLUME}:/root/.ollama",
    ]
    gpu_cmd = base_run_cmd + ["--gpus", "all", DOCKER_OLLAMA_IMAGE]
    cpu_cmd = base_run_cmd + [DOCKER_OLLAMA_IMAGE]

    _emit(on_progress, {
        "stage": "container",
        "detail": f"Starting {DOCKER_CONTAINER_NAME} on port {host_port}...",
        "log": f"$ {' '.join(gpu_cmd)}",
        "level": "cmd",
        "percent": 32.0,
    })
    proc = subprocess.run(
        gpu_cmd,
        capture_output=True,
        text=True,
        creationflags=_no_window_flags(),
        timeout=30,
    )
    if proc.returncode != 0:
        subprocess.run(
            [binary, "rm", "-f", DOCKER_CONTAINER_NAME],
            capture_output=True,
            creationflags=_no_window_flags(),
            timeout=15,
        )
        _emit(on_progress, {
            "stage": "container",
            "detail": "NVIDIA Docker runtime unavailable; starting in CPU mode...",
            "log": f"[INFO] GPU passthrough unavailable; retrying without --gpus all\n$ {' '.join(cpu_cmd)}",
            "level": "warn",
            "percent": 33.0,
        })
        proc = subprocess.run(
            cpu_cmd,
            capture_output=True,
            text=True,
            creationflags=_no_window_flags(),
            timeout=30,
        )
        if proc.returncode != 0:
            _emit(on_progress, {
                "stage": "container",
                "detail": "Failed to start Ollama Docker container.",
                "log": f"[ERR] docker run failed: {proc.stderr.strip()}",
                "level": "err",
                "percent": None,
            })
            return None

    url = f"http://localhost:{host_port}"
    _emit(on_progress, {
        "stage": "container",
        "detail": f"Booting Ollama inside container at {url}...",
        "log": f"[WAIT] Starting Ollama HTTP server inside '{DOCKER_CONTAINER_NAME}' at {url}...",
        "level": "info",
        "percent": 35.0,
    })
    if _wait_for_ollama_api(url, wait_seconds=45.0, on_progress=on_progress, stage="container"):
        app_config.set_ollama_base_url(url)
        _emit(on_progress, {
            "stage": "container",
            "detail": f"Docker Ollama ready at {url}",
            "log": f"[OK] Container '{DOCKER_CONTAINER_NAME}' (volume: {DOCKER_OLLAMA_VOLUME}) active at {url}",
            "level": "ok",
            "percent": 40.0,
        })
        return url

    logs_proc = subprocess.run(
        [binary, "logs", "--tail", "15", DOCKER_CONTAINER_NAME],
        capture_output=True,
        text=True,
        creationflags=_no_window_flags(),
        timeout=10,
    )
    tail_logs = (logs_proc.stdout or logs_proc.stderr or "").strip()
    _emit(on_progress, {
        "stage": "container",
        "detail": f"Ollama API did not respond at {url}.",
        "log": f"[ERR] Container '{DOCKER_CONTAINER_NAME}' started but did not respond at {url}/api/tags."
        + (f"\n{tail_logs}" if tail_logs else ""),
        "level": "err",
        "percent": None,
    })
    return None


def start_ollama_server(
    ollama_path: Optional[str] = None,
    base_url: Optional[str] = None,
    wait_seconds: float = 15.0,
) -> bool:
    """Starts native `ollama serve` in the background if not already reachable."""
    target_url = (base_url or app_config.get_ollama_base_url()).rstrip("/")
    if query_ollama_models(base_url=target_url) is not None:
        return True

    binary = ollama_path or find_ollama_executable()
    if not binary:
        return False

    creationflags = _no_window_flags()
    if os.name == "nt":
        creationflags |= getattr(subprocess, "DETACHED_PROCESS", 0)

    subprocess.Popen(
        [binary, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    return _wait_for_ollama_api(target_url, wait_seconds=wait_seconds)


def _download_and_run_ollama_setup(on_progress: ProgressCallback = None) -> bool:
    """Downloads official OllamaSetup.exe directly and runs silent installation."""
    installer_path = Path(tempfile.gettempdir()) / "OllamaSetup.exe"
    _emit(on_progress, {
        "stage": "install_ollama",
        "detail": f"Downloading {OLLAMA_DOWNLOAD_URL}...",
        "log": f"$ download {OLLAMA_DOWNLOAD_URL} -> {installer_path}",
        "level": "cmd",
        "percent": 16.0,
    })

    try:
        with requests.get(OLLAMA_DOWNLOAD_URL, stream=True, timeout=600) as resp:
            if resp.status_code != 200:
                _emit(on_progress, {
                    "stage": "install_ollama",
                    "detail": f"Failed to download OllamaSetup.exe (HTTP {resp.status_code})",
                    "log": f"[ERR] HTTP {resp.status_code} downloading {OLLAMA_DOWNLOAD_URL}",
                    "level": "err",
                    "percent": None,
                })
                return False
            total = int(resp.headers.get("content-length") or 0)
            downloaded = 0
            last_pct = -1
            with open(installer_path, "wb") as out_file:
                for chunk in resp.iter_content(chunk_size=1024 * 256):
                    if not chunk:
                        continue
                    out_file.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = int(downloaded * 100 / total)
                        if pct >= last_pct + 5 or pct == 100:
                            last_pct = pct
                            mb_done = downloaded / (1024 * 1024)
                            mb_total = total / (1024 * 1024)
                            _emit(on_progress, {
                                "stage": "install_ollama",
                                "detail": f"OllamaSetup.exe: {mb_done:.0f}/{mb_total:.0f} MB ({pct}%)",
                                "log": f"  [DL] OllamaSetup.exe ({mb_done:.0f}/{mb_total:.0f} MB, {pct}%)",
                                "level": "info",
                                "percent": 16.0 + 0.06 * pct,
                            })
    except (requests.exceptions.RequestException, OSError) as exc:
        _emit(on_progress, {
            "stage": "install_ollama",
            "detail": f"Download error: {exc}",
            "log": f"[ERR] Could not download OllamaSetup.exe: {exc}",
            "level": "err",
            "percent": None,
        })
        return False

    install_cmd = [str(installer_path), "/VERYSILENT", "/NORESTART"]
    _emit(on_progress, {
        "stage": "install_ollama",
        "detail": "Running OllamaSetup.exe silently...",
        "log": f"$ {' '.join(install_cmd)}",
        "level": "cmd",
        "percent": 22.0,
    })
    proc = subprocess.run(
        install_cmd,
        capture_output=True,
        text=True,
        creationflags=_no_window_flags(),
        timeout=600,
    )
    exe = _wait_for_ollama_binary(wait_seconds=12.0)
    if proc.returncode == 0 and exe:
        _emit(on_progress, {
            "stage": "install_ollama",
            "detail": f"Installed {exe}",
            "log": f"[OK] Installed Ollama binary: {exe}",
            "level": "ok",
            "percent": 24.0,
        })
        return True

    _emit(on_progress, {
        "stage": "install_ollama",
        "detail": "Opening Ollama installer window — please click Install to continue...",
        "log": f"[WARN] Silent install returned {proc.returncode}; launching interactive {installer_path}",
        "level": "warn",
        "percent": 22.0,
    })
    interactive_proc = subprocess.run(
        [str(installer_path)],
        creationflags=_no_window_flags(),
        timeout=600,
    )
    exe = _wait_for_ollama_binary(wait_seconds=12.0)
    if interactive_proc.returncode == 0 and exe:
        _emit(on_progress, {
            "stage": "install_ollama",
            "detail": f"Installed {exe}",
            "log": f"[OK] Installed Ollama binary: {exe}",
            "level": "ok",
            "percent": 24.0,
        })
        return True

    _emit(on_progress, {
        "stage": "install_ollama",
        "detail": f"OllamaSetup.exe failed (exit {interactive_proc.returncode}).",
        "log": f"[ERR] OllamaSetup.exe exited with code {interactive_proc.returncode}",
        "level": "err",
        "percent": None,
    })
    return False


def _wait_for_ollama_binary(wait_seconds: float = 12.0) -> Optional[str]:
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        found = find_ollama_executable()
        if found:
            return found
        time.sleep(0.5)
    return find_ollama_executable()


def install_ollama_windows(on_progress: ProgressCallback = None) -> bool:
    """Installs native Ollama via winget, with direct OllamaSetup.exe fallback."""
    if os.name != "nt":
        return False

    winget = shutil.which("winget")
    if winget:
        cmd = [
            winget,
            "install",
            "-e",
            "--id",
            "Ollama.Ollama",
            "--accept-source-agreements",
            "--accept-package-agreements",
        ]
        _emit(on_progress, {
            "stage": "install_ollama",
            "detail": "Installing Ollama via winget (OllamaSetup.exe)...",
            "log": f"$ {' '.join(cmd)}",
            "level": "cmd",
            "percent": 16.0,
        })

        rc = _stream_command(cmd, stage="install_ollama", on_progress=on_progress, timeout=600)
        exe = find_ollama_executable()
        if rc == 0 and exe:
            _emit(on_progress, {
                "stage": "install_ollama",
                "detail": f"Installed {exe}",
                "log": f"[OK] Installed Ollama binary: {exe}",
                "level": "ok",
                "percent": 24.0,
            })
            return True

        _emit(on_progress, {
            "stage": "install_ollama",
            "detail": "winget unavailable/failed; falling back to direct OllamaSetup.exe download...",
            "log": "[WARN] winget install did not complete; downloading OllamaSetup.exe directly...",
            "level": "warn",
            "percent": 16.0,
        })
    else:
        _emit(on_progress, {
            "stage": "install_ollama",
            "detail": "winget not found; downloading OllamaSetup.exe directly...",
            "log": "[INFO] winget.exe not found; using direct OllamaSetup.exe download",
            "level": "info",
            "percent": 16.0,
        })

    return _download_and_run_ollama_setup(on_progress=on_progress)


def pull_ollama_model(
    model_name: str,
    base_url: Optional[str] = None,
    on_progress: ProgressCallback = None,
    progress_range: Tuple[float, float] = (40.0, 98.0),
) -> bool:
    """Pulls an Ollama model via /api/pull and streams file/digest progress updates."""
    target_url = (base_url or app_config.get_ollama_base_url()).rstrip("/")
    pct_start, pct_end = progress_range
    _emit(on_progress, {
        "stage": "pull_model",
        "model": model_name,
        "detail": f"Downloading {model_name}...",
        "log": f"$ ollama pull {model_name}  ({target_url})",
        "level": "cmd",
        "percent": pct_start,
    })

    last_logged_key: Optional[tuple] = None
    last_log_time = 0.0
    try:
        with requests.post(
            f"{target_url}/api/pull",
            json={"name": model_name, "stream": True},
            stream=True,
            timeout=1800,
        ) as resp:
            if resp.status_code != 200:
                _emit(on_progress, {
                    "stage": "pull_model",
                    "model": model_name,
                    "detail": f"Failed to pull {model_name} (HTTP {resp.status_code})",
                    "log": f"[ERR] /api/pull returned HTTP {resp.status_code} for {model_name}",
                    "level": "err",
                    "percent": None,
                })
                return False
            for line in resp.iter_lines(decode_unicode=True):
                if not line:
                    continue
                data = json.loads(line)
                if data.get("error"):
                    _emit(on_progress, {
                        "stage": "pull_model",
                        "model": model_name,
                        "detail": str(data["error"]),
                        "log": f"[ERR] {model_name}: {data['error']}",
                        "level": "err",
                        "percent": None,
                    })
                    return False
                status = data.get("status", "downloading")
                digest = (data.get("digest") or "")[:19]
                completed = float(data.get("completed") or 0)
                total = float(data.get("total") or 0)
                model_pct = (completed / total * 100.0) if total > 0 else None
                overall_pct = (
                    pct_start + (pct_end - pct_start) * (model_pct / 100.0)
                    if model_pct is not None
                    else None
                )

                detail = f"{model_name}: {status}"
                if digest:
                    detail = f"{model_name}: {status} [{digest}]"
                if model_pct is not None:
                    mb_done = completed / (1024 * 1024)
                    mb_total = total / (1024 * 1024)
                    detail = f"{detail} ({mb_done:.0f}/{mb_total:.0f} MB, {model_pct:.0f}%)"

                bucket = int(model_pct) if model_pct is not None else -1
                log_key = (status, digest, bucket)
                now = time.monotonic()
                log_line = None
                if log_key != last_logged_key and (bucket == -1 or (now - last_log_time) >= 1.0 or status == "success"):
                    last_logged_key = log_key
                    last_log_time = now
                    log_line = f"  [PULL] {detail}"

                _emit(on_progress, {
                    "stage": "pull_model",
                    "model": model_name,
                    "detail": detail,
                    "log": log_line,
                    "level": "ok" if status == "success" else "info",
                    "percent": overall_pct,
                })
                if status == "success":
                    return True
    except (requests.exceptions.RequestException, ValueError) as exc:
        _emit(on_progress, {
            "stage": "pull_model",
            "model": model_name,
            "detail": f"Error pulling {model_name}: {exc}",
            "log": f"[ERR] Pull error for {model_name}: {exc}",
            "level": "err",
            "percent": None,
        })
        return False

    models = query_ollama_models(base_url=target_url) or []
    return model_matches(models, model_name)


def run_auto_setup(
    db_path: Path = DB_PATH,
    base_url: Optional[str] = None,
    runtime_mode: str = RUNTIME_MODE,
    llm_model: Optional[str] = None,
    embed_model: Optional[str] = None,
    extra_llm_models: Optional[List[str]] = None,
    selected_llm_model: Optional[str] = None,
    adopt_existing_models: bool = True,
    auto_install_docker: bool = True,
    auto_install_ollama: bool = True,
    auto_pull_models: bool = True,
    on_progress: ProgressCallback = None,
) -> SetupReport:
    """Checks system models, reuses existing Ollama models when present, and auto-installs missing parts."""
    if llm_model:
        app_config.set_local_model(llm_model)
    if embed_model:
        app_config.set_embedding_model(embed_model)

    _emit(on_progress, {
        "stage": "database",
        "detail": "Step 1/4: Checking library, database & system models...",
        "log": f"$ check sqlite {db_path}",
        "level": "cmd",
        "percent": 10.0,
    })
    report = inspect_environment(
        db_path=db_path,
        base_url=base_url,
        runtime_mode=runtime_mode,
        llm_model=llm_model,
        embed_model=embed_model,
        adopt_existing_models=adopt_existing_models,
    )
    if not report.db_ready:
        _emit(on_progress, {
            "stage": "database",
            "detail": "Database check failed.",
            "log": f"[ERR] Failed to initialize {db_path}",
            "level": "err",
            "percent": None,
        })
        return report

    _emit(on_progress, {
        "stage": "database",
        "detail": f"Database ready: {db_path.name}",
        "log": f"[OK] Storage folder: {BASE_DIR}\n[OK] Audio folder: {AUDIO_DIR}\n[OK] SQLite DB: {db_path} ({report.notebook_count} notebooks, {report.chunk_count} chunks)",
        "level": "ok",
        "percent": 15.0,
    })

    active_url = report.ollama_url
    if runtime_mode == "docker":
        if not report.docker_installed and auto_install_docker:
            if not install_docker_desktop_windows(on_progress=on_progress):
                report.errors.append(
                    "Docker Desktop is not installed. Install Docker Desktop from https://www.docker.com/products/docker-desktop/ (WSL2 + restart may be required)."
                )
                return report
            report.docker_path = find_docker_executable()
            report.docker_installed = report.docker_path is not None

        if report.docker_installed and not report.docker_running:
            if not start_docker_desktop_windows(report.docker_path, on_progress=on_progress):
                report.errors.append(
                    "Docker Desktop is installed but not running. Start Docker Desktop and click Re-check."
                )
                return report
            report.docker_running = True

        if report.docker_running:
            docker_url = ensure_docker_ollama_container(report.docker_path, on_progress=on_progress)
            if not docker_url:
                report.errors.append(f"Could not start Docker container '{DOCKER_CONTAINER_NAME}'.")
                return report
            active_url = docker_url
            report.ollama_url = active_url
            report.ollama_running = True
    else:
        if report.ollama_installed:
            _emit(on_progress, {
                "stage": "install_ollama",
                "detail": f"Found Ollama: {report.ollama_path}",
                "log": f"[OK] Ollama binary: {report.ollama_path}",
                "level": "ok",
                "percent": 20.0,
            })
        elif auto_install_ollama:
            if not install_ollama_windows(on_progress=on_progress):
                report.errors.append("Ollama is not installed. Download from https://ollama.com/download.")
                return report
            report.ollama_path = find_ollama_executable()
            report.ollama_installed = report.ollama_path is not None

        if report.ollama_installed and not report.ollama_running:
            _emit(on_progress, {
                "stage": "start_ollama",
                "detail": "Starting Ollama background service...",
                "log": f'$ "{report.ollama_path}" serve',
                "level": "cmd",
                "percent": 25.0,
            })
            if not start_ollama_server(ollama_path=report.ollama_path, base_url=active_url):
                report.errors.append("Ollama could not start on port 11434.")
                return report
            report.ollama_running = True
            _emit(on_progress, {
                "stage": "start_ollama",
                "detail": f"Ollama service active at {active_url}",
                "log": f"[OK] Ollama service active at {active_url}",
                "level": "ok",
                "percent": 35.0,
            })

    if report.ollama_running:
        models = query_ollama_models(base_url=active_url) or []
        _apply_detected_models(
            report,
            models,
            allow_adopt_llm=adopt_existing_models and llm_model is None,
            allow_adopt_embed=adopt_existing_models and embed_model is None,
        )
        if report.reused_existing_embed:
            _emit(on_progress, {
                "stage": "pull_model",
                "model": report.embed_model,
                "detail": f"Found existing embedding model '{report.embed_model}' — reusing (0 MB download)",
                "log": f"[OK] Reusing existing system embedding model: {report.embed_model}",
                "level": "ok",
                "percent": 55.0,
            })
        if report.reused_existing_llm:
            _emit(on_progress, {
                "stage": "pull_model",
                "model": report.llm_model,
                "detail": f"Found existing AI model '{report.llm_model}' — reusing (0 MB download)",
                "log": f"[OK] Reusing existing system LLM model: {report.llm_model}",
                "level": "ok",
                "percent": 95.0,
            })

    downloaded_llms: List[str] = []
    if report.ollama_running and auto_pull_models:
        models = query_ollama_models(base_url=active_url) or []
        if model_matches(models, report.embed_model):
            _emit(on_progress, {
                "stage": "pull_model",
                "model": report.embed_model,
                "detail": f"Embedding model ready: {report.embed_model}",
                "log": f"[OK] Model present in Docker: {report.embed_model}" if runtime_mode == "docker" else f"[OK] Model present: {report.embed_model}",
                "level": "ok",
                "percent": 55.0,
            })
        elif not pull_ollama_model(
            report.embed_model,
            base_url=active_url,
            on_progress=on_progress,
            progress_range=(40.0, 55.0),
        ):
            report.errors.append(f"Failed to pull embedding model '{report.embed_model}'.")

        requested_llms: List[str] = []
        for candidate in [report.llm_model, *(extra_llm_models or [])]:
            if candidate and not any(
                existing.lower() == candidate.lower() for existing in requested_llms
            ):
                requested_llms.append(candidate)

        missing_llms = [m for m in requested_llms if not model_matches(models, m)]
        present_llms = [m for m in requested_llms if model_matches(models, m)]
        for present_model in present_llms:
            _emit(on_progress, {
                "stage": "pull_model",
                "model": present_model,
                "detail": f"LLM model ready: {present_model}",
                "log": f"[OK] Model present in Docker: {present_model}" if runtime_mode == "docker" else f"[OK] Model present: {present_model}",
                "level": "ok",
                "percent": 95.0 if not missing_llms else 60.0,
            })

        total_missing = len(missing_llms)
        for idx, target_model in enumerate(missing_llms):
            span = (98.0 - 55.0) / total_missing
            p_start = 55.0 + idx * span
            p_end = 55.0 + (idx + 1) * span
            if pull_ollama_model(
                target_model,
                base_url=active_url,
                on_progress=on_progress,
                progress_range=(p_start, p_end),
            ):
                downloaded_llms.append(target_model)
            else:
                report.errors.append(f"Failed to pull LLM model '{target_model}'.")

        if downloaded_llms:
            models = query_ollama_models(base_url=active_url) or models

    post_models = query_ollama_models(base_url=active_url) or report.available_models
    preferred_final_llm = selected_llm_model or (downloaded_llms[0] if downloaded_llms else report.llm_model)
    resolved_final_llm = resolve_installed_model(post_models, preferred_final_llm) or preferred_final_llm
    if resolved_final_llm:
        app_config.set_local_model(resolved_final_llm)

    resolved_final_embed = resolve_installed_model(post_models, report.embed_model) or report.embed_model
    if resolved_final_embed:
        app_config.set_embedding_model(resolved_final_embed)

    final_report = inspect_environment(
        db_path=db_path,
        base_url=active_url,
        runtime_mode=runtime_mode,
        llm_model=resolved_final_llm,
        embed_model=resolved_final_embed,
        adopt_existing_models=False,
    )
    final_report.reused_existing_llm = (
        not downloaded_llms and (final_report.reused_existing_llm or report.reused_existing_llm)
    )
    final_report.reused_existing_embed = final_report.reused_existing_embed or report.reused_existing_embed
    final_report.errors.extend(report.errors)
    if final_report.all_ready:
        save_user_settings({
            "llm_model": final_report.llm_model,
            "embed_model": final_report.embed_model,
            "runtime_mode": runtime_mode,
            "offline_lite": False,
            "setup_completed": True,
        })
    _emit(on_progress, {
        "stage": "complete",
        "detail": "All local checks complete!" if final_report.all_ready else "Setup finished with warnings.",
        "log": (
            f"[DONE] Ready ({runtime_mode}): {final_report.db_path} | {final_report.ollama_url} | {final_report.embed_model} | {final_report.llm_model}"
            if final_report.all_ready
            else f"[WARN] Setup finished with {len(final_report.errors)} warning(s)."
        ),
        "level": "ok" if final_report.all_ready else "warn",
        "percent": 100.0,
    })
    return final_report
