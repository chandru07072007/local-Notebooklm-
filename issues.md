# Repository Issues Report (`local-Notebooklm-`)

Generated via Elephant-Goldfish Model (EGM) multi-lens review (`egm-review-loop`, `egm-drift-report`, and `egm-bootstrap` readiness checks) using four independent read-only Goldfish reviewers (`egm-codebase-details`, `egm-design`, `egm-implementation-readiness`, `egm-zoom-out`).

* **Target Repository:** `local-Notebooklm-` (`v0.3.1`)
* **Audit Date:** 2026-12-28
* **Automated Test Baseline:** `python -m pytest -q` -> `90 passed, 2 skipped` (107.39s)
* **Note on `dist/`:** `dist/` retains older uncleaned artifacts such as `LocalNotebookSetup-0.1.1.exe` alongside `LocalNotebookSetup-0.3.1.exe` (`packaging/build.py` creates `LocalNotebook-previous-*` backups without pruning old builds).

## Severity Summary

| Severity | Count | Scope |
| --- | ---: | --- |
| **Blocker** | 5 | Silent search degradation, hung subprocesses, broken PyInstaller data bundling, global DB mutation in CLI tests, broken `LICENSE` & fabricated `status` docs |
| **Major** | 29 | Security (SSRF, path traversal, unverified installer), SQLite concurrency/indexes/32-bit PKs, UI thread safety & leaks, CLI/SDK mismatches, packaging/dependencies, doc drift, structural duplication, test gaps |
| **Nit** | 15 | Minor bugs, dead code, schema/query inefficiencies, formatting/doc inconsistencies |

---

## Blockers

### [ISSUE-001] Sticky `_dense_available = False` permanently disables semantic search after one transient failure
* **Category:** Bug / Architecture
* **Scope:** `local_notebook/local/vector_store.py:79, 125-135` (`VectorStore.index_chunks`, `VectorStore._ensure_chunk_embeddings`)
* **Details:** If `_embed_batched(...)` returns `None` during a query (for example, Ollama restarts or times out once), line 134 sets `self._dense_available = False`. `VectorStore.retrieve()` never resets this flag; only `index_chunks()` at line 79 resets it. Every subsequent `retrieve()` across all notebooks returns `(None, 0)` at lines 126-127 whenever any chunk is missing from `_dense_vectors`, permanently degrading the engine to TF-IDF-only search until restart.
* **Fix:** Replace the sticky boolean with a short cooldown timestamp (retry Ollama after N seconds) or attempt `_embed` per query rather than permanently poisoning the `VectorStore` instance.

### [ISSUE-002] Hung subprocesses bypass timeout in `_stream_command`; unhandled `TimeoutExpired`/`OSError` and Docker name conflicts
* **Category:** Bug / Concurrency
* **Scope:** `local_notebook/local/bootstrap.py:487-556` (`_stream_command`), `682-868` (`ensure_docker_ollama_container`), `961-990` (`_download_and_run_ollama_setup`)
* **Details:**
  1. `_stream_command` reads byte-by-byte with blocking `proc.stdout.read(1)` (`line 506`) and only checks `time.monotonic() > deadline` after `read(1)` returns (`line 526`). If `winget` or `docker pull` stalls without writing bytes or EOF, `timeout` never fires. On timeout, `proc.kill()` (`line 527`) returns without `proc.wait()` or closing `proc.stdout`.
  2. In `ensure_docker_ollama_container`, if an existing container is running (`lines 691-704`) or starts (`lines 721-733`) but `_wait_for_ollama_api(...)` returns `False`, execution falls through to `docker run -d --name local-notebook-ollama` (`line 772`) without removing the existing container, failing with a name conflict.
  3. `subprocess.run` calls at `lines 714, 736, 754, 795, 803, 816, 852, 961, 986` do not catch `(subprocess.TimeoutExpired, OSError)`, crashing `run_auto_setup()` instead of recording errors into `SetupReport`.
* **Fix:** Enforce timeouts with a `threading.Timer` watchdog (plus `proc.wait()` and pipe cleanup in `finally`), remove unhealthy containers before `docker run`, and wrap all `subprocess.run` calls in `(subprocess.TimeoutExpired, OSError)` handlers.

### [ISSUE-003] Missing `pptx` data files (`default.pptx`) and incomplete `sklearn` submodules in PyInstaller spec
* **Category:** Packaging
* **Scope:** `packaging/local_notebook.spec:12, 14, 27-33`; `local_notebook/local/slide_deck.py:1021`; `local_notebook/local/vector_store.py:7-8`
* **Details:**
  1. `SlideDeckGenerator.export_pptx` calls `Presentation()` (`slide_deck.py:1021`), which reads `pptx/templates/default.pptx` from the `python-pptx` package. `local_notebook.spec:14` uses `collect_submodules("pptx")` (Python modules only) and omits `collect_data_files("pptx")`, causing PPTX export to fail in frozen `.exe` builds.
  2. `local_notebook.spec:12` collects only `sklearn.utils`, omitting `sklearn.feature_extraction`, `sklearn.metrics`, and `scipy.sparse` imported by `vector_store.py:7-8`.
* **Fix:** Add `datas += collect_data_files("pptx")` and collect `sklearn.feature_extraction`, `sklearn.metrics`, and `scipy.sparse` submodules in `packaging/local_notebook.spec`.

