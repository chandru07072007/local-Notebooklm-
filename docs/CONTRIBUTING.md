# Contributing & Release Engineering

Engineering standards, test verification rules, and Windows installer build procedures for `local-notebook`.

---

## 1. Local Development Setup

```bash
git clone https://github.com/chandru07072007/local-Notebooklm-.git
cd "local  notebook"
pip install -e ".[dev]"
```

Optional extras:
- Browser login tests / Google auth flow: `pip install ".[browser]" && playwright install chromium`
- Windows standalone bundling: `pip install ".[packaging]"`

---

## 2. Testing Standards

Run the complete test suite before opening a PR or cutting a build:

```bash
python -m pytest tests/ -v
```

### Suite Breakdown

| Test File | Scope |
|---|---|
| `tests/test_bootstrap.py` | SQLite checks, tag matching, auto-setup wizard, Docker port fallback (`11434` -> `11435`), system model reuse |
| `tests/test_local_storage.py` | CRUD, cascade deletes, persisted binary embeddings, notebook rename & chunk stats |
| `tests/test_parsers.py` | Markdown/HTML extraction, overlap offsets, page tracking |
| `tests/test_rag.py` | Hybrid cosine + TF-IDF scoring, abstention on out-of-scope queries, `[n]` citation tokens, live events |
| `tests/test_studio.py` | Storyboard critique, locked `BrandTheme` master rules, PPTX/PDF/Study Guide PDF export, OOXML validation |
| `tests/test_ui_markdown.py` | CommonMark/GFM token rendering, Pygments code highlighting, Tkinter chat ordering & studio viewer |
| `tests/test_podcast.py` | Dual-host script formatting and audio output generation |
| `tests/test_google_rpc.py` | `batchexecute` request serialization, response parsing, runtime overrides |
| `tests/test_cli.py` | Typer CLI `status`, notebook lifecycle, and output contracts |
| `tests/test_promo_video.py` | Optional local check for gitignored `promo/` renderer (`skipif` auto-skipped when absent) |

### Invariants Required for All Changes
1. **Offline Isolation**: Unit tests must never require live external network calls or an active Gemini/OpenAI key (`LOCAL_NOTEBOOK_LOCAL_ONLY=1`).
2. **PPTX Integrity Gate**: Any change to `local_notebook/local/slide_deck.py` or `brand_themes.py` must pass `SlideDeckGenerator.validate_pptx(path)` with `valid == True` and `errors == []`.
3. **Database Schema**: All new foreign-keyed tables must specify `ON DELETE CASCADE` and verify cascade cleanup in `test_local_storage.py`.
4. **Repository Hygiene**: Keep large generated artifacts (`dist/`, `build/`, `promo/`, `*.db`, `*.mp3`, `*.mp4`) out of version control (enforced by `.gitignore`).

---

## 3. Windows Release Build (`packaging/`)

Build targets produce portable bundles under `dist/LocalNotebook/` and an Inno Setup installer under `dist/`:

```bash
python packaging/build.py
```

1. **Stage 1 (`PyInstaller`)**: Executes `packaging/local_notebook.spec` (`--noconfirm --clean`) producing `dist/LocalNotebook/LocalNotebook.exe`.
2. **Stage 2 (`ISCC.exe`)**: If Inno Setup 6 (`winget install -e --id JRSoftware.InnoSetup`) is installed, compiles `packaging/installer.iss` into `dist/LocalNotebookSetup-0.1.0.exe`.

Smoke test the built GUI executable after packaging to confirm zero missing hidden imports or frozen resource path errors (`sys._MEIPASS`).
