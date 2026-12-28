# CLI & Python SDK Reference

Complete interface specification for `local-notebook` (`local_notebook/cli.py`), `HybridClient` (`local_notebook/hybrid.py`), and environment configuration (`local_notebook/config.py`).

---

## 1. CLI Commands (`local-notebook`)

Invoke via installed entry point `local-notebook` or module execution `python -m local_notebook.cli`.

### Environment & Authentication

| Command | Options | Behavior |
|---|---|---|
| `status` | — | Checks SQLite integrity, Ollama API reachability, GPU VRAM, installed models, and Google session state |
| `setup` | `--model, -m` (repeatable)<br>`--yes, -y` | Runs idempotent 4-step provisioning (`run_auto_setup`): reuses any existing model first, recommends the 6 starter models if none are installed, selects the downloaded model, and confirms active model if 2+ exist |
| `login` | `--cookie-string, -s`<br>`--file, -f`<br>`--browser, -b` | Imports Google session cookies from header string, JSON file, or interactive Playwright Chromium session |

### Notebooks & Sources

| Command | Arguments & Options | Behavior |
|---|---|---|
| `create <title>` | `--desc, -d` (string)<br>`--backend, -b` (`local` \| `google`) | Creates a notebook in SQLite or remote Google NotebookLM |
| `list` | `--backend, -b` (`all` \| `local` \| `google`) | Lists notebooks with ID, backend, source count, and timestamp |
| `delete <notebook_id>` | `--backend, -b` (`local` \| `google`) | Deletes a notebook (triggers `ON DELETE CASCADE` locally) |
| `source add <notebook_id> <path_or_url>` | — | Extracts text from `.pdf`, `.md`, `.txt`, or HTTP/HTTPS URL, chunks, and indexes vectors |
| `source list <notebook_id>` | — | Lists indexed sources for a local notebook |
| `sync <google_notebook_id>` | — | Mirrors a Google NotebookLM workspace into local SQLite storage |

### Grounded Query & Interactive Chat

| Command | Arguments & Options | Behavior |
|---|---|---|
| `learning <notebook_id>` | — | Shows local learning status, rating counts and most successful strategy |
| `ask <notebook_id> <question>` | `--rate` prompts for y, n or skip after eligible answers.<br>`--backend, -b` (`local` \| `google`) | Executes grounded RAG query and prints formatted Markdown answer + `[n]` citations |
| `chat <notebook_id>` | `--backend, -b` (`local` \| `google`) | Opens multi-turn interactive REPL (`clear` resets turn history; `exit` / `quit` / `q` exits) |

### AI Studio & Audio Exports

| Command | Arguments & Options | Behavior |
|---|---|---|
| `podcast <notebook_id>` | `--output, -o` (path)<br>`--backend, -b` (`local` \| `google`) | Generates two-host script and synthesizes MP3 via `edge-tts` locally, or triggers Google Audio Overview |
| `storyboard <notebook_id>` | `--topic, -t` (string) | Generates and critiques 3 narrative deck angles with strengths, risks, and recommended beat order |
| `slides <notebook_id>` | `--slides, -n` (`4..12`, default `7`)<br>`--topic, -t`<br>`--theme` (default `midnight_plum`)<br>`--tight / --full` (<=6-word bullet tightening)<br>`--html`, `--pptx`, `--pdf` | Generates structured presentation deck and optionally exports HTML, PowerPoint `.pptx`, and/or `.pdf` |
| `study-guide <notebook_id>` | `--kind, -k` (`study_guide` \| `briefing` \| `faq`)<br>`--pdf` (path) | Generates grounded study guide / executive briefing / FAQ Markdown note and exports optional `.pdf` |

#### Available `--theme` Identifiers (`local_notebook/local/brand_themes.py`)