### [ISSUE-004] `tests/test_cli.py` mutates the real user database (`~/.local_notebook/local_notebook.db`)
* **Category:** Test Gap / Reliability
* **Scope:** `tests/test_cli.py:4-56`; `local_notebook/cli.py:31`
* **Details:** `tests/test_cli.py` invokes `cli.app`, which uses the module-level `cli.client = HybridClient()` bound to the user's real `~/.local_notebook/local_notebook.db` instead of a `tmp_path` database. It also parses the created notebook ID with `line.split()[1]` (`test_cli.py:30`), which breaks if Rich wraps table columns or if another notebook named `"CLI Test Notebook"` exists in the user's database.
* **Fix:** Patch `cli.client` in `tests/test_cli.py` to use a `tmp_path`-backed `LocalEngine` and parse the notebook ID deterministically from the creation message or storage API.

### [ISSUE-005] Broken `LICENSE` link and fabricated `local-notebook status` checks in documentation
* **Category:** Drift / Contradiction / Broken Link
* **Scope:** `README.md:5, 117-118`, `docs/CLI_AND_API.md:15`, `pyproject.toml:1-38` vs `local_notebook/cli.py:34-50`
* **Details:**
  1. `README.md:5` links `[License](LICENSE)` (badge says MIT), but no `LICENSE` file exists in the repository root and `pyproject.toml` declares no `license` metadata.
  2. `README.md:117` and `docs/CLI_AND_API.md:15` state that `local-notebook status` checks SQLite integrity, Ollama API reachability, GPU VRAM, installed models, and Google session state. In `local_notebook/cli.py:34-50`, `status()` only calls `GoogleAuthManager().is_authenticated()` and prints `DB_PATH`, `SESSION_PATH`, and Google auth status—performing zero SQLite, Ollama, VRAM, or model checks.
* **Fix:** Add the missing `LICENSE` file and `license` metadata in `pyproject.toml`; either wire `LocalEngine.get_local_status()` into `cli.py:status()` or update the docs to match actual behavior.

---

## Majors

### Security & Input Validation

#### [ISSUE-006] SSRF and unbounded memory buffering in `DocumentParser.parse_url`
* **Category:** Security
* **Scope:** `local_notebook/local/parsers.py:79-93`; `local_notebook/local/engine.py:67-69`
* **Details:** `engine.py:67` only checks `http://` or `https://` prefixes, and `parsers.py:82` calls `requests.get(url, headers=headers, timeout=15)` with `allow_redirects=True` and `trust_env=True`. Loopback (`127.0.0.1`, `::1`), RFC1918 private networks, and cloud metadata (`169.254.169.254`) endpoints are reachable directly or via redirects. `response.text` also buffers unlimited response bodies without checking `Content-Length` or `Content-Type`.
* **Fix:** Resolve hostnames and block private/loopback/link-local/reserved IP ranges before connecting and across manual redirect hops (`allow_redirects=False`); enforce a streaming byte limit and text/HTML `Content-Type` check.

#### [ISSUE-007] Path traversal and concurrent temp-file collision in `AudioOverviewGenerator.render_audio`
* **Category:** Security / Bug
* **Scope:** `local_notebook/local/audio_overview.py:89-123`; `local_notebook/local/engine.py:223-236`
* **Details:**
  1. `render_audio` builds `output_path = self.audio_dir / filename` (`audio_overview.py:96`) directly from `output_path` passed via `engine.py:233`, allowing `../` traversal or absolute path overwrites outside `self.audio_dir`.
  2. Turn audio files use deterministic `temp_{podcast.notebook_id}_{i}.mp3` (`line 103`), causing concurrent renders for the same notebook to overwrite and unlink each other's files.
  3. Lines 112-113 read each MP3 entirely into memory and concatenate raw MP3 files with repeated ID3 headers.
* **Fix:** Sanitize to `Path(filename).name` and assert `resolve().is_relative_to(self.audio_dir.resolve())`; isolate turn clips in `tempfile.TemporaryDirectory(dir=self.audio_dir)` and stream-copy via `shutil.copyfileobj`.

#### [ISSUE-008] Predictable temp path and unverified binary execution in `_download_and_run_ollama_setup`
* **Category:** Security
* **Scope:** `local_notebook/local/bootstrap.py:899-1010`; `local_notebook/config.py:37-40`
* **Details:** Downloads `OllamaSetup.exe` to a fixed, shared path `Path(tempfile.gettempdir()) / "OllamaSetup.exe"` (`bootstrap.py:901`), executes it without Authenticode or SHA-256 verification (`lines 961, 986`), and never deletes the downloaded installer or partial downloads on exit.
* **Fix:** Download into a private directory or `NamedTemporaryFile(suffix=".exe", delete=False)`, verify Authenticode/checksum before execution, and delete the installer in a `finally` block.

### Core Engine, Storage, RAG & Generators

#### [ISSUE-009] Non-atomic source ingestion, missing WAL/indexes, and 32-bit primary key collisions
* **Category:** Concurrency / Architecture
* **Scope:** `local_notebook/local/engine.py:83-105`; `local_notebook/local/storage.py:22-30, 32-169, 222, 297, 430, 476, 550`; `local_notebook/local/parsers.py:126`
* **Details:**
  1. `engine.py:83-105` commits `add_source()`, `save_chunks()`, and `index_chunks()` across separate connections; a chunking or DB error leaves an orphan `Source` with zero chunks.
  2. `_get_connection()` (`storage.py:24`) uses default rollback journal mode with no `PRAGMA journal_mode=WAL` or `PRAGMA busy_timeout`, risking `database is locked` errors between UI and background threads.
  3. Foreign keys `sources(notebook_id)`, `chunks(notebook_id)`, `chunks(source_id)`, `podcasts(notebook_id)`, `slide_decks(notebook_id)`, `studio_notes(notebook_id)`, and `study_evidence(chunk_id)` lack indexes. Deleting chunks fires `remove_affected_study_sets` (`storage.py:148-152`) per chunk with a full scan of `study_evidence`.
  4. IDs across tables and chunks use `str(uuid.uuid4())[:8]` (32 bits), risking `IntegrityError` in `save_chunks` or silent overwrites in `INSERT OR REPLACE` (`save_slide_deck`, `save_studio_note`).
