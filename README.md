# Local Notebook: Hybrid Local & Reverse-Engineered Google NotebookLM

[![Python 3.9+](https://img.shields.io/badge/python-3.9+-blue.svg)](https://www.python.org/downloads/)
[![Tests](https://img.shields.io/badge/tests-28%20passed-brightgreen.svg)]()
[![License](https://img.shields.io/badge/license-MIT-green.svg)]()

A complete Python library and interactive CLI tool that bridges a **100% local, self-hosted NotebookLM clone** with a **reverse-engineered Google NotebookLM API client**.

---

## 🌟 Key Features

### 1. 100% Local Notebook Engine (Offline & Private)
- **Multi-Source Ingestion**: Ingests PDFs (`pypdf`), Markdown, Plain Text, and Web URLs with paragraph-preserving HTML extraction.
- **Chunking & Persistent SQLite Vector Storage**: Overlapping chunks with monotonic character offsets and page metadata; hybrid TF-IDF + persisted Ollama `nomic-embed-text` embeddings stored directly in SQLite (`chunk_embeddings`).
- **Strict Grounded RAG with Multi-Turn Citations**: Answers questions relying *solely* on notebook documents via Ollama `/api/chat`, supporting follow-up query contextualization, live token streaming, and inline citation tokens (`[1]`, `[1, 2]`) linked to source quotes and page numbers.
- **LlamaIndex-Compatible Retrieval**: Uses LlamaIndex `TextNode` / `NodeWithScore` contracts around the local hybrid retriever, preserving offline operation and citation metadata.
- **Copilot-Style Desktop App**: Native Tkinter workspace featuring live indexing progress, collapsible live research steps, real-time token streaming, CommonMark/GFM Markdown rendering (`markdown-it-py` + `Pygments`), and a built-in **System Setup** checker/auto-installer.
- **Windows `.exe` & Software Installer**: Package as a standalone Windows app (`LocalNotebook.exe` + `local-notebook.exe`) and Inno Setup installer (`LocalNotebookSetup-0.1.0.exe`).
- **Local-Only AI Mode**: Uses Ollama with `qwen2.5:7b` and `nomic-embed-text` by default, with no Gemini/OpenAI network fallback unless explicitly enabled.
- **Dual-Host Audio Overview (Podcast Generator)**: Generates conversational, 2-host banter (Host 1: Analytical/Deep-diver, Host 2: Curious/Enthusiast) and renders speech into a ready-to-listen `.mp3` using cross-platform neural TTS (`edge-tts`).

### 2. Reverse-Engineered Google NotebookLM Client
- **Boq batchexecute Protocol**: Reverse-engineered RPC serialization for Google's internal `batchexecute` endpoint (`/_/LabsTailwindUi/data/batchexecute`).
- **CSRF & Session Cookie Auth**: Automatic extraction and verification of Google authentication (`SID`, `HSID`, `SSID`, `SAPISID`, and `SNlM0e` CSRF token).
- **Dynamic RPC Overrides**: Supports dynamic runtime RPC ID mappings via `NOTEBOOKLM_RPC_OVERRIDES` to stay resilient against Google web updates.
- **Cloud Feature Automation**: Automates Google notebook creation, listing, querying, and triggering Google Audio Overviews remotely.

### 3. Unified Hybrid Interface
- Switch seamlessly between local and Google backends with `--backend local` or `--backend google`.
- Mirror and sync notebooks between Google Cloud and your local offline database.

---

## 🚀 Installation

```bash
# Navigate to the repository
cd "local  notebook"

# Install package and dependencies
pip install -e .

# (Optional) For automated browser login via Playwright:
pip install ".[browser]"
playwright install chromium

# (Optional) For building Windows .exe bundles:
pip install ".[packaging]"
```

---

## 💻 CLI Quickstart

### 1. Check System Status
```bash
python -m local_notebook.cli status
```

### 2. Create a Notebook
```bash
# Create a local notebook
python -m local_notebook.cli create "Quantum Computing Research" --desc "Study of qubits and entanglement"

# Create directly on Google NotebookLM
python -m local_notebook.cli create "Google Cloud Notes" --backend google
```

### 3. Add Sources
```bash
# Add a PDF or Markdown file
python -m local_notebook.cli source add <notebook_id> ./samples/quantum_computing.md

# Add a web URL
python -m local_notebook.cli source add <notebook_id> https://en.wikipedia.org/wiki/Quantum_computing

# List sources in a notebook
python -m local_notebook.cli source list <notebook_id>
```

### 4. Grounded Q&A with Inline Citations
```bash
python -m local_notebook.cli ask <notebook_id> "What is the difference between classical bits and qubits?"
```
*Output snippet:*
```text
┌───────────────────────── NotebookLM Answer (Local) ─────────────────────────┐
│ Classical computers encode information in binary bits that can either be 0  │
│ or 1. In contrast, quantum computers use quantum bits, or qubits [1].       │
│ Due to superposition, qubits can represent both 0 and 1 simultaneously [1]. │
└─────────────────────────────────────────────────────────────────────────────┘

Citations & Grounded Sources:
  [1] Quantum Computing (Page 1): "Classical computers encode information in binary bits..."
```

### 5. Interactive Chat Mode
```bash
python -m local_notebook.cli chat <notebook_id>
```

### 6. Generate Two-Host Audio Overview (Podcast)
```bash
# Generates multi-speaker banter and renders to MP3
python -m local_notebook.cli podcast <notebook_id>
```

### 7. Google Authentication (For `--backend google`)
```bash
# Option A: Interactive Chromium login
python -m local_notebook.cli login --browser

# Option B: Raw Cookie string from DevTools
python -m local_notebook.cli login --cookie-string "SID=...; HSID=...; SSID=..."

# Option C: Import JSON cookies exported from browser
python -m local_notebook.cli login --file cookies.json
```

### 8. Desktop App
Launch the native Tkinter workspace for browsing notebooks, adding local files or web URLs, and running multi-turn grounded Q&A:

```bash
python -m local_notebook.desktop
```

The desktop app is local-first and uses the same `HybridClient` as the CLI. Highlights include:
- **Automatic Startup Check & System Setup Wizard**: Verifies SQLite storage (`~/.local_notebook/local_notebook.db`), locates and auto-starts `ollama serve`, checks/pulls `nomic-embed-text` and `qwen2.5:7b` with live progress, and lets you load the bundled sample notebook in one click.
- **Live Indexing Banner**: Animates through `parsing` → `chunking` → `embedding` batches → `indexed` without interrupting the chat window.
- **Copilot-Style Live Research Trace**: Each response displays collapsible live steps (`understanding`, `searching` with matched sources/scores, `generating`, `verifying`).
- **Standard Markdown & Streaming**: Streams tokens live and formats headings, multi-turn bubbles, nested lists, blockquotes, GFM tables, syntax-highlighted code (`markdown-it-py` + `Pygments`), and `[1]` citation pills.

### 9. Windows `.exe` & Installer Build
Build the portable Windows executables (`dist/LocalNotebook/LocalNotebook.exe` and `local-notebook.exe`) and the Inno Setup software installer (`dist/LocalNotebookSetup-0.1.0.exe`):

```bash
pip install ".[packaging]"
# Optional: install Inno Setup 6 for the Setup.exe installer
winget install -e --id JRSoftware.InnoSetup
python packaging/build.py
```

The generated `LocalNotebookSetup-0.1.0.exe` installs per-user under `%LOCALAPPDATA%\Programs\Local Notebook` with Start Menu / optional Desktop shortcuts and an uninstaller.

### 10. Fully Local RAG Setup
All RAG components can run on this computer:

| Component | Local implementation |
|---|---|
| Document loading | Local PDF, Markdown, text, and paragraph-aware HTML URL parsing |
| Chunking and metadata | Local parser with word-aligned overlap, page, and character offsets |
| Retrieval | Calibrated hybrid search combining TF-IDF + persisted Ollama embeddings (`chunk_embeddings`) |
| Generation | Streaming Ollama `/api/chat` on the local GPU with multi-turn follow-up rewriting |
| Model default | `qwen2.5:7b` for a 6 GB GPU |
| Embedding default | `nomic-embed-text` through Ollama |
| Storage | Local SQLite database with `PRAGMA foreign_keys = ON` cascades |
| Setup & Packaging | `local_notebook.local.bootstrap` auto-setup + PyInstaller / Inno Setup |
| Citations | Verified `[1]`, `[1, 2]` tokens mapped to local source chunks & pages |
| Workflows | Local multi-document Q&A, Copilot-style desktop chat, and podcast generation |

Start Ollama and download the local model:

```bash
ollama serve
ollama pull qwen2.5:7b
ollama pull nomic-embed-text
python -m local_notebook.desktop
```

Cloud Gemini/OpenAI fallback is disabled by default. To explicitly enable it, set `LOCAL_NOTEBOOK_LOCAL_ONLY=0`.

---

## 🐍 Python Library Usage

```python
from local_notebook import HybridClient, LocalEngine, GoogleNotebookLMClient

# 1. Using the Unified Hybrid Client
client = HybridClient()

# Create a local notebook
nb = client.create_notebook("AI Alignment Notes")

# Ingest sources
source = client.add_source(nb.id, "paper.pdf")

# Grounded query with citations
answer = client.query(nb.id, "What is RLHF?")
print("Answer:", answer.content)
for citation in answer.citations:
    print(f"[{citation.number}] {citation.source_title}: {citation.snippet}")

# Generate two-host audio podcast
podcast = client.generate_podcast(nb.id)
print("Podcast MP3:", podcast.audio_path)

# 2. Using Reverse-Engineered Google Client directly
google_client = GoogleNotebookLMClient()
google_notebooks = google_client.list_notebooks()
for g_nb in google_notebooks:
    print(f"Google Notebook: {g_nb.title} ({g_nb.id})")
```

---

## 🧪 Running Tests

```bash
python -m pytest tests/
```

All 28 unit and integration tests cover SQLite persistence & cascade deletes, chunk overlap/offsets, calibrated hybrid RAG + live events, Markdown/Pygments Desktop UI rendering, bootstrap/auto-setup checks, neural TTS podcast dialogue, Google `batchexecute` RPC encoder/decoder, and the CLI suite.

---

## ⚖️ Legal & Disclaimer
This project is an independent open-source tool and is not affiliated with, endorsed by, or sponsored by Google LLC. Google NotebookLM is a trademark of Google LLC. Reverse-engineered components rely on undocumented internal APIs and may change over time; use the provided `rpc_overrides.json` or fallback local engine accordingly.