| Theme ID | Display Name | Primary Dark Canvas |
|---|---|---|
| `midnight_executive` | Midnight Executive | `#1E2761` |
| `forest_moss` | Forest & Moss | `#2C5F2D` |
| `coral_energy` | Coral Energy | Coral / Dark Accent |
| `ocean_gradient` | Ocean Deep | Ocean Navy |
| `teal_trust` | Teal Trust | Deep Teal |
| `berry_executive` | Berry Executive | Deep Plum |
| `midnight_plum` | Midnight Plum | `#1A1429` |
| `executive_slate` | Executive Slate | Dark Slate |
| `emerald_research` | Emerald Research | Deep Emerald |
| `minimal_ivory` | Minimal Charcoal | Charcoal |

---

## 2. Python SDK (`HybridClient`)

`HybridClient` exposes the unified programmatic interface across local storage, AI Studio generation, and Google transport:

```python
from pathlib import Path
from local_notebook import HybridClient, ChatTurn

client = HybridClient()

# Lifecycle
nb = client.create_notebook("Systems Design Notes", description="Distributed consensus")
client.add_source(nb.id, "./samples/quantum_computing.md")

# Multi-turn RAG with live research events
history = []
answer = client.query(
    nb.id,
    "What causes decoherence?",
    history=history,
    on_event=lambda ev: print(ev["type"], ev.get("step"), ev.get("status")),
)
history.append(ChatTurn(role="user", content="What causes decoherence?"))
history.append(ChatTurn(role="assistant", content=answer.content))

# AI Studio: Storyboard -> Deck -> Export -> OOXML QA
angles = client.generate_storyboards(nb.id, topic="Executive Overview")
chosen = next((a for a in angles if a.recommended), angles[0])

deck = client.generate_slide_deck(
    nb.id,
    slide_count=7,
    theme_id="midnight_executive",
    concise_bullets=True,
    angle=chosen,
)
pptx_path = client.export_slide_deck_pptx(deck, output_path=Path("deck.pptx"))
pdf_path = client.export_slide_deck_pdf(deck, output_path=Path("deck.pdf"))

# Study Guide PDF
guide = client.generate_studio_note(nb.id, kind="study_guide")
guide_pdf = client.export_studio_note_pdf(guide, output_path=Path("study_guide.pdf"))

# Audio Podcast
podcast = client.generate_podcast(nb.id)
```

### Complete `HybridClient` Surface (`local_notebook/hybrid.py`)
- **Notebooks & Sources**: `create_notebook`, `list_notebooks`, `get_notebook`, `rename_notebook`, `delete_notebook`, `add_source`, `delete_source`, `sync_to_local`
- **Retrieval & QA**: `query`
- **Podcasts**: `generate_podcast`, `list_podcasts`, `delete_podcast`
- **AI Studio Decks & Notes**: `generate_storyboards`, `generate_slide_deck`, `condense_slide_deck`, `update_slide_deck_theme`, `list_slide_decks`, `delete_slide_deck`, `export_slide_deck_html`, `export_slide_deck_markdown`, `export_slide_deck_pptx`, `export_slide_deck_pdf`, `generate_studio_note`, `list_studio_notes`, `delete_studio_note`, `export_studio_note_pdf`

---

### Local retrieval feedback

Both `LocalEngine` and `HybridClient` expose these operations. The optional `Answer.learning` field carries a retrieval decision with `answer_id`, `category` and `strategy`. Keep the original answer when changing or undoing a rating.

```python
answer = client.query(notebook_id, "Compare the proposed solutions.")
if answer.learning:
    client.record_feedback(answer, True)   # Helpful
    # Pass False to change the rating or None to undo it.
stats = client.learning_stats(notebook_id)
```

Call `set_learning_enabled(notebook_id, False)` to pause or pass `True` to resume. `reset_learning(notebook_id)` clears votes and preserves the enabled setting. A missing decision indicates that the answer cannot be rated. New ratings while paused and ratings for ineligible answers raise `ValueError`.

## 3. Environment & Runtime Precedence (`local_notebook/config.py`)