* **Fix:** Enable WAL mode and `busy_timeout`, wrap `add_source` + `save_chunks` in one transaction, add indexes on all FKs and `study_evidence(chunk_id)`, and use full 128-bit `uuid.uuid4().hex` IDs.

#### [ISSUE-010] Mid-stream LLM truncation and silent `except Exception` swallowing
* **Category:** Error Handling / Bug
* **Scope:** `local_notebook/local/rag.py:145-152, 201-255, 303-324`; `local_notebook/local/studio.py:105-106`; `local_notebook/local/audio_overview.py:140-146`
* **Details:**
  1. `_stream_ollama_chat` (`rag.py:253-254`) catches any mid-stream network/JSON error and returns `"".join(parts).strip()` as a complete answer. If only whitespace streamed before failing, `_call_llm` returns `""` and `generate_answer` (`lines 148-151`) emits `_extractive_fallback` on top of the stream.
  2. `rag.py:218, 303, 322`, `studio.py:105`, and `audio_overview.py:143` swallow `Exception` silently without logging. In `create_podcast_sync` (`audio_overview.py:141`), `asyncio.run(...)` inside an active event loop raises `RuntimeError`, silently returning `audio_path=None`.
* **Fix:** Log exceptions, propagate or mark mid-stream failures, and handle active event loops safely in `create_podcast_sync`.

#### [ISSUE-011] Unconditional full-DB embedding reload per query, cache leaks on delete, and `_embed_batched` dropping `model`
* **Category:** Performance / Bug
* **Scope:** `local_notebook/local/vector_store.py:28, 118-146, 166-191`; `local_notebook/local/engine.py:41-48`; `local_notebook/local/storage.py:425`
* **Details:**
  1. `_ensure_chunk_embeddings` (`vector_store.py:118-121`) loads and casts every `chunk_embeddings` blob in `notebook_id` to `float64` on every `retrieve()` call, even when all chunks are already cached in `self._dense_vectors`.
  2. `delete_source` and `delete_notebook` (`engine.py:41-48`) never clear `self.vector_store._dense_vectors` or `_sparse_cache`.
  3. `_embed_batched` (`vector_store.py:172, 191`) accepts a `model` parameter but calls `self._embed(batch_texts)` without forwarding `model`.
* **Fix:** Query SQLite only for missing chunk IDs, invalidate `VectorStore` caches on delete, and forward `model=embed_model` to `_embed`.

#### [ISSUE-012] Chunking resets `start_char` per page and drops overlap; PDF parser crashes on encrypted/corrupt files
* **Category:** Bug
* **Scope:** `local_notebook/local/parsers.py:58-66, 90-91, 144-172`
* **Details:**
  1. `chunk_document` resets `current_start = 0` for every page (`line 144`), producing overlapping `start_char` offsets across PDF pages.
  2. At `lines 153-160`, if `len(tail) + 2 + len(p) > chunk_size` (with `len(p) <= chunk_size`), `current_chunk` is cleared without prepending `tail`, dropping inter-paragraph overlap.
  3. `parse_file` (`lines 59-65`) does not catch `FileNotDecryptedError` or `PdfReadError`, and image-only PDFs ingest silently with 0 chunks. `parse_url` (`lines 90-91`) ignores `<title ...>` attributes and leaves HTML entities unescaped.
* **Fix:** Track cumulative character offsets across pages, carry truncated overlap tails across paragraph splits, catch PDF read/decryption errors cleanly, and decode HTML titles via `HTMLTextExtractor` + `html.unescape`.

#### [ISSUE-013] `bootstrap.py` `Path("")` bug on non-Windows, side-effecting inspection, port fallback collision, and silent missing binaries
* **Category:** Bug
* **Scope:** `local_notebook/local/bootstrap.py:38-51, 460-463, 650-653, 1234-1275`
* **Details:**
  1. `_WINDOWS_*_CANDIDATES` (`lines 38-51`) evaluate `Path(os.environ.get("LOCALAPPDATA", ""))` at import time; when unset (Linux/macOS), `Path("")` resolves to `.` (cwd).
  2. `inspect_environment` (`lines 460-463`) mutates global `app_config.set_ollama_base_url(active_url)` during a read-only check.
  3. `_choose_docker_port` (`lines 650-653`) returns `DOCKER_FALLBACK_PORT` (11435) without verifying `is_port_free(11435)`.
  4. `run_auto_setup` (`lines 1234-1275`) appends no error to `report.errors` when binaries are missing and `auto_install_*=False`, reporting `"Setup finished with 0 warning(s)."` while `all_ready=False`.
* **Fix:** Guard Windows candidate paths on `os.name == "nt"` and non-empty env vars, keep `inspect_environment` pure, check `DOCKER_FALLBACK_PORT` availability, and record explicit errors when required tools are absent.

