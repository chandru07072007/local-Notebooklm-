import tempfile
from pathlib import Path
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
