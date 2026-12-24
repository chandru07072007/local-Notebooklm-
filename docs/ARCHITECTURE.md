# System Architecture

This document describes module boundaries, persistence contracts, retrieval fusion, AI Studio slide rendering, and runtime bootstrap mechanics in `local_notebook`.

---

## 1. System Topology & Module Flow

```mermaid
flowchart TD
    subgraph Entry["Entry Points"]
        DESK["Desktop Workbench (desktop.py)"]
        CLI["Typer CLI (cli.py)"]
        SDK["Python SDK (__init__.py)"]
    end

    DESK --> HC["HybridClient (hybrid.py)"]
    CLI --> HC
    SDK --> HC

    HC -->|"local"| LE["LocalEngine (local/engine.py)"]
    HC -->|"google"| GC["GoogleNotebookLMClient (google/client.py)"]

    subgraph LocalEngineModules["Local Execution Layer"]
        LE --> PARSE["parsers.py (PDF, MD, TXT, HTML)"]
        LE --> VEC["vector_store.py + llama_retriever.py"]
        LE --> RAG["rag.py (GroundedRAG)"]
        LE --> DECK["slide_deck.py + brand_themes.py"]
        LE --> NOTE["studio.py (Study Guides / Briefings / FAQ)"]
        LE --> POD["audio_overview.py (Edge-TTS)"]
        LE --> BOOT["bootstrap.py (Native / Docker Setup)"]
        LE --> STORE["storage.py (SQLite + FK Cascades)"]
    end

    subgraph GoogleTransport["Reverse-Engineered Transport"]
        GC --> AUTH["auth.py (Playwright / Cookie Auth)"]
        GC --> RPC["rpc.py + identifiers.py (batchexecute)"]
    end
```

### Repository Tree & Design Invariants

```text
local_notebook/
├── __init__.py               # Public package exports (HybridClient, LocalEngine, models)
├── config.py                 # Path resolution, settings.json overlay, runtime constants
├── models.py                 # Pydantic v2 domain models & live event schemas
├── hybrid.py                 # Dual-backend facade routing between LocalEngine & Google client
├── cli.py                    # Typer CLI entry point (`local-notebook`)
├── desktop.py                # Native Tkinter desktop UI (`local-notebook-desktop`)
├── ui_markdown.py            # CommonMark/GFM token renderer (markdown-it-py + Pygments)
├── local/
│   ├── engine.py             # LocalEngine orchestrator (CRUD, ingestion, RAG, Studio, TTS)
│   ├── storage.py            # SQLite persistence layer with foreign-key cascades
│   ├── parsers.py            # PDF/MD/TXT/HTML extractors and word-aligned overlap chunking
│   ├── vector_store.py       # Hybrid dense (Ollama) + sparse (TF-IDF) vector scorer
│   ├── llama_retriever.py    # LlamaIndex TextNode / NodeWithScore adapter
│   ├── rag.py                # GroundedRAG prompt assembly, streaming, citation verification
│   ├── audio_overview.py     # Dual-host script generation + Edge-TTS synthesis
│   ├── brand_themes.py       # Locked 10-palette Slide Master design tokens & icons
│   ├── slide_deck.py         # Storyboards, deck planning, HTML/PPTX/PDF export, OOXML QA
│   ├── studio.py             # Grounded Study Guide / Briefing / FAQ synthesis + PDF export
│   └── bootstrap.py          # Native/Docker Ollama & model auto-detection / 4-step installer
└── google/
    ├── auth.py               # Cookie extraction & Google login automation
    ├── identifiers.py        # Google boq RPC identifiers & runtime overrides
    ├── rpc.py                # batchexecute request serializer / response frame parser
    └── client.py             # Remote Google NotebookLM transport client
```

### Design Invariants
1. **Single Orchestration Contract**: Both `cli.py` and `desktop.py` invoke `HybridClient`, keeping local and Google backends interchangeable without duplicating domain logic in presentation layers.
2. **Frozen-Bundle Path Safety**: `config.py` resolves bundled `samples/` and `assets/` via `sys._MEIPASS` when running frozen under PyInstaller and via repository root when running from source.
3. **Offline Guarantee by Default**: `LOCAL_ONLY = 1` strips `GEMINI_API_KEY` and `OPENAI_API_KEY` unless explicitly opted into via `LOCAL_NOTEBOOK_LOCAL_ONLY=0`.