#### [ISSUE-014] Study generation, `model_adapter.py`, and `revision.py` edge-case bugs
* **Category:** Bug
* **Scope:** `local_notebook/local/model_adapter.py:58-60, 114-120`; `local_notebook/local/study.py:124-125, 257-289`; `local_notebook/local/revision.py:46-52, 93-105`
* **Details:**
  1. `Generator.ask` (`model_adapter.py:115`) slices `content[content.index("{"):content.rindex("}")+1]`, breaking if prose after JSON contains `}`, and crashes the entire batch if any item in `simple=True` mode lacks list-typed `"answers"`/`"distractors"`.
  2. `study.py:261` blocks up to 100s in `generator.ask` without checking `cancelled()`, and `offline_questions` lacks cancellation checks. `matching_questions` (`study.py:124`) calls `text.index(pending.quote)` without a running offset cursor.
  3. `StudySet.submit` (`revision.py:93-95`) bypasses `self.deadline` for `"card"` items, and `Item.correct` (`lines 47-48`) uses strict `==` for `"matching"` instead of `normalize()`.
* **Fix:** Use `json.JSONDecoder().raw_decode` and per-item validation in `Generator.ask`; check `cancelled()` in `offline_questions`, track offset cursor in `matching_questions`, and unify deadline/normalization checks in `revision.py`.

#### [ISSUE-015] ReportLab `Table` crash and HTML/PPTX/PDF export edge cases (`studio.py`, `slide_deck.py`)
* **Category:** Bug
* **Scope:** `local_notebook/local/studio.py:239, 400-428`; `local_notebook/local/slide_deck.py:625, 938, 1382-1385`
* **Details:**
  1. `StudioNoteGenerator.export_pdf` (`studio.py:415`) passes unnormalized `table_rows` directly to `Table(table_rows)` without padding uneven row lengths or setting `colWidths`, which can raise `ValueError`/`LayoutError` on LLM Markdown tables. `_fallback_markdown` (`line 239`) does not escape `|` in `src.title`.
  2. `slide_deck.py:938` (`export_html` JS) computes `(i + slides.length) % slides.length`, producing `NaN` when `slides.length === 0`.
  3. `_build_fallback_slides` (`slide_deck.py:625`) slices `slides[:slide_count]`, dropping the closing `"takeaways"` slide if `slide_count < 4`.
  4. `validate_pptx` (`slide_deck.py:1382-1385`) parses `.xml`/`.rels` zip members via `lxml.etree.fromstring` without `resolve_entities=False, no_network=True` or member size limits.
* **Fix:** Normalize table columns and `colWidths` in `studio.py`, escape `|` in fallback tables, guard empty `slides` in `export_html`, clamp `slide_count >= 4`, and harden the `lxml` XML parser in `validate_pptx`.

### Desktop UI & Threading

#### [ISSUE-016] Worker threads call `self.after()` directly instead of `_safe_after()` in `desktop.py`
* **Category:** UI/Threading
* **Scope:** `local_notebook/desktop.py:3604-3615, 3672-3688`
* **Details:** `_start_indexing` (`lines 3605, 3612, 3614`) and `_ask_question` (`lines 3673, 3685, 3687`) call `self.after(0, ...)` from background threads instead of `_safe_after(self, ...)` (`lines 57-63`). Closing the window mid-operation raises `RuntimeError` or `tk.TclError` in the worker thread.
* **Fix:** Use `_safe_after(self, ...)` for all background UI callbacks.

#### [ISSUE-017] Synchronous LLM/embedding calls freeze the Tkinter mainloop
* **Category:** UI/Threading
* **Scope:** `local_notebook/desktop.py:746-748, 1920-1948, 3090-3096, 4087, 4099-4102`; `local_notebook/local/slide_deck.py:644, 679-693`
* **Details:** Clicking **"✂ Tighten All"** calls `_condense_and_refresh` -> `condense_deck_bullets(..., use_llm=True)`, which runs blocking `post_local_ollama_chat(..., timeout=35.0)` per slide on the UI thread. Similarly, `_SetupDialog._load_sample` calls `_seed_sample_notebook` -> `seed_sample_notebook()` (file parsing + `/api/embed`) synchronously on the UI thread.
* **Fix:** Offload deck condensation and sample notebook seeding to daemon threads with `_safe_after` completion handlers.

#### [ISSUE-018] Embedded `_ResearchCard` and `FeedbackBar` widgets leak on chat clear
* **Category:** UI/Threading
* **Scope:** `local_notebook/desktop.py:3061-3065, 3243-3247, 3694-3695, 3716, 3801`
* **Details:** `_show_welcome` (`line 3246`) and `_begin_chat_turn` (`line 3695`) clear `self.answer_text` with `delete("1.0", tk.END)`, removing text marks without destroying embedded child widgets (`_ResearchCard`, `FeedbackBar`). Stale `FeedbackBar` widgets accumulate across turns and continue to be iterated by `refresh_feedback` (`lines 3062-3064`).
* **Fix:** Destroy `self.answer_text.winfo_children()` before calling `self.answer_text.delete("1.0", tk.END)`.

#### [ISSUE-019] Incomplete busy-state guards allow cross-notebook state corruption and `TclError`
* **Category:** UI/Threading
* **Scope:** `local_notebook/desktop.py:3090, 3202, 3472, 3493, 3543, 4005-4019`
* **Details:**
  - `_on_notebook_row_click` (`3202`) checks `_busy_query` only, allowing notebook switches while indexing or Studio jobs run, which writes completion updates onto the newly selected notebook.
  - `_delete_source` (`3472`) and `_delete_notebook_by_id` (`3543`) omit `_busy_studio`, risking foreign-key `IntegrityError` when a Studio worker saves.
  - `_create_notebook` (`3493`, bound to `<Control-n>`) and `_seed_sample_notebook` (`3090`) do not check `_busy_query`, allowing `_show_welcome` to destroy `"stream_start"`/`"stream_end"` marks during active token streaming.
  - `_require_studio_ready` (`4005-4019`) omits `_busy_index`.
