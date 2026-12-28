# Local Notebook

[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/downloads/)
[Test suite](tests/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Local-first grounded research workspace, CLI, and native desktop application paired with an optional reverse-engineered Google NotebookLM transport layer.

All core capabilities—multi-format ingestion, hybrid dense/sparse retrieval, strict citation-grounded Q&A, two-host neural podcasts, and executive slide deck / PDF generation—execute locally against SQLite and Ollama by default with zero external API keys required (`LOCAL_NOTEBOOK_LOCAL_ONLY=1`).

---

## Architecture at a Glance

```mermaid
flowchart TD
    UI["Desktop UI (Tkinter) / Typer CLI / Python SDK"] --> HC["HybridClient (hybrid.py)"]
    HC -->|"backend='local'"| LE["LocalEngine (local/engine.py)"]
    HC -->|"backend='google'"| GC["GoogleNotebookLMClient (google/client.py)"]

    subgraph Local["Local Offline Stack (SQLite + Ollama)"]
        LE --> P["Multi-Format Parsers (PDF, MD, TXT, URL)"]
        LE --> VS["Hybrid VectorStore with adaptive retrieval"]
        LE --> RAG["GroundedRAG (/api/chat + [1][2] Citations)"]
        LE --> ST["AI Studio (Storyboards, PPTX/PDF, Study Guides)"]
        LE --> BS["Bootstrap Wizard (Native/Docker + Model Reuse)"]
        LE --> TTS["Audio Overview (Edge-TTS Dual-Host MP3)"]
        P --> DB[("SQLite DB (~/.local_notebook/local_notebook.db)")]
        VS --> DB
        ST --> DB
    end

    GC -->|"boq batchexecute RPC"| GCLOUD["Google NotebookLM Cloud"]
```

Deep architectural specifications:
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — module boundaries, SQLite schema, calibrated hybrid RAG scoring, AI Studio `.pptx` / `.pdf` pipeline, OOXML QA validation, and runtime bootstrapper.
- [docs/CLI_AND_API.md](docs/CLI_AND_API.md) — full CLI subcommand matrix, Python SDK (`HybridClient`, `LocalEngine`, `GoogleNotebookLMClient`), environment variables, and `settings.json` precedence.
- [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) — development environment, headless GUI testing, PyInstaller / Inno Setup release builds, and repository conventions.

---

## Core Capabilities

| Subsystem | Implementation | Output / Contract |
|---|---|---|
| **Ingestion & Chunking** | `pypdf`, paragraph-aware HTML extractor, Markdown/text chunker (`CHUNK_SIZE=600`, `CHUNK_OVERLAP=100`) | Word-aligned chunks with monotonic character offsets and page numbers |
| **Hybrid Retrieval** | `VectorStore` + `LlamaIndexRetriever` (`TextNode` / `NodeWithScore`) blending Ollama `nomic-embed-text` (`0.65`) and scikit-learn TF-IDF (`0.35`) | SQLite-persisted embeddings (`chunk_embeddings`) with cosine gate (`MIN_DENSE_MATCH=0.60`) |
| **Grounded Q&A** | `GroundedRAG` streaming `/api/chat` (`qwen3.5:4b` GPU default, `hf.co/prism-ml/Ternary-Bonsai-2-2B-gguf` CPU default) with multi-turn query rewriting | Markdown responses with verified `[1]`, `[1, 2]` citation tokens mapped to source excerpts |
| **AI Studio & Exports** | 3-angle storyboard critique, 10 locked `BrandTheme` masters, borderless vector diagrams, and OOXML validation (`SlideDeckGenerator.validate_pptx`) | Editable 16:9 `.pptx`, presentation `.pdf`, standalone `.html`, `.md`, and Study Guide / Briefing / FAQ `.pdf` (`reportlab`) |
| **Audio Overview** | 2-host conversational script synthesis (`VOICE_HOST_1` / `VOICE_HOST_2`) via `edge-tts` | `.mp3` saved under `~/.local_notebook/podcasts` |
| **Desktop Workspace** | Native Tkinter workbench (`desktop.py`) with GFM Markdown + Pygments syntax highlighting, live indexing progress, and collapsible RAG traces | Standalone executable (`LocalNotebook.exe`) & Windows installer (`LocalNotebookSetup-0.3.1.exe`) |
| **Setup & Model Reuse** | 4-step wizard (`local_notebook.local.bootstrap`) probing SQLite, host/Docker Ollama, GPU VRAM (`nvidia-smi`), and installed models | Automatically adopts existing local chat/embedding models (`_apply_detected_models`) to avoid redundant multi-GB downloads |
| **Google Transport** | Reverse-engineered `batchexecute` RPC encoder/decoder, session cookie auth (`SID`, `HSID`, `SSID`, `SAPISID`, `SNlM0e`), and runtime `rpc_overrides.json` | Remote notebook sync (`sync`), listing, querying, and Google Audio Overview triggers via `--backend google` |

---

## Prerequisites & Installation

### Source Checkout (Python 3.9+)

```bash
git clone https://github.com/chandru07072007/local-Notebooklm-.git
cd "local  notebook"
pip install -e .
```

Optional extras in `pyproject.toml`:

```bash
# Playwright Chromium login automation for Google backend
pip install ".[browser]"
playwright install chromium

# Unit and integration test runner
pip install ".[dev]"

# PyInstaller executable bundler (Windows)
pip install ".[packaging]"
```

### Local AI Runtime (Native or Docker)

1. **Native Ollama (default `LOCAL_NOTEBOOK_RUNTIME=native`)**:

   ```bash
   ollama serve
   ollama pull qwen3.5:4b
   ollama pull nomic-embed-text
   ```

   If an existing Ollama installation already holds compatible chat or embedding models, `local-notebook setup` or the Desktop System Setup wizard detects and reuses them automatically (0 MB download). If none are installed, Setup recommends `qwen3.5:4b`, `hf.co/prism-ml/Ternary-Bonsai-2-2B-gguf`, `hf.co/prism-ml/Ternary-Bonsai-2-4B-gguf`, `hf.co/prism-ml/Ternary-Bonsai-2-9B-gguf`, `ministral-3:3b`, and `gemma3:4b-it-qat`, automatically selects the downloaded model, and exposes a model switcher whenever 2 or more chat models are installed.

2. **Containerized Ollama (`LOCAL_NOTEBOOK_RUNTIME=docker`)**:

   ```bash
   docker compose up -d
   ```

   Starts `local-notebook-ollama` (`ollama/ollama:latest`, persistent `local_notebook_ollama` volume) on port `11434` (with automatic `11435` port fallback when managed via `bootstrap.ensure_docker_ollama_container`).

---

## Quickstart

### Desktop Application

```bash
python -m local_notebook.desktop
# or installed entry point:
local-notebook-desktop
```

### CLI Workflow

```bash
# Verify DB, Ollama connectivity, GPU VRAM, and installed models
local-notebook status

# Run automated 4-step environment provisioning
local-notebook setup

# Create a notebook, add sources, and query with inline citations
local-notebook create "Quantum Computing Research"
local-notebook source add <notebook_id> ./samples/quantum_computing.md
local-notebook ask <notebook_id> "How do qubits differ from classical bits?"

# Generate AI Studio artifacts (storyboards, branded PPTX/PDF deck, study guide PDF, podcast)
local-notebook storyboard <notebook_id>
local-notebook slides <notebook_id> --theme midnight_executive --pptx deck.pptx --pdf deck.pdf
local-notebook study-guide <notebook_id> --kind study_guide --pdf guide.pdf
local-notebook podcast <notebook_id>
```

### Python SDK

```python
from local_notebook import HybridClient

client = HybridClient()
nb = client.create_notebook("Architecture Notes")
client.add_source(nb.id, "./samples/quantum_computing.md")

answer = client.query(nb.id, "Explain superposition and decoherence.")
print(answer.content)
for c in answer.citations:
    print(f"[{c.number}] {c.source_title} (p.{c.page_number}): {c.snippet}")
```

---

## Study Studio in 0.3.1

Open a local notebook with indexed sources. Select **Studio > Flashcards** or **Quiz**, then **Create new**. Pick the sources, topic, difficulty, count and local model. Auto prefers the configured Ollama chat model. Source only builds exercises directly from the text without Ollama. No study request downloads a model.

The quiz workflow adapts [OneWave AI’s Quiz Maker](https://github.com/OneWave-AI/claude-skills/tree/main/quiz-maker) for local study. Choose Multiple Choice (default), True / False, Fill in the Blank, Matching or Mixed Quiz. Mixed quizzes rotate through available formats. Source-only true/false checks exact wording and matching pairs sentences with missing terms.

- Flip cards and choose Got it or Missed it. Review due includes new cards. Misses return after ten minutes. Consecutive successes schedule reviews after 1, 3, 7, 14 and 30 days.
- Practice gives immediate feedback. Exam shows explanations at the end. A timer runs even when the window closes. Resume checks the deadline. Each correct question earns one mark. Match every pair to earn the mark. Blank answers ignore case, extra spaces and trailing periods. Incorrect and unanswered questions earn zero and are counted separately. Results show accuracy by format and topic, with review suggestions for missed questions.
- Retry missed items or turn them into flashcards. Adaptive difficulty uses previous accuracy for the selected material. Export a CSV or select TSV for two-field Anki text import.
- Generated quotes must occur in the selected passage. Check the cited text because models can still misinterpret it. If generation fails or yields too few valid questions, the app labels source-only questions. Study generation filters common page numbers, repeated running headers and footers, and Markdown headings. Unusual layouts can still leave stray text. Short sources may produce fewer items than requested.
- Study history is separate from answer ratings. Deleting a source removes complete study sets that cite it, including their progress. Export any sets you want to keep first.

## Learn from answer ratings

Open a local notebook with indexed sources and ask a question. Choose **Helpful** or **Not helpful** below a cited answer. Changing the vote replaces it. **Undo** removes it. Ratings are optional and are available when both semantic and keyword search ran.

**Settings → Learning** shows the rated answer count, helpful percentage and best-performing strategy in this notebook. Pause learning to use the configured search weights and keep your history. Reset learning to erase ratings without clearing sources or chat. **System setup** remains available from Settings or the Ollama indicator.

Learning starts enabled. Each question category starts with the configured search mix. After you rate an answer, the app tries different mixes for that category and favors those with better feedback over time. This adjusts passage ranking only. Ollama model weights stay unchanged.

Feedback stays in local SQLite storage. Each rating contains the notebook and answer IDs, question category, search strategy, vote and timestamp. No question or answer text is copied into the feedback table.

```powershell
$notebookId = "replace-with-your-notebook-id"
local-notebook ask $notebookId "What are the key findings?" --rate
local-notebook learning $notebookId
```

## Configuration Reference

Environment variables override persisted values in `~/.local_notebook/settings.json`. Key defaults in `local_notebook/config.py`:

| Variable | Default | Purpose |
|---|---|---|
| `LOCAL_NOTEBOOK_DIR` | `~/.local_notebook` | Base directory for SQLite DB, podcasts, slides, and settings |
| `LOCAL_NOTEBOOK_RUNTIME` | `native` | AI engine host mode: `native` or `docker` |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama REST API endpoint |
| `LOCAL_NOTEBOOK_MODEL` | `qwen3.5:4b` | Primary generation model (`LIGHT_LOCAL_MODEL`: `hf.co/prism-ml/Ternary-Bonsai-2-2B-gguf`) |
| `LOCAL_NOTEBOOK_EMBEDDING_MODEL` | `nomic-embed-text` | Embedding model for vector persistence |
| `LOCAL_NOTEBOOK_DENSE_WEIGHT` | `0.65` | Dense cosine similarity fusion weight (`LOCAL_NOTEBOOK_SPARSE_WEIGHT`: `0.35`) |
| `LOCAL_NOTEBOOK_MIN_DENSE_MATCH` | `0.60` | Cosine floor preventing false positives on ungrounded queries |
| `LOCAL_NOTEBOOK_CHUNK_SIZE` | `600` | Word-aligned chunk size (`LOCAL_NOTEBOOK_CHUNK_OVERLAP`: `100`) |
| `LOCAL_NOTEBOOK_LOCAL_ONLY` | `1` | Disables Gemini/OpenAI fallbacks unless set to `0` |

---

## Packaging & Verification

### Automated Test Suite

```bash
python -m pytest tests/ -v
```

Covers SQLite CRUD and foreign-key cascades (`test_local_storage.py`), chunk overlap offsets (`test_parsers.py`), calibrated hybrid RAG & live research telemetry (`test_rag.py`), AI Studio storyboarding, PDF/PPTX export, OOXML QA validation (`test_studio.py`), 4-step setup & Docker port fallback (`test_bootstrap.py`), Desktop Tkinter Markdown/navigation (`test_ui_markdown.py`), Edge-TTS dialogue (`test_podcast.py`), Google RPC encoding (`test_google_rpc.py`), and CLI flows (`test_cli.py`).

### Windows Standalone Build

```bash
pip install ".[packaging]"
winget install -e --id JRSoftware.InnoSetup   # Optional: builds Setup.exe
python packaging/build.py
```

Outputs `dist/LocalNotebook/LocalNotebook.exe` (and `LocalNotebookSetup-0.3.1.exe` when `ISCC.exe` is present).

---

## Disclaimer

This repository is an independent open-source project and is neither affiliated with nor endorsed by Google LLC. Google NotebookLM is a trademark of Google LLC. Undocumented `batchexecute` RPC identifiers are subject to upstream changes; override mappings at runtime via `~/.local_notebook/rpc_overrides.json` or `NOTEBOOKLM_RPC_OVERRIDES`, or operate strictly offline via the local engine.