---

## 2. Persistence Schema (`local/storage.py`)

State resides in `~/.local_notebook/local_notebook.db` (override via `LOCAL_NOTEBOOK_DIR`). All connections enable `PRAGMA foreign_keys = ON`.

```mermaid
erDiagram
    notebooks ||--o{ sources : "owns (CASCADE)"
    notebooks ||--o{ chunks : "indexes (CASCADE)"
    sources ||--o{ chunks : "splits (CASCADE)"
    chunks ||--o| chunk_embeddings : "embeds (CASCADE)"
    notebooks ||--o{ chunk_embeddings : "scopes (CASCADE)"
    notebooks ||--o{ podcasts : "generates (CASCADE)"
    notebooks ||--o{ slide_decks : "presents (CASCADE)"
    notebooks ||--o{ studio_notes : "synthesizes (CASCADE)"

    notebooks {
        TEXT id PK
        TEXT title
        TEXT backend
        TEXT created_at
    }
    sources {
        TEXT id PK
        TEXT notebook_id FK
        TEXT source_type
        INTEGER char_count
    }
    chunks {
        TEXT id PK
        TEXT source_id FK
        INTEGER chunk_index
        INTEGER page_number
    }
    chunk_embeddings {
        TEXT chunk_id PK
        TEXT model
        INTEGER dim
        BLOB vector_blob
    }
    slide_decks {
        TEXT id PK
        TEXT theme_id
        TEXT angle_title
        TEXT slides_json
    }
    studio_notes {
        TEXT id PK
        TEXT kind
        TEXT content_markdown
    }
    podcasts {
        TEXT id PK
        TEXT audio_path
        TEXT transcript_json
    }
```

| Table | Primary Key | Foreign Keys (`ON DELETE CASCADE`) | Purpose |
|---|---|---|---|
| `notebooks` | `id` | — | Notebook metadata (`title`, `description`, `backend`, `created_at`, `updated_at`) |
| `sources` | `id` | `notebook_id -> notebooks.id` | Raw ingested sources (`title`, `source_type`, `path_or_url`, `raw_text`, `char_count`) |
| `chunks` | `id` | `source_id -> sources.id`, `notebook_id -> notebooks.id` | Overlapping text segments (`chunk_index`, `text`, `start_char`, `end_char`, `page_number`) |
| `chunk_embeddings` | `chunk_id` | `chunk_id -> chunks.id`, `notebook_id -> notebooks.id` | Persisted binary float vectors (`model`, `dim`, `vector_blob`), indexed on `(notebook_id, model)` |
| `podcasts` | `id` | `notebook_id -> notebooks.id` | Two-host dialogue (`transcript_json`) and `.mp3` path |
| `slide_decks` | `id` | `notebook_id -> notebooks.id` | Structured deck JSON (`slides_json`, `topic`, `theme_id`, `brand_label`, `angle_title`, `html_path`) |
| `studio_notes` | `id` | `notebook_id -> notebooks.id` | Grounded Markdown artifacts (`kind`: `study_guide`, `briefing`, `faq`) |

Schema migrations for additive columns (`theme_id`, `brand_label`, `angle_title` on `slide_decks`) run idempotently via `PRAGMA table_info(slide_decks)` inside `_init_db()`.

---

## 3. Ingestion & Calibrated Hybrid RAG (`parsers.py`, `vector_store.py`, `rag.py`)

```mermaid
flowchart LR
    SRC["Source (PDF / MD / TXT / URL)"] --> CHK["Word-Aligned Chunker (600 chars, 100 overlap)"]
    CHK --> DB[("SQLite chunks")]
    CHK --> EMB["Ollama /api/embed (batch 32, nomic-embed-text)"]
    EMB --> DBEMB[("SQLite chunk_embeddings")]

    Q["User Query + History (max 6 turns)"] --> CTX["Query Contextualizer"]
    CTX --> FUSE["Adaptive hybrid scorer"]
    DBEMB --> FUSE
    DB --> FUSE
    FUSE -->|"Dense < 0.60 and no lexical match"| ABSTAIN["Clean Abstention (Zero Hallucination)"]
    FUSE -->|"Top-K Chunks"| CHAT["Ollama /api/chat Streaming (Events: understanding, searching, generating, verifying)"]
    CHAT --> CITE["Citation Verifier ([1], [2] mapped to Chunk + Page)"]
```