* **Fix:** Enforce unified busy guards (or bind async jobs to `notebook_id` and discard stale completions).

#### [ISSUE-020] Unhandled exceptions in setup and startup background workers leave UI permanently stuck
* **Category:** Reliability / UI
* **Scope:** `local_notebook/desktop.py:670-687, 708-717, 2992-3038, 3102-3112`
* **Details:** Worker threads in `_SetupDialog._refresh_async`, `_SetupDialog._run_install`, `_run_startup_check_async`, and `_refresh_status_async` have no `try...except` block. Any exception leaves `_SetupDialog._running = True` with buttons disabled forever or leaves `ollama_pill` stuck on `"Checking Ollama…"`.
* **Fix:** Wrap each worker body in `try...except Exception as exc:` and dispatch failure recovery via `_safe_after`.

### CLI, HybridClient & Google Transport

#### [ISSUE-021] CLI error branches exit with code `0` and omit exception handling / existence checks
* **Category:** Bug
* **Scope:** `local_notebook/cli.py:78-95, 112-116, 124, 154-174, 182, 224-252, 261, 281, 301, 313-359, 374-444, 488`
* **Details:**
  1. Most commands (`login --browser`, `create`, `delete`, `source add`, `ask`, `podcast`, `storyboard`, `slides`, `study-guide`, `sync`) print a red error on failure and return exit code `0` instead of raising `typer.Exit(code=1)`.
  2. `login --cookie-string`, `login --file`, `list`, `delete`, `source list` (no notebook existence check), and `chat` lack `try...except` around file/client/RPC errors; `study` (`line 488`) misses `sqlite3.Error` / `click.Abort`.
* **Fix:** Raise `typer.Exit(code=1)` on all failure paths, validate `notebook_id` in `source list`, and wrap unhandled client/IO calls in `try...except`.

#### [ISSUE-022] `HybridClient` silently drops arguments, swallows Google errors, and forces callers onto `client.local`
* **Category:** API Mismatch
* **Scope:** `local_notebook/hybrid.py:20-49, 72-83, 97-105`; `local_notebook/cli.py:161-165, 182, 208, 281-284, 448-450`
* **Details:**
  1. When `backend == "google"`, `HybridClient.query` silently drops `history` (even when `cli.py:281-284` passes `history`), `top_k`, and `on_event`; `create_notebook` drops `description`; `generate_podcast` drops `output_path`.
  2. `HybridClient.list_notebooks` (`lines 31-34`) swallows all Google exceptions and returns `[]` silently even when `backend == "google"` is explicitly requested.
  3. Unrecognized `backend` strings fall through to `self.local.*` instead of raising `ValueError`.
  4. `list_sources`, `get_source_chunk_stats`, `get_local_status`, and `seed_sample_notebook` are missing from `HybridClient`, forcing `cli.py` and `desktop.py` to reach into `client.local`.
  5. `cli.py` `source add` has no `--backend` flag, and `study` omits `mode` and `minutes` supported by `StudyService.generate`.
* **Fix:** Validate `backend`, propagate Google errors when `backend == "google"`, surface/reject unsupported Google parameters explicitly, and expose `list_sources` on `HybridClient`.

#### [ISSUE-023] Google cookie import/expiry validation bugs and Playwright `wait_for_url` race
* **Category:** Bug / Google Transport
* **Scope:** `local_notebook/google/auth.py:12-33, 40-49, 77-92`
* **Details:**
  1. `import_from_cookie_string` (`lines 40-49`) does not strip an optional `"Cookie:"` header prefix and does not validate that essential cookies were extracted, overwriting a valid `google_session.json` with `{}` on invalid input.
  2. `load_cookies` and `launch_browser_login` discard cookie `expires`/`domain` fields, so `is_authenticated` treats expired cookies as valid indefinitely.
  3. `launch_browser_login` calls `page.goto("https://notebooklm.google.com")` (`line 81`) followed immediately by `page.wait_for_url("https://notebooklm.google.com/**", timeout=120000)` (`line 85`), which can match before the login redirect completes; `browser.close()` (`line 91`) also lacks `try...finally`.
* **Fix:** Strip `"Cookie:"`, reject imports missing required auth cookies, preserve and check cookie expiry, wait for required auth cookies in `context.cookies()`, and close the browser in `finally`.

#### [ISSUE-024] Fragile `batchexecute` parser, unrefreshed CSRF/RPC cache, and unvalidated Google responses
* **Category:** Reliability / Google Transport
* **Scope:** `local_notebook/google/rpc.py:27-30, 54-97`; `local_notebook/google/client.py:15-21, 33-106`; `local_notebook/google/identifiers.py:46-58`
* **Details:**
  1. `GoogleRPCClient.decode_response` (`rpc.py:54-86`) splits on `splitlines()`, breaking on multi-line payloads, ignores `wrb.fr` error codes (`item[5]`) and `"er"` frames, and falls back to returning the outer envelope via `json.loads(clean_text)` (`lines 80-84`).
  2. `csrf_token` (`rpc.py:27-30`) and `_rpc_client` (`client.py:15-21`) cache indefinitely without invalidation on cookie updates or 400/401/403 errors; `_reqid` is hardcoded to `"100000"` (`rpc.py:97`).
  3. `GoogleNotebookLMClient.query` (`client.py:72-98`) always returns `citations=[]`, and `set_rpc_override` (`identifiers.py:46-58`) writes `RPC_OVERRIDES_PATH` without `parent.mkdir(parents=True, exist_ok=True)`.