Configuration resolves in strict order: **Environment variable > `~/.local_notebook/settings.json` > built-in default**.

| Environment Variable | Default Value | Description |
|---|---|---|
| `LOCAL_NOTEBOOK_DIR` | `~/.local_notebook` | Data directory (`local_notebook.db`, `podcasts/`, `slides/`, `settings.json`, `rpc_overrides.json`, `google_session.json`) |
| `LOCAL_NOTEBOOK_RUNTIME` | `native` | Engine runtime mode (`native` or `docker`) |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama REST endpoint |
| `LOCAL_NOTEBOOK_MODEL` | `qwen3.5:4b` | Active chat/generation model (`LIGHT_LOCAL_MODEL`: `hf.co/prism-ml/Ternary-Bonsai-2-2B-gguf`) |
| `LOCAL_NOTEBOOK_EMBEDDING_MODEL` | `nomic-embed-text` | Active vector embedding model |
| `LOCAL_NOTEBOOK_DOCKER_CONTAINER` | `local-notebook-ollama` | Managed Docker container name |
| `LOCAL_NOTEBOOK_DOCKER_IMAGE` | `ollama/ollama:latest` | Managed Docker container image |
| `LOCAL_NOTEBOOK_DOCKER_VOLUME` | `local_notebook_ollama` | Docker named volume for model persistence |
| `LOCAL_NOTEBOOK_DOCKER_PORT` | `11434` | Primary host port (`LOCAL_NOTEBOOK_DOCKER_FALLBACK_PORT`: `11435`) |
| `LOCAL_NOTEBOOK_LLM_TIMEOUT` | `120` | Ollama generation timeout (seconds) |
| `LOCAL_NOTEBOOK_EMBED_TIMEOUT` | `30` | Ollama embedding timeout (seconds) |
| `LOCAL_NOTEBOOK_EMBED_BATCH_SIZE` | `32` | Chunks per embedding API batch |
| `LOCAL_NOTEBOOK_CHUNK_SIZE` | `600` | Target chunk character length |
| `LOCAL_NOTEBOOK_CHUNK_OVERLAP` | `100` | Inter-chunk overlap window |
| `LOCAL_NOTEBOOK_DENSE_WEIGHT` | `0.65` | Dense cosine similarity fusion weight |
| `LOCAL_NOTEBOOK_SPARSE_WEIGHT` | `0.35` | Sparse TF-IDF fusion weight |
| `LOCAL_NOTEBOOK_MIN_DENSE_MATCH` | `0.60` | Minimum cosine score before abstaining |
| `LOCAL_NOTEBOOK_LOCAL_ONLY` | `1` | Set `0`/`false`/`no` to opt into cloud `GEMINI_API_KEY` / `OPENAI_API_KEY` |
| `VOICE_HOST_1` / `VOICE_HOST_2` | `en-US-GuyNeural` / `en-US-JennyNeural` | Edge-TTS voice IDs for podcast hosts |

## Study Studio

```powershell
local-notebook study $notebookId --kind card --count 10 --play
local-notebook study $notebookId --kind choice --topic "photosynthesis" --level medium --export quiz.csv
local-notebook study $notebookId --model "Source only" --export cards.tsv
```

Use `card` for flashcards, `choice` (aliases `quiz` and `mcq`) for four-option questions, `boolean` for true/false, `blank` for fill-in-the-blank, or `matching` for pairs. `mixed` now cycles through all four formats, starting with multiple choice. For example, run `local-notebook study $notebookId --kind mixed --count 8 --model "Source only" --play`. Enter one numbered option per matching prompt, using each number once.

Use --source with a single source ID, --instructions for AI guidance or --model with an installed chat tag. Sets are saved automatically and can be resumed in Studio.

```python
deck = client.study.generate(notebook_id, kind="choice", sources=[source_id],
                             level="Adaptive", mode="Exam", minutes=15)
saved = client.local.storage.list_study(notebook_id)
```
