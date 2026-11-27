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
from local_notebook.models import Notebook, Source, Chunk, Podcast, PodcastTurn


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
            conn.commit()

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
        podcast_id = str(uuid.uuid4())[:8]
        now = datetime.utcnow().isoformat()
        transcript_json = json.dumps([t.model_dump() for t in podcast.transcript])
        with self._get_connection() as conn:
            conn.execute(
                """INSERT INTO podcasts (id, notebook_id, title, transcript_json, audio_path, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (podcast_id, podcast.notebook_id, podcast.title, transcript_json, podcast.audio_path, now)
            )
            conn.commit()

    def get_latest_podcast(self, notebook_id: str) -> Optional[Podcast]:
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM podcasts WHERE notebook_id = ? ORDER BY created_at DESC LIMIT 1", (notebook_id,)).fetchone()
            if not row:
                return None
            turns_data = json.loads(row["transcript_json"])
            turns = [PodcastTurn(**t) for t in turns_data]
            return Podcast(
                notebook_id=row["notebook_id"],
                title=row["title"],
                transcript=turns,
                audio_path=row["audio_path"],
                created_at=datetime.fromisoformat(row["created_at"])
            )