* **Fix:** Parse `batchexecute` length-prefixed frames properly, raise explicit RPC errors on `er` / error payloads, invalidate cached auth/CSRF state on refresh, and create parent dirs in `set_rpc_override`.

### Packaging & Dependencies

#### [ISSUE-025] Frozen bundle excludes `playwright` with misleading `pip` instructions; undeclared direct dependencies
* **Category:** Packaging / Dependency
* **Scope:** `packaging/local_notebook.spec:23, 46, 59`; `local_notebook/google/auth.py:67-75`; `pyproject.toml:12-26`; `local_notebook/local/studio.py:31-34`; `packaging/build.py:71, 76`; `packaging/installer.iss:3`
* **Details:**
  1. `local_notebook.spec:46, 59` excludes `playwright`, so `local-notebook.exe login --browser` fails at `auth.py:70` and prints `pip install playwright`, which cannot work in a frozen binary.
  2. `lxml` (`slide_deck.py:1371`) and `click` (`cli.py:4`) are imported directly but omitted from `pyproject.toml:12-26`, while unused `"xlsxwriter"` is listed in `local_notebook.spec:23`.
  3. `studio.py:31-34` hardcodes Windows font paths (`C:/Windows/Fonts/segoeui.ttf`), falling back to Helvetica (missing Unicode glyphs `•`, `✓`, `→`, `—`) on Linux/macOS; version `0.3.1` is duplicated across `pyproject.toml`, `__init__.py`, `build.py`, and `installer.iss`.
* **Fix:** Check `getattr(sys, "frozen", False)` in `launch_browser_login`, declare `lxml` and `click` in `pyproject.toml`, remove unused `xlsxwriter`, add cross-platform fallback fonts in `studio.py`, and derive version dynamically in `build.py`.

### Documentation Drift & EGM Structure (`egm-drift-report` & `egm-bootstrap`)

#### [ISSUE-026] Major documentation drift across `README.md`, `docs/ARCHITECTURE.md`, `docs/CLI_AND_API.md`, and `docs/CONTRIBUTING.md`
* **Category:** Drift / Missing Doc
* **Scope:** `README.md:64, 94-100, 182-195, 206, 216`; `docs/ARCHITECTURE.md:9-69, 82-145`; `docs/CLI_AND_API.md:30-37, 111-116, 133-175`; `docs/CONTRIBUTING.md:11, 31-42, 60`
* **Details:**
  1. **Wrong clone directory:** `README.md:64` and `docs/CONTRIBUTING.md:11` specify `cd "local  notebook"` instead of `local-Notebooklm-`.
  2. **7 undocumented modules in `docs/ARCHITECTURE.md`:** `learning_ui.py`, `study_ui.py`, `local/learning.py`, `local/model_adapter.py`, `local/revision.py`, `local/study.py`, `local/study_content.py` (plus `__init__.py` files) are omitted from the topology diagram and tree.
  3. **4 undocumented SQLite tables, 2 indexes, 1 trigger in `docs/ARCHITECTURE.md`:** `study_sets`, `study_evidence`, `learning_settings`, `retrieval_feedback`, indexes `study_by_notebook` and `idx_feedback_context`, and trigger `remove_affected_study_sets` (`storage.py:136-168`) are omitted from the ER diagram and schema table.
  4. **Incomplete SDK & CLI docs:** `docs/CLI_AND_API.md` omits `study` from the CLI command table, omits defaults/constraints for `study` flags (`--count`, `--level`, `mode`, `minutes`), omits `HybridClient.study` and learning methods from the surface list (`lines 111-116`), and omits `LocalEngine` / `GoogleNotebookLMClient` signatures despite `README.md:38` claiming it documents them.
  5. **Config & env var drift:** `LOCAL_NOTEBOOK_LIGHT_MODEL`, `LOCAL_NOTEBOOK_OLLAMA_DOWNLOAD_URL`, and `NOTEBOOKLM_RPC_OVERRIDES` are missing from the env var table. `docs/CLI_AND_API.md:135` claims `settings.json` overrides built-in defaults for all env vars, whereas `config.py:112-122` only reads `llm_model`, `embed_model`, and `runtime_mode`.
  6. **Packaging & Compose omissions:** Docs omit `local-notebook.exe` (second executable built by `packaging/local_notebook.spec`), state `--noconfirm --clean` (actual: `--workpath`, `--distpath`, `--clean`), omit `playwright` exclusion in `.exe`, and omit the `ollama-init` auto-pull service in `docker-compose.yml:19-31`.
  7. **Test inventory omissions:** `README.md:206` and `docs/CONTRIBUTING.md:31-42` omit `tests/test_study.py` and `tests/test_learning.py`.
* **Fix:** Update `README.md` and `docs/*.md` to reflect all current modules, SQLite schema objects, CLI commands/defaults, `settings.json` scope, packaging outputs, and test modules.

