# Local Notebook: Hybrid Local & Reverse-Engineered Google NotebookLM

[![Python 3.9+](https://img.shields.io/badge/python-3.9+-blue.svg)](https://www.python.org/downloads/)
[![Tests](https://img.shields.io/badge/tests-12%20passed-brightgreen.svg)]()
[![License](https://img.shields.io/badge/license-MIT-green.svg)]()

A complete Python library and interactive CLI tool that bridges a **100% local, self-hosted NotebookLM clone** with a **reverse-engineered Google NotebookLM API client**.

---

## 🌟 Key Features

### 1. 100% Local Notebook Engine (Offline & Private)
- **Multi-Source Ingestion**: Ingests PDFs (`pypdf`), Markdown, Plain Text, and Web URLs.
- **Semantic Chunking & Vector Search**: Automatic document chunking with character offsets and page metadata; fast local vector retrieval using TF-IDF / cosine similarity and dense embeddings.
- **Strict Grounded RAG with Citations**: Answers questions relying *solely* on notebook documents, providing exact inline citation tokens `[1]`, `[2]` linked to source quotes and page numbers.
- **LlamaIndex-Compatible Retrieval**: Uses LlamaIndex node/query contracts around the local TF-IDF retriever, preserving offline operation and citation metadata while leaving room for embedding and vector-store upgrades.
- **Local-Only AI Mode**: Uses Ollama with `qwen2.5:7b` by default on a 6 GB GPU, with no Gemini/OpenAI network fallback unless explicitly enabled.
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
Launch the native Tkinter workspace for browsing notebooks, adding local sources, and asking grounded questions:

```bash
python -m local_notebook.desktop
```

The desktop app is local-first and uses the same `HybridClient` as the CLI. Its workspace keeps source browsing separate from the grounded Q&A panel so research context stays visible while you ask follow-up questions.

### 9. Fully Local RAG Setup
All RAG components can run on this computer:

| Component | Local implementation |
|---|---|
| Document loading | Local PDF, Markdown, text, and URL parsing |
| Chunking and metadata | Local parser with page and character offsets |
| Retrieval | Cached local TF-IDF + optional Ollama dense embeddings, combined as hybrid search |
| Generation | Ollama on the local GPU |
| Model default | `qwen2.5:7b` for a 6 GB GPU |
| Embedding default | `nomic-embed-text` through Ollama |
| Storage | Local SQLite database |
| Vector database upgrade path | Chroma, Qdrant, or FAISS can be added locally |
| Citations | Generated from local source chunks |
| Workflows | Local multi-document Q&A and podcast generation |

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

All 12 unit and integration tests cover SQLite persistence, parsers, RAG, neural TTS podcast dialogue, Google `batchexecute` RPC encoder/decoder, and the CLI suite.

---

## ⚖️ Legal & Disclaimer
This project is an independent open-source tool and is not affiliated with, endorsed by, or sponsored by Google LLC. Google NotebookLM is a trademark of Google LLC. Reverse-engineered components rely on undocumented internal APIs and may change over time; use the provided `rpc_overrides.json` or fallback local engine accordingly.