1. **Chunking**: Extractors preserve page boundaries (`pypdf`) and paragraph breaks (HTML/Markdown), splitting along word boundaries (`CHUNK_SIZE=600`, `CHUNK_OVERLAP=100`).
2. **Embedding Persistence**: Chunks embed in batches (`EMBED_BATCH_SIZE=32`) via Ollama `/api/embed` (`nomic-embed-text`) and persist into `chunk_embeddings`. If Ollama is unavailable at ingest time, retrieval degrades gracefully to TF-IDF.
3. **Hybrid Scoring**:
   - Dense cosine scores and sparse scikit-learn TF-IDF similarities default to a mix using `HYBRID_DENSE_WEIGHT=0.65` and `HYBRID_SPARSE_WEIGHT=0.35`.
   - When `MIN_DENSE_MATCH=0.60` is unmet on dense vectors without lexical support, irrelevant queries abstain cleanly rather than hallucinating.
4. **Multi-Turn & Live Telemetry**: `GroundedRAG.generate_answer` maintains up to `_MAX_HISTORY_TURNS=6` prior turns for follow-up query contextualization, streams tokens from Ollama `/api/chat`, emits structured step events (`understanding`, `searching`, `generating`, `verifying`), and validates emitted `[n]` citation indices against retrieved `Chunk` references.

---

### Adaptive passage ranking

Local chat classifies the original question with English keyword rules into comparison, summary, explanatory or factual (the fallback). A request-local context carries the decision through both retrieval adapter paths. The rewritten follow-up query still drives the search.

Each notebook and category starts with its configured dense and sparse weights (normally 65/35). Once rated, Thompson sampling draws from a Beta(1 + helpful, 1 + unhelpful) posterior for every strategy and picks the highest sample. Alternatives use semantic/keyword percentages of 85/15, 50/50 and 25/75. Search thresholds and citation checks still apply. Google queries, empty results, keyword-only fallback and uncited answers produce no rating controls.

SQLite creates `learning_settings` and `retrieval_feedback` on first launch or upgrade. One row per notebook and answer allows edits and undo. Counts come directly from current ratings, so resetting requires no model files. Deleting the notebook cascades to both tables. Settings ranks rated strategies by posterior mean across categories and displays no leader before the first positive rating. The helpful percentage uses raw counts.

## 4. AI Studio & OOXML Export Pipeline (`brand_themes.py`, `slide_deck.py`, `studio.py`)

```mermaid
flowchart LR
    CORPUS["Notebook Chunks"] --> SB["Storyboarder (3 Angles: Hook, Strength, Risk)"]
    SB -->|"Select Recommended"| THEME["BrandTheme Lock (10 Palettes, Cambria / Calibri)"]
    THEME --> LAYOUT["Layout Planner (title, agenda, stat, comparison, diagram, content, takeaways)"]
    LAYOUT --> HTML["HTML Presentation"]
    LAYOUT --> PPTX["PowerPoint (.pptx)"]
    LAYOUT --> PDF["Presentation (.pdf)"]
    PPTX --> QA{"validate_pptx() OOXML QA Gate"}
    QA -->|"Valid XML + Bounds + No Placeholders"| READY["Ready for Distribution"]
    CORPUS --> NOTES["studio.py (Study Guide / Briefing / FAQ)"]
    NOTES --> GPDF["ReportLab PDF"]
```

1. **Storyboarding**: `generate_storyboards()` creates and critiques 3 distinct narrative angles (`hook`, `audience`, `arc`, `strength`, `risk`, `recommended`) before committing to full deck synthesis.
2. **Design System**: `BRAND_THEMES` locks typography (`Cambria` headers, `Calibri` body), surface tokens, and contrast pairs across 10 curated palettes (`midnight_executive`, `forest_moss`, `coral_energy`, `ocean_gradient`, `teal_trust`, `berry_executive`, `midnight_plum`, `executive_slate`, `emerald_research`, `minimal_ivory`).
3. **Presentation Generation & Layout Diversity**:
   - `SlideDeckGenerator` uses a dark-cover / dark-takeaways "sandwich" framing pure white `#FFFFFF` content slides, varied layouts (`title`, `agenda`, `stat`, `comparison`, `diagram`, `content`, `takeaways`), clean icon-in-circle visuals, and <=6-word scannable bullets when `concise_bullets=True`.
   - Flowchart diagrams render natively across HTML/SVG, PowerPoint shapes/connectors, and ReportLab PDF vectors.