#### [ISSUE-027] Missing EGM directory-level contracts (`egm-bootstrap`) and architecture decision records (`docs/designs/`)
* **Category:** Structure
* **Scope:** `local_notebook/README.md`, `local_notebook/local/README.md`, `local_notebook/google/README.md`, `tests/README.md`, `docs/designs/` (all absent)
* **Details:** No package or test directory has a local `README.md` ("Peanut" / "Hay" contract) documenting public interfaces, invariants, and side effects, and `docs/designs/` does not exist to record architectural trade-offs (Tkinter vs. web UI, SQLite BLOBs vs. vector DB, Thompson sampling, loopback-only adapter rules).
* **Fix:** Run `egm-bootstrap` to generate package-level `README.md` contracts and create `docs/designs/` for future feature RFCs/ADRs.

### Architecture, Maintainability & Test Coverage

#### [ISSUE-028] Duplicated Ollama HTTP/streaming/JSON logic and monolithic UI/generator files
* **Category:** Duplication / Maintainability
* **Scope:** `local_notebook/local/rag.py:201-255`, `studio.py:81-107`, `vector_store.py:208-230`, `model_adapter.py:11-44, 114-116`, `bootstrap.py:251-268, 334-350, 1077-1178`, `slide_deck.py:37-55`; `desktop.py` (4,190 lines), `slide_deck.py` (1,604 lines), `bootstrap.py` (1,388 lines)
* **Details:**
  1. Ollama `/api/chat`, NDJSON streaming, `/api/tags` model filtering, and JSON extraction are reimplemented independently across 5 modules (`model_adapter.installed()` uses a weaker `"embed" in name.lower()` check than `bootstrap.py`'s `_EMBEDDING_MODEL_HINTS`).
  2. `desktop.py`, `slide_deck.py`, and `bootstrap.py` bundle unrelated responsibilities (dialogs, canvas vector drawing, async workers; LLM planning vs. HTML/MD/PPTX/PDF exporters + OOXML QA; hardware probing vs. Docker/winget installers) into single massive files.
* **Fix:** Extract a shared `ollama_client.py` (with an optional `loopback_only` flag) and split `desktop.py`, `slide_deck.py`, and `bootstrap.py` along UI/exporter/installer boundaries.

#### [ISSUE-029] Unnecessary `LlamaIndexRetriever` wrapper & heavy `llama-index-core` bundle dependency
* **Category:** Maintainability / Bloat
* **Scope:** `local_notebook/local/llama_retriever.py:18-78`; `local_notebook/local/rag.py:10, 25, 76-78`; `pyproject.toml:21`; `packaging/local_notebook.spec:9, 32-33`
* **Details:** `GroundedRAG` wraps `VectorStore` in `LlamaIndexRetriever`, which calls `vector_store.retrieve()`, allocates `TextNode` and `NodeWithScore` objects, and immediately unwraps them back into `List[Tuple[Chunk, float]]`. `retrieve_nodes()` has zero other callers, yet `llama-index-core>=0.12.0` and `tiktoken` data files are bundled into the installer.
* **Fix:** Call `self.vector_store.retrieve(...)` directly in `GroundedRAG.generate_answer` and move `llama-index-core` out of core dependencies if no external integration requires `NodeWithScore`.

#### [ISSUE-030] Dead `"multiple"` checkbox branch in `study_ui.py`
* **Category:** Dead Code
* **Scope:** `local_notebook/study_ui.py:289-307, 443`; `local_notebook/local/study.py:78-79, 204-205`; `local_notebook/local/revision.py:10-11`
* **Details:** `StudyWindow.play` branches on `multi = item.kind == "multiple"` to build `tk.Checkbutton` widgets, and `results()` checks `QUIZ_TYPES`, but `StudyService.generate` and `StudyService.validate` reject `"multiple"` with `ValueError` and `QUIZ_TYPES` omits it.
* **Fix:** Remove the unreachable `"multiple"` branch in `study_ui.py` or implement `"multiple"` end-to-end.

#### [ISSUE-031] Unmocked Ollama/startup calls in tests and untested critical paths
* **Category:** Test Gap
* **Scope:** `tests/test_rag.py:72-143`; `tests/test_ui_markdown.py:97-145, 298-366`; `tests/test_study.py`; `tests/test_podcast.py`; `tests/test_google_rpc.py`; `local_notebook/desktop.py`, `study_ui.py`, `study_content.py`, `revision.py`, `audio_overview.py`, `google/`
* **Details:**
  1. `test_rag.py:72-143` does not mock Ollama HTTP calls and branches conditionally on `_dense_available`, leaving `_post_ollama_chat`, `_stream_ollama_chat`, and `_contextualize_query` untested under mocked responses.
  2. `test_ui_markdown.py:98, 298` fail to patch `_run_startup_check_async`, allowing `LocalNotebookDesktop.__init__` (`desktop.py:2289`) to schedule startup checks (and line 99 opens the user's real DB via `HybridClient()`).
  3. Critical paths lack unit tests: `study_content.main_content()` edge/header filtering, `StudySet.export()` CSV formula-injection escaping, `StudyWindow.generate()` queue/cancel, `FeedbackBar`/`LearningSettings` error paths, `desktop.py` async worker callbacks, `audio_overview.py:render_audio`, and `google/auth.py` + `google/client.py`.
* **Fix:** Isolate `test_rag.py` and `test_ui_markdown.py` with `tmp_path` DBs and mocked HTTP/startup hooks, and add unit tests for the untested study, UI, audio, and Google transport paths.

---

## Nits

* **[ISSUE-032] API key in URL query string (`local_notebook/local/rag.py:286`):** Gemini key is passed via `?key={gemini_key}` instead of `x-goog-api-key` header, risking exposure in HTTP logs/tracebacks.
* **[ISSUE-033] N+1 query & full-table deserialization (`local_notebook/local/storage.py:257-276, 442-444, 538-540`):** `list_notebooks()` runs a `SELECT COUNT(*)` per notebook instead of `LEFT JOIN ... GROUP BY`; `get_latest_podcast()` and `get_latest_slide_deck()` fetch and deserialize all rows instead of `LIMIT 1`.
* **[ISSUE-034] Unused fields, methods, exports, and parameters:** `Podcast.duration_seconds` (`models.py:79`) is never populated/persisted; `LocalStorage.get_latest_slide_deck` (`storage.py:538`), `LlamaIndexRetriever.retrieve_nodes` (`llama_retriever.py:28`), `set_rpc_override` (`google/identifiers.py:46`, exported in `google/__init__.py`), and 4 entries in `DEFAULT_RPC_IDENTIFIERS` (`GET_NOTEBOOK`, `ADD_SOURCE_URL`, `ADD_SOURCE_TEXT`, `GET_AUDIO_STATUS`) have zero callers; `source_map` in `GroundedRAG._extractive_fallback` (`rag.py:331`) is unused; `Source.source_type` `"youtube"` (`models.py:21`) has no ingestion handler.
* **[ISSUE-035] Unsanitized `item_id` in export paths (`local_notebook/local/studio.py:20`, `slide_deck.py:755, 957`):** `safe_export_path` sanitizes `title` but interpolates `item_id`/`deck.id` directly, and `export_html`/`export_markdown` duplicate sanitization instead of calling `safe_export_path`.
* **[ISSUE-036] Fragile SQLite `BEGIN IMMEDIATE` inside `with conn:` (`local_notebook/local/storage.py:189`):** Relies on `isolation_level=""` and being the first statement on `conn`.
* **[ISSUE-037] Unguarded `float(size[1])` & skipped `card` validation (`model_adapter.py:58-59`, `study.py:185`):** Malformed `parameter_size` values like `"."` raise `ValueError`; offline `"card"` items skip `validate()`.
* **[ISSUE-038] Missing `try...except` in Studio dialog export/edit handlers (`desktop.py:1911-1965, 2105-2114`) & touchpad scroll zeroing (`study_ui.py:58`):** Export HTML/MD, theme change, condense, and save-markdown handlers lack error dialogs; `-int(e.delta/120)` evaluates to `0` on precision touchpads (`abs(delta) < 120`).
* **[ISSUE-039] Desktop Studio omits/mislabels `faq` notes (`desktop.py:2783-2790, 3902-3905`):** No FAQ Studio tile exists, and `_refresh_studio_outputs` labels any non-`"briefing"` note (including `"faq"`) as `"STUDY GUIDE"`.
* **[ISSUE-040] Duplicated OS file-open and PPTX/PDF export dialog code (`desktop.py:1967-2028, 2138-2142, 2187`):** `os.startfile`/`webbrowser.open` and `asksaveasfilename` blocks are repeated across dialogs.
* **[ISSUE-041] `docker-compose.yml` unbounded wait loop and unused installer inclusion (`docker-compose.yml:26-31`, `local_notebook.spec:30`, `installer.iss:33`):** `ollama-init` loops forever without a timeout, hardcodes models instead of env vars, and `docker-compose.yml` is bundled into the Windows installer though `bootstrap.py` never uses it.
* **[ISSUE-042] Minor doc mismatches (`docs/ARCHITECTURE.md`, `docs/CLI_AND_API.md`, `README.md`):**
  - `docs/ARCHITECTURE.md:174-183, 243` and `docs/CLI_AND_API.md:159, 169`: inconsistent `---` dividers, unnumbered H2s (`## Local study sessions`, `## Study Studio`), missing backticks on `--source`/`--instructions`, and `README.md:152, 164` missing `---` dividers.
  - `docs/ARCHITECTURE.md:167-173`: `GroundedRAG.generate_answer` defaults `top_k=4` vs `LocalEngine.query`/`HybridClient.query` `top_k=5`; `_contextualize_query` uses `history[-4:]` vs `_MAX_HISTORY_TURNS=6`; omits cloud fallback models (`gemini-1.5-flash`, `gpt-4o-mini`) and `_extractive_fallback`.
  - `docs/ARCHITECTURE.md:135-143, 206-208, 228-234, 238-241`: omits `created_at` columns, `slide_count` `4..12` clamp, `5000` EMU bounds tolerance, `SLIDES_DIR` default for Studio PDF export, `vram_gb >= 5.5` threshold, `winget` installers, `__Secure-1PSID` cookie, and `GoogleNotebookLMClient.query` returning `citations=[]`.
* **[ISSUE-043] `save_podcast` uses `INSERT INTO` while `save_slide_deck`/`save_studio_note` use `INSERT OR REPLACE` (`storage.py:429-550`):** Inconsistent persistence semantics across studio artifacts.
* **[ISSUE-044] `document_parser.chunk_document` slices oversized paragraphs at raw character boundaries (`parsers.py:161-170`):** Word-boundary alignment is only applied in `_overlap_tail`, not when splitting paragraphs larger than `chunk_size`.
* **[ISSUE-045] `build.py` never prunes old `LocalNotebook-previous-*` backup directories (`packaging/build.py:51-54`):** Repeated builds accumulate full 150MB+ backup directories under `dist/`.
* **[ISSUE-046] `GoogleNotebookLMClient.delete_notebook` unconditionally returns `True` (`google/client.py:70`):** Does not verify whether the RPC payload succeeded or failed.
