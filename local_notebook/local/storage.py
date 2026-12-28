"""SQLite storage layer for local notebooks, sources, chunks, and podcasts."""
import sqlite3
import json
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import numpy as np
from local_notebook.config import DB_PATH
from local_notebook.models import (
    Notebook, Source, Chunk, Citation, Podcast, PodcastTurn, SlideDeck, SlideItem,
    StudioNote, RetrievalDecision, ResearchStep, ResearchReport,
)


class LocalStorage:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS notebooks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT,
                    backend TEXT DEFAULT 'local',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sources (
                    id TEXT PRIMARY KEY,
                    notebook_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    path_or_url TEXT,
                    raw_text TEXT,
                    char_count INTEGER,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (notebook_id) REFERENCES notebooks (id) ON DELETE CASCADE
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    notebook_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    start_char INTEGER,
                    end_char INTEGER,
                    page_number INTEGER,
                    FOREIGN KEY (source_id) REFERENCES sources (id) ON DELETE CASCADE,
                    FOREIGN KEY (notebook_id) REFERENCES notebooks (id) ON DELETE CASCADE
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS podcasts (
                    id TEXT PRIMARY KEY,
                    notebook_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    transcript_json TEXT NOT NULL,
                    audio_path TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (notebook_id) REFERENCES notebooks (id) ON DELETE CASCADE
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS chunk_embeddings (
                    chunk_id TEXT PRIMARY KEY,
                    notebook_id TEXT NOT NULL,
                    model TEXT NOT NULL,
                    dim INTEGER NOT NULL,
                    vector_blob BLOB NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (chunk_id) REFERENCES chunks (id) ON DELETE CASCADE,
                    FOREIGN KEY (notebook_id) REFERENCES notebooks (id) ON DELETE CASCADE
                )
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_chunk_embeddings_nb_model
                ON chunk_embeddings (notebook_id, model)
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS slide_decks (
                    id TEXT PRIMARY KEY,
                    notebook_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    topic TEXT DEFAULT '',
                    theme_id TEXT DEFAULT 'midnight_plum',
                    brand_label TEXT DEFAULT 'LOCAL NOTEBOOK',
                    angle_title TEXT DEFAULT '',
                    slides_json TEXT NOT NULL,
                    html_path TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (notebook_id) REFERENCES notebooks (id) ON DELETE CASCADE
                )
            """)
            existing_cols = {
                row["name"]
                for row in cursor.execute("PRAGMA table_info(slide_decks)").fetchall()
            }
            for col_name, col_def in (
                ("theme_id", "TEXT DEFAULT 'midnight_plum'"),
                ("brand_label", "TEXT DEFAULT 'LOCAL NOTEBOOK'"),
                ("angle_title", "TEXT DEFAULT ''"),
            ):
                if col_name not in existing_cols:
                    cursor.execute(f"ALTER TABLE slide_decks ADD COLUMN {col_name} {col_def}")
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS studio_notes (
                    id TEXT PRIMARY KEY,
                    notebook_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content_markdown TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (notebook_id) REFERENCES notebooks (id) ON DELETE CASCADE
                )
            """)
            cursor.executescript("""
                CREATE TABLE IF NOT EXISTS study_sets (
                    id TEXT PRIMARY KEY,
                    notebook_id TEXT NOT NULL REFERENCES notebooks(id) ON DELETE CASCADE,
                    data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS study_by_notebook ON study_sets(notebook_id);
                CREATE TABLE IF NOT EXISTS study_evidence (
                    study_id TEXT REFERENCES study_sets(id) ON DELETE CASCADE,
                    chunk_id TEXT REFERENCES chunks(id) ON DELETE CASCADE,
                    PRIMARY KEY(study_id, chunk_id)
                );
                CREATE TRIGGER IF NOT EXISTS remove_affected_study_sets BEFORE DELETE ON chunks
                BEGIN
                    DELETE FROM study_sets WHERE id IN
                        (SELECT study_id FROM study_evidence WHERE chunk_id=OLD.id);
                END;
                CREATE TABLE IF NOT EXISTS learning_settings (
                    notebook_id TEXT PRIMARY KEY REFERENCES notebooks(id) ON DELETE CASCADE,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1))
                );
                CREATE TABLE IF NOT EXISTS retrieval_feedback (
                    notebook_id TEXT NOT NULL REFERENCES notebooks(id) ON DELETE CASCADE,
                    answer_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    helpful INTEGER NOT NULL CHECK (helpful IN (0, 1)),
                    rated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (notebook_id, answer_id)
                );
                CREATE TABLE IF NOT EXISTS research_reports (
                    id TEXT PRIMARY KEY,
                    notebook_id TEXT NOT NULL REFERENCES notebooks(id) ON DELETE CASCADE,
                    topic TEXT NOT NULL,
                    depth TEXT NOT NULL DEFAULT 'standard',
                    executive_summary TEXT NOT NULL,
                    report_markdown TEXT NOT NULL,
                    steps_json TEXT NOT NULL,
                    citations_json TEXT NOT NULL,
                    gaps_json TEXT NOT NULL,
                    web_sources_added INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_research_reports_nb ON research_reports(notebook_id);
                CREATE INDEX IF NOT EXISTS idx_feedback_context
                    ON retrieval_feedback(notebook_id, category, strategy);
            """)
            conn.commit()

    def set_learning_enabled(self, notebook_id: str, enabled: bool) -> None:
        with self._get_connection() as conn, conn:
            conn.execute("""
                INSERT INTO learning_settings VALUES (?, ?)
                ON CONFLICT(notebook_id) DO UPDATE SET enabled=excluded.enabled
            """, (notebook_id, int(enabled)))

    def reset_learning(self, notebook_id: str) -> None:
        with self._get_connection() as conn, conn:
            conn.execute("DELETE FROM retrieval_feedback WHERE notebook_id=?", (notebook_id,))

    def record_feedback(self, notebook_id: str, decision: RetrievalDecision,
                        helpful: Optional[bool]) -> None:
        with self._get_connection() as conn, conn:
            key = (notebook_id, decision.answer_id)
            if helpful is None:
                conn.execute("DELETE FROM retrieval_feedback WHERE notebook_id=? AND answer_id=?", key)
                return
            conn.execute("BEGIN IMMEDIATE")
            if not self._learning_enabled(conn, notebook_id):
                raise ValueError("Learning is disabled for this notebook.")
            conn.execute("""
                INSERT INTO retrieval_feedback (notebook_id, answer_id, category, strategy, helpful)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(notebook_id, answer_id) DO UPDATE SET
                    helpful=excluded.helpful, rated_at=CURRENT_TIMESTAMP
            """, (*key, decision.category, decision.strategy, int(helpful)))

    @staticmethod
    def _learning_enabled(conn: sqlite3.Connection, notebook_id: str) -> bool:
        row = conn.execute("SELECT enabled FROM learning_settings WHERE notebook_id=?",
                           (notebook_id,)).fetchone()
        return row is None or bool(row[0])

    def learning_counts(self, notebook_id: str, category: Optional[str] = None
                        ) -> Tuple[bool, Dict[str, Tuple[int, int]]]:
        with self._get_connection() as conn:
            enabled = self._learning_enabled(conn, notebook_id)
            if category and not enabled:
                return False, {}
            query = """SELECT strategy, SUM(helpful), COUNT(*) - SUM(helpful)
                       FROM retrieval_feedback WHERE notebook_id=?"""
            params = [notebook_id]
            if category:
                query += " AND category=?"
                params.append(category)
            rows = conn.execute(query + " GROUP BY strategy", params)
            return enabled, {name: (wins, losses) for name, wins, losses in rows}

    # Notebook CRUD
    def create_notebook(self, title: str, description: str = "", backend: str = "local") -> Notebook:
        notebook_id = str(uuid.uuid4())[:8]
        now = datetime.utcnow().isoformat()
        with self._get_connection() as conn:
            conn.execute(
                "INSERT INTO notebooks (id, title, description, backend, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (notebook_id, title, description, backend, now, now)
            )
            conn.commit()
        return Notebook(
            id=notebook_id,
            title=title,
            description=description,
            backend=backend,
            created_at=datetime.fromisoformat(now),
            updated_at=datetime.fromisoformat(now),
            source_count=0
        )

    def get_notebook(self, notebook_id: str) -> Optional[Notebook]:
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
            if not row:
                return None
            count_row = conn.execute("SELECT COUNT(*) as count FROM sources WHERE notebook_id = ?", (notebook_id,)).fetchone()
            source_count = count_row["count"] if count_row else 0
            return Notebook(
                id=row["id"],
                title=row["title"],
                description=row["description"],
                backend=row["backend"],
                created_at=datetime.fromisoformat(row["created_at"]),
                updated_at=datetime.fromisoformat(row["updated_at"]),
                source_count=source_count
            )

    def list_notebooks(self, backend: Optional[str] = None) -> List[Notebook]:
        with self._get_connection() as conn:
            if backend:
                rows = conn.execute("SELECT * FROM notebooks WHERE backend = ? ORDER BY updated_at DESC", (backend,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM notebooks ORDER BY updated_at DESC").fetchall()
            
            result = []
            for row in rows:
                count_row = conn.execute("SELECT COUNT(*) as count FROM sources WHERE notebook_id = ?", (row["id"],)).fetchone()
                result.append(Notebook(
                    id=row["id"],
                    title=row["title"],
                    description=row["description"],
                    backend=row["backend"],
                    created_at=datetime.fromisoformat(row["created_at"]),
                    updated_at=datetime.fromisoformat(row["updated_at"]),
                    source_count=count_row["count"] if count_row else 0
                ))
            return result

    def delete_notebook(self, notebook_id: str) -> bool:
        with self._get_connection() as conn:
            cursor = conn.execute("DELETE FROM notebooks WHERE id = ?", (notebook_id,))
            conn.commit()
            return cursor.rowcount > 0

    def rename_notebook(self, notebook_id: str, new_title: str) -> bool:
        """Renames an existing local notebook and updates its timestamp."""
        now = datetime.utcnow().isoformat()
        with self._get_connection() as conn:
            cursor = conn.execute(
                "UPDATE notebooks SET title = ?, updated_at = ? WHERE id = ?",
                (new_title.strip(), now, notebook_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    # Source CRUD
    def add_source(self, notebook_id: str, title: str, source_type: str, raw_text: str, path_or_url: Optional[str] = None) -> Source:
        source_id = str(uuid.uuid4())[:8]
        now = datetime.utcnow().isoformat()
        char_count = len(raw_text)
        with self._get_connection() as conn:
            conn.execute(
                """INSERT INTO sources (id, notebook_id, title, source_type, path_or_url, raw_text, char_count, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (source_id, notebook_id, title, source_type, path_or_url, raw_text, char_count, now)
            )
            conn.execute("UPDATE notebooks SET updated_at = ? WHERE id = ?", (now, notebook_id))
            conn.commit()
        return Source(
            id=source_id,
            notebook_id=notebook_id,
            title=title,
            source_type=source_type,
            path_or_url=path_or_url,
            raw_text=raw_text,
            char_count=char_count,
            created_at=datetime.fromisoformat(now)
        )

    def list_sources(self, notebook_id: str) -> List[Source]:
        with self._get_connection() as conn:
            rows = conn.execute("SELECT * FROM sources WHERE notebook_id = ? ORDER BY created_at ASC", (notebook_id,)).fetchall()
            return [
                Source(
                    id=row["id"],
                    notebook_id=row["notebook_id"],
                    title=row["title"],
                    source_type=row["source_type"],
                    path_or_url=row["path_or_url"],
                    raw_text=row["raw_text"],
                    char_count=row["char_count"],
                    created_at=datetime.fromisoformat(row["created_at"])
                )
                for row in rows
            ]

    def delete_source(self, source_id: str) -> bool:
        """Deletes a source and cascades to its chunks and embeddings."""
        with self._get_connection() as conn:
            cursor = conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
            conn.commit()
            return cursor.rowcount > 0

    def get_source_chunk_stats(self, notebook_id: str, model: str) -> Dict[str, Tuple[int, int]]:
        """Returns {source_id: (total_chunks, embedded_chunks)} for a notebook."""
        with self._get_connection() as conn:
            rows = conn.execute(
                """
                SELECT c.source_id,
                       COUNT(c.id) AS total_chunks,
                       COUNT(e.chunk_id) AS embedded_chunks
                FROM chunks c
                LEFT JOIN chunk_embeddings e
                    ON e.chunk_id = c.id AND e.model = ?
                WHERE c.notebook_id = ?
                GROUP BY c.source_id
                """,
                (model, notebook_id),
            ).fetchall()
        return {
            row["source_id"]: (int(row["total_chunks"]), int(row["embedded_chunks"]))
            for row in rows
        }

    # Chunks CRUD
    def save_chunks(self, chunks: List[Chunk]):
        with self._get_connection() as conn:
            for c in chunks:
                conn.execute(
                    """INSERT INTO chunks (id, source_id, notebook_id, chunk_index, text, start_char, end_char, page_number)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (c.id, c.source_id, c.notebook_id, c.chunk_index, c.text, c.start_char, c.end_char, c.page_number)
                )
            conn.commit()

    def get_chunks_for_notebook(self, notebook_id: str) -> List[Chunk]:
        with self._get_connection() as conn:
            rows = conn.execute("SELECT * FROM chunks WHERE notebook_id = ? ORDER BY source_id, chunk_index", (notebook_id,)).fetchall()
            return [
                Chunk(
                    id=row["id"],
                    source_id=row["source_id"],
                    notebook_id=row["notebook_id"],
                    chunk_index=row["chunk_index"],
                    text=row["text"],
                    start_char=row["start_char"],
                    end_char=row["end_char"],
                    page_number=row["page_number"]
                )
                for row in rows
            ]

    # Embedding persistence
    def save_embeddings(self, entries: List[Tuple[str, str, str, np.ndarray]]) -> None:
        """Persists (chunk_id, notebook_id, model, vector) embeddings as float32 blobs."""
        if not entries:
            return
        now = datetime.utcnow().isoformat()
        rows = []
        for chunk_id, notebook_id, model, vector in entries:
            vec = np.asarray(vector, dtype=np.float32).ravel()
            rows.append((chunk_id, notebook_id, model, int(vec.shape[0]), vec.tobytes(), now))

        with self._get_connection() as conn:
            conn.executemany(
                """INSERT OR REPLACE INTO chunk_embeddings
                   (chunk_id, notebook_id, model, dim, vector_blob, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                rows,
            )
            conn.commit()

    def get_embeddings_for_notebook(self, notebook_id: str, model: str) -> Dict[str, np.ndarray]:
        """Loads persisted float32 embeddings for a notebook filtered by embedding model."""
        with self._get_connection() as conn:
            rows = conn.execute(
                """SELECT chunk_id, dim, vector_blob FROM chunk_embeddings
                   WHERE notebook_id = ? AND model = ?""",
                (notebook_id, model),
            ).fetchall()

        vectors: Dict[str, np.ndarray] = {}
        for row in rows:
            vec = np.frombuffer(row["vector_blob"], dtype=np.float32)
            if vec.shape[0] == row["dim"]:
                vectors[row["chunk_id"]] = vec.astype(float, copy=False)
        return vectors

    # Podcast storage
    def save_podcast(self, podcast: Podcast):
        podcast_id = podcast.id or str(uuid.uuid4())[:8]
        now = datetime.utcnow().isoformat()
        transcript_json = json.dumps([t.model_dump() for t in podcast.transcript])
        with self._get_connection() as conn:
            conn.execute(
                """INSERT INTO podcasts (id, notebook_id, title, transcript_json, audio_path, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (podcast_id, podcast.notebook_id, podcast.title, transcript_json, podcast.audio_path, now)
            )
            conn.commit()
        podcast.id = podcast_id

    def get_latest_podcast(self, notebook_id: str) -> Optional[Podcast]:
        podcasts = self.list_podcasts(notebook_id)
        return podcasts[0] if podcasts else None

    def list_podcasts(self, notebook_id: str) -> List[Podcast]:
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM podcasts WHERE notebook_id = ? ORDER BY created_at DESC",
                (notebook_id,),
            ).fetchall()
        results: List[Podcast] = []
        for row in rows:
            turns_data = json.loads(row["transcript_json"])
            turns = [PodcastTurn(**t) for t in turns_data]
            results.append(
                Podcast(
                    id=row["id"],
                    notebook_id=row["notebook_id"],
                    title=row["title"],
                    transcript=turns,
                    audio_path=row["audio_path"],
                    created_at=datetime.fromisoformat(row["created_at"]),
                )
            )
        return results

    def delete_podcast(self, podcast_id: str) -> bool:
        with self._get_connection() as conn:
            cursor = conn.execute("DELETE FROM podcasts WHERE id = ?", (podcast_id,))
            conn.commit()
            return cursor.rowcount > 0

    # Slide Deck storage
    def save_slide_deck(self, deck: SlideDeck) -> SlideDeck:
        deck_id = deck.id or str(uuid.uuid4())[:8]
        now = datetime.utcnow().isoformat()
        slides_json = json.dumps([s.model_dump() for s in deck.slides])
        with self._get_connection() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO slide_decks
                   (id, notebook_id, title, topic, theme_id, brand_label, angle_title, slides_json, html_path, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    deck_id,
                    deck.notebook_id,
                    deck.title,
                    deck.topic,
                    deck.theme_id,
                    deck.brand_label,
                    deck.angle_title,
                    slides_json,
                    deck.html_path,
                    now,
                ),
            )
            conn.commit()
        return SlideDeck(
            id=deck_id,
            notebook_id=deck.notebook_id,
            title=deck.title,
            topic=deck.topic,
            theme_id=deck.theme_id,
            brand_label=deck.brand_label,
            angle_title=deck.angle_title,
            slides=deck.slides,
            html_path=deck.html_path,
            created_at=datetime.fromisoformat(now),
        )

    def list_slide_decks(self, notebook_id: str) -> List[SlideDeck]:
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM slide_decks WHERE notebook_id = ? ORDER BY created_at DESC",
                (notebook_id,),
            ).fetchall()
        decks: List[SlideDeck] = []
        for row in rows:
            raw_slides = json.loads(row["slides_json"])
            slides = [SlideItem(**item) for item in raw_slides]
            keys = row.keys()
            decks.append(
                SlideDeck(
                    id=row["id"],
                    notebook_id=row["notebook_id"],
                    title=row["title"],
                    topic=row["topic"] or "",
                    theme_id=row["theme_id"] if "theme_id" in keys and row["theme_id"] else "midnight_plum",
                    brand_label=row["brand_label"] if "brand_label" in keys and row["brand_label"] else "LOCAL NOTEBOOK",
                    angle_title=row["angle_title"] if "angle_title" in keys and row["angle_title"] else "",
                    slides=slides,
                    html_path=row["html_path"],
                    created_at=datetime.fromisoformat(row["created_at"]),
                )
            )
        return decks

    def get_latest_slide_deck(self, notebook_id: str) -> Optional[SlideDeck]:
        decks = self.list_slide_decks(notebook_id)
        return decks[0] if decks else None

    def delete_slide_deck(self, deck_id: str) -> bool:
        with self._get_connection() as conn:
            cursor = conn.execute("DELETE FROM slide_decks WHERE id = ?", (deck_id,))
            conn.commit()
            return cursor.rowcount > 0

    # Studio Notes storage (Study Guide / Briefing / FAQ)
    def save_studio_note(self, note: StudioNote) -> StudioNote:
        note_id = note.id or str(uuid.uuid4())[:8]
        now = datetime.utcnow().isoformat()
        with self._get_connection() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO studio_notes
                   (id, notebook_id, kind, title, content_markdown, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (note_id, note.notebook_id, note.kind, note.title, note.content_markdown, now),
            )
            conn.commit()
        return StudioNote(
            id=note_id,
            notebook_id=note.notebook_id,
            kind=note.kind,
            title=note.title,
            content_markdown=note.content_markdown,
            created_at=datetime.fromisoformat(now),
        )

    def list_studio_notes(self, notebook_id: str) -> List[StudioNote]:
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM studio_notes WHERE notebook_id = ? ORDER BY created_at DESC",
                (notebook_id,),
            ).fetchall()
        return [
            StudioNote(
                id=row["id"],
                notebook_id=row["notebook_id"],
                kind=row["kind"],
                title=row["title"],
                content_markdown=row["content_markdown"],
                created_at=datetime.fromisoformat(row["created_at"]),
            )
            for row in rows
        ]

    def delete_studio_note(self, note_id: str) -> bool:
        with self._get_connection() as conn:
            cursor = conn.execute("DELETE FROM studio_notes WHERE id = ?", (note_id,))
            conn.commit()
            return cursor.rowcount > 0

    def save_study(self, deck):
        with self._get_connection() as conn, conn:
            conn.execute("""INSERT INTO study_sets VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET data=excluded.data
                WHERE study_sets.notebook_id=excluded.notebook_id""",
                (deck.id, deck.notebook_id, deck.model_dump_json()))
            if not conn.execute("SELECT changes()").fetchone()[0]:
                raise ValueError("Notebook mismatch")
            conn.execute("DELETE FROM study_evidence WHERE study_id=?", (deck.id,))
            for chunk in {item.chunk_id for item in deck.items}:
                if not conn.execute("""INSERT INTO study_evidence
                    SELECT ?, id FROM chunks WHERE notebook_id=? AND id=?""",
                    (deck.id, deck.notebook_id, chunk)).rowcount:
                    raise ValueError("Study source no longer available")

    def list_study(self, notebook_id):
        from local_notebook.local.revision import StudySet
        with self._get_connection() as conn:
            return [StudySet.model_validate_json(row[0]) for row in conn.execute(
                "SELECT data FROM study_sets WHERE notebook_id=? ORDER BY rowid DESC",
                (notebook_id,))]

    def delete_study(self, notebook_id, deck_id):
        with self._get_connection() as conn, conn:
            conn.execute("DELETE FROM study_sets WHERE notebook_id=? AND id=?", (notebook_id, deck_id))

    # Deep Research Dossiers
    def save_research_report(self, report: ResearchReport) -> ResearchReport:
        report_id = report.id or str(uuid.uuid4())[:8]
        now = datetime.utcnow().isoformat()
        with self._get_connection() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO research_reports
                   (id, notebook_id, topic, depth, executive_summary, report_markdown,
                    steps_json, citations_json, gaps_json, web_sources_added, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    report_id,
                    report.notebook_id,
                    report.topic,
                    report.depth,
                    report.executive_summary,
                    report.report_markdown,
                    json.dumps([s.model_dump() for s in report.steps]),
                    json.dumps([c.model_dump() for c in report.citations]),
                    json.dumps(list(report.gaps)),
                    int(report.web_sources_added),
                    now,
                ),
            )
            conn.commit()
        return ResearchReport(
            id=report_id,
            notebook_id=report.notebook_id,
            topic=report.topic,
            depth=report.depth,
            executive_summary=report.executive_summary,
            report_markdown=report.report_markdown,
            steps=report.steps,
            citations=report.citations,
            gaps=report.gaps,
            web_sources_added=report.web_sources_added,
            created_at=datetime.fromisoformat(now),
        )

    def list_research_reports(self, notebook_id: str) -> List[ResearchReport]:
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM research_reports WHERE notebook_id = ? ORDER BY created_at DESC",
                (notebook_id,),
            ).fetchall()
        return [self._row_to_research_report(row) for row in rows]

    def get_research_report(self, report_id: str) -> Optional[ResearchReport]:
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM research_reports WHERE id = ?",
                (report_id,),
            ).fetchone()
        return self._row_to_research_report(row) if row else None

    def delete_research_report(self, report_id: str) -> bool:
        with self._get_connection() as conn:
            cursor = conn.execute("DELETE FROM research_reports WHERE id = ?", (report_id,))
            conn.commit()
            return cursor.rowcount > 0

    @staticmethod
    def _row_to_research_report(row: sqlite3.Row) -> ResearchReport:
        return ResearchReport(
            id=row["id"],
            notebook_id=row["notebook_id"],
            topic=row["topic"],
            depth=row["depth"],
            executive_summary=row["executive_summary"],
            report_markdown=row["report_markdown"],
            steps=[ResearchStep(**item) for item in json.loads(row["steps_json"])],
            citations=[Citation(**item) for item in json.loads(row["citations_json"])],
            gaps=json.loads(row["gaps_json"]),
            web_sources_added=int(row["web_sources_added"]),
            created_at=datetime.fromisoformat(row["created_at"]),
        )