4. **Automated OOXML QA (`SlideDeckGenerator.validate_pptx`)**:
   - Parses every `.xml` and `.rels` archive member via `lxml.etree` to verify XML well-formedness.
   - Verifies every shape falls inside the `13.333" x 7.5"` slide canvas.
   - Flags leftover placeholders (`lorem`, `ipsum`, `todo`, `[insert`, `xxx`), trailing periods on `>=30pt` titles, and warnings on sub-`9.5pt` text runs.
5. **Study Guides**: `studio.py` synthesizes Markdown notes (`study_guide`, `briefing`, `faq`) and exports structured PDFs via `reportlab`.

---

## 5. Runtime Provisioning & Model Reuse (`local/bootstrap.py`)

```mermaid
flowchart TD
    S1["1. check_database() (~/.local_notebook/local_notebook.db)"] --> S2["2. query_ollama_models() (Probe Existing API)"]
    S2 -->|"Compatible Chat & Embed Found"| ADOPT["Adopt Existing System Models (0 MB Download)"]
    S2 -->|"Engine Offline or Missing Models"| MODE{"RUNTIME_MODE"}
    MODE -->|"native"| NAT["Start ollama serve or Windows Installer"]
    MODE -->|"docker"| DOC["Ensure local-notebook-ollama (Port 11434 or 11435 fallback)"]
    NAT --> VRAM["detect_gpu_vram_gb() -> qwen2.5:7b or qwen2.5:3b"]
    DOC --> VRAM
    ADOPT --> DONE["Ready"]
    VRAM --> PULL["pull_ollama_model() -> Persist settings.json"] --> DONE
```

`bootstrap.py` provides idempotent environment validation across four ordered wizard stages:
1. **SQLite & Storage Verification (`check_database`)**: Initializes or validates `~/.local_notebook/local_notebook.db`.
2. **Existing Model Discovery (`query_ollama_models`, `classify_ollama_models`, `pick_best_system_models`, `_apply_detected_models`)**: Inspects running Ollama instances for existing chat and embedding models before pulling new weights, avoiding duplicate multi-gigabyte downloads.
3. **Engine Bring-Up (Native or Docker)**:
   - *Native*: Starts `ollama serve` or downloads/installs Ollama on Windows (`_download_and_run_ollama_setup`).
   - *Docker*: Inspects or provisions `local-notebook-ollama` (`ollama/ollama:latest`, persistent volume `local_notebook_ollama`), selecting fallback port `11435` dynamically if `11434` is occupied (`_choose_docker_port`).
4. **Hardware-Aware Model Selection (`detect_gpu_vram_gb`, `recommended_local_model`)**: Recommends `qwen2.5:7b` on systems with adequate VRAM or `qwen2.5:3b` (`LIGHT_LOCAL_MODEL`) on constrained hardware.

---

## 6. Google NotebookLM Transport (`google/`)

- **Auth (`auth.py`)**: Extracts and validates `SID`, `HSID`, `SSID`, `SAPISID`, and runtime `SNlM0e` CSRF tokens via interactive Playwright Chromium login, raw header strings, or cookie JSON files (`~/.local_notebook/google_session.json`).
- **RPC Serialization (`rpc.py`, `identifiers.py`)**: Serializes payloads for `https://notebooklm.google.com/_/LabsTailwindUi/data/batchexecute` and merges runtime ID overrides from `NOTEBOOKLM_RPC_OVERRIDES` or `~/.local_notebook/rpc_overrides.json`.

## Local study sessions

StudyService selects indexed passages by notebook, source and optional topic overlap. The study adapter uses the loopback Ollama HTTP API without proxies or redirects and filters remote and embedding models. Parameter size and advertised context determine batch limits. Schema-constrained generation retries with a single plain JSON item before creating source-only flashcards or MCQs. Study input excludes common page furniture using source-specific page boundary checks. Nested HTML header, footer and navigation tags are ignored on import. MCQs require four distinct options and one answer present in the quoted text. The app checks answer structure, option uniqueness and literal evidence. It does not verify semantic entailment.

StudySet persists session order, responses, deadline, item schedules and score history as JSON in study_sets. A study_evidence join table links the set to every cited chunk. Deleting a referenced chunk invalidates its entire set. Study and retrieval feedback are independent. The desktop polls a worker queue and checks cancellation between model calls.
