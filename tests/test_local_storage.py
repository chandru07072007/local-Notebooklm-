import tempfile
from pathlib import Path
import numpy as np
from local_notebook.local.storage import LocalStorage
from local_notebook.models import Chunk, Podcast, PodcastTurn


def test_storage_crud():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        storage = LocalStorage(db_path)

        # Create notebook
        nb = storage.create_notebook("AI Research", "Testing local notebooks")
        assert nb.title == "AI Research"
        assert nb.backend == "local"

        # Get notebook
        retrieved = storage.get_notebook(nb.id)
        assert retrieved is not None
        assert retrieved.id == nb.id
        assert retrieved.title == "AI Research"

        # List notebooks
        all_nbs = storage.list_notebooks()
        assert len(all_nbs) == 1
        assert all_nbs[0].id == nb.id

        # Add source
        src = storage.add_source(
            notebook_id=nb.id,
            title="Transformer Paper",
            source_type="text",
            raw_text="Attention is all you need."
        )
        assert src.title == "Transformer Paper"
        assert src.char_count == len("Attention is all you need.")

        # List sources
        sources = storage.list_sources(nb.id)
        assert len(sources) == 1
        assert sources[0].id == src.id

        # Save & get chunks
        chunk = Chunk(
            id="c1",
            source_id=src.id,
            notebook_id=nb.id,
            chunk_index=0,
            text="Attention is all you need.",
            start_char=0,
            end_char=26,
            page_number=1
        )
        storage.save_chunks([chunk])
        chunks = storage.get_chunks_for_notebook(nb.id)
        assert len(chunks) == 1
        assert chunks[0].text == "Attention is all you need."

        # Save and get podcast
        podcast = Podcast(
            notebook_id=nb.id,
            title="Audio Overview: AI",
            transcript=[
                PodcastTurn(speaker="Host 1", text="Hello"),
                PodcastTurn(speaker="Host 2", text="Hi there")
            ],
            audio_path="/tmp/audio.mp3"
        )
        storage.save_podcast(podcast)
        latest_podcast = storage.get_latest_podcast(nb.id)
        assert latest_podcast is not None
        assert len(latest_podcast.transcript) == 2
        assert latest_podcast.transcript[0].speaker == "Host 1"

        # Delete notebook
        assert storage.delete_notebook(nb.id) is True
        assert storage.get_notebook(nb.id) is None


def test_embedding_persistence_and_cascade_delete():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "embed_test.db"
        storage = LocalStorage(db_path)

        nb = storage.create_notebook("Embeddings NB")
        src = storage.add_source(nb.id, "Doc", "markdown", "Qubits use superposition.")
        chunk = Chunk(
            id="chunk-1",
            source_id=src.id,
            notebook_id=nb.id,
            chunk_index=0,
            text="Qubits use superposition.",
            start_char=0,
            end_char=25,
            page_number=1,
        )
        storage.save_chunks([chunk])

        vec = np.array([0.25, 0.5, 0.75], dtype=np.float32)
        storage.save_embeddings([(chunk.id, nb.id, "nomic-embed-text", vec)])

        loaded = storage.get_embeddings_for_notebook(nb.id, "nomic-embed-text")
        assert chunk.id in loaded
        assert np.allclose(loaded[chunk.id], vec, atol=1e-6)
        assert storage.get_embeddings_for_notebook(nb.id, "different-model") == {}

        # Deleting notebook must cascade to sources, chunks, and chunk_embeddings
        assert storage.delete_notebook(nb.id) is True
        assert storage.list_sources(nb.id) == []
        assert storage.get_chunks_for_notebook(nb.id) == []
        assert storage.get_embeddings_for_notebook(nb.id, "nomic-embed-text") == {}


def test_rename_notebook_delete_source_and_chunk_stats():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "manage_test.db"
        storage = LocalStorage(db_path)

        nb = storage.create_notebook("Old Name")
        assert storage.rename_notebook(nb.id, "New Name") is True
        renamed = storage.get_notebook(nb.id)
        assert renamed is not None
        assert renamed.title == "New Name"

        s1 = storage.add_source(nb.id, "Doc A", "markdown", "Alpha content.")
        s2 = storage.add_source(nb.id, "Doc B", "text", "Beta content.")
        c1 = Chunk(id="c-a1", source_id=s1.id, notebook_id=nb.id, chunk_index=0, text="Alpha", start_char=0, end_char=5, page_number=1)
        c2 = Chunk(id="c-a2", source_id=s1.id, notebook_id=nb.id, chunk_index=1, text="content", start_char=6, end_char=13, page_number=1)
        c3 = Chunk(id="c-b1", source_id=s2.id, notebook_id=nb.id, chunk_index=0, text="Beta", start_char=0, end_char=4, page_number=1)
        storage.save_chunks([c1, c2, c3])

        vec = np.array([1.0, 0.0], dtype=np.float32)
        storage.save_embeddings([(c1.id, nb.id, "nomic-embed-text", vec)])

        stats = storage.get_source_chunk_stats(nb.id, "nomic-embed-text")
        assert stats[s1.id] == (2, 1)
        assert stats[s2.id] == (1, 0)

        assert storage.delete_source(s1.id) is True
        remaining_sources = storage.list_sources(nb.id)
        assert [s.id for s in remaining_sources] == [s2.id]
        assert [c.id for c in storage.get_chunks_for_notebook(nb.id)] == [c3.id]
        assert storage.get_embeddings_for_notebook(nb.id, "nomic-embed-text") == {}
