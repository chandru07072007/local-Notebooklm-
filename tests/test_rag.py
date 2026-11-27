import tempfile
from pathlib import Path
from local_notebook.config import OLLAMA_EMBEDDING_MODEL
from local_notebook.local.engine import LocalEngine
from local_notebook.local.rag import GroundedRAG
from local_notebook.local.vector_store import VectorStore
from local_notebook.models import ChatTurn, Chunk, Source


def test_vector_store_retrieval():
    vs = VectorStore()
    chunks = [
        Chunk(id="1", source_id="s1", notebook_id="nb1", chunk_index=0, text="Quantum computers use qubits to represent superpositions."),
        Chunk(id="2", source_id="s1", notebook_id="nb1", chunk_index=1, text="Photosynthesis converts sunlight into chemical energy in plants."),
        Chunk(id="3", source_id="s1", notebook_id="nb1", chunk_index=2, text="Entanglement is a key quantum mechanics phenomenon.")
    ]

    results = vs.retrieve("qubits and quantum", chunks, top_k=2)
    assert len(results) > 0
    top_chunk, score = results[0]
    assert "qubit" in top_chunk.text or "quantum" in top_chunk.text


def test_grounded_rag_with_citations():
    rag = GroundedRAG()
    sources = [
        Source(id="s1", notebook_id="nb1", title="Quantum Basics", source_type="text", raw_text="Quantum computers use qubits to represent superpositions.")
    ]
    chunks = [
        Chunk(id="c1", source_id="s1", notebook_id="nb1", chunk_index=0, text="Quantum computers use qubits to represent superpositions.", page_number=1)
    ]

    answer = rag.generate_answer("How do quantum computers work?", "nb1", sources, chunks)
    assert answer is not None
    assert answer.notebook_id == "nb1"
    assert len(answer.content) > 0
    # In fallback or LLM, citations are parsed
    assert len(answer.citations) > 0
    assert answer.citations[0].number == 1
    assert answer.citations[0].source_title == "Quantum Basics"


def test_single_chunk_irrelevant_query_returns_empty():
    vs = VectorStore()
    chunks = [
        Chunk(
            id="c1",
            source_id="s1",
            notebook_id="nb1",
            chunk_index=0,
            text="Quantum computers use qubits and entanglement for computation.",
        )
    ]
    results = vs.retrieve("banana strawberry smoothie recipe", chunks, top_k=3)
    assert results == []


def test_citation_extraction_supports_comma_and_adjacent_tokens():
    rag = GroundedRAG()
    src1 = Source(id="s1", notebook_id="nb1", title="Source One", source_type="markdown", raw_text="Fact one.")
    src2 = Source(id="s2", notebook_id="nb1", title="Source Two", source_type="pdf", raw_text="Fact two.")
    c1 = Chunk(id="c1", source_id="s1", notebook_id="nb1", chunk_index=0, text="Fact one.", page_number=1)
    c2 = Chunk(id="c2", source_id="s2", notebook_id="nb1", chunk_index=0, text="Fact two.", page_number=3)
    ref_map = {1: (c1, src1), 2: (c2, src2)}

    citations = rag._extract_citations("Combined evidence [1, 2] and repeated [2][99].", ref_map)
    assert [c.number for c in citations] == [1, 2]
    assert citations[0].source_title == "Source One"
    assert citations[1].page_number == 3


def test_persistent_embeddings_and_multi_turn_rag():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "rag_pipeline.db"
        doc_path = Path(tmpdir) / "quantum.md"
        doc_path.write_text(
            "# Quantum Computing\n\n"
            "Classical bits are 0 or 1, whereas qubits use superposition to represent both simultaneously.\n\n"
            "Decoherence caused by thermal noise creates high error rates and requires quantum error correction.",
            encoding="utf-8",
        )

        engine = LocalEngine(db_path)
        nb = engine.create_notebook("Quantum Notes")
        source = engine.add_source(nb.id, str(doc_path))
        assert source.source_type == "markdown"

        chunks = engine.storage.get_chunks_for_notebook(nb.id)
        assert len(chunks) >= 1
        persisted = engine.storage.get_embeddings_for_notebook(nb.id, OLLAMA_EMBEDDING_MODEL)
        if engine.vector_store._dense_available:
            assert set(persisted.keys()) == {c.id for c in chunks}

        # New engine instance sharing the SQLite DB should reuse persisted embeddings
        engine_restarted = LocalEngine(db_path)
        _, newly_indexed = engine_restarted.vector_store._ensure_chunk_embeddings(nb.id, chunks)
        if engine_restarted.vector_store._dense_available:
            assert newly_indexed == 0

        first_answer = engine_restarted.query(nb.id, "What is decoherence?")
        assert len(first_answer.content) > 0
        assert len(first_answer.citations) > 0

        history = [
            ChatTurn(role="user", content="What is decoherence?"),
            ChatTurn(role="assistant", content=first_answer.content),
        ]
        follow_up = engine_restarted.query(nb.id, "What causes it and how is it handled?", history=history)
        assert len(follow_up.content) > 0
        assert len(follow_up.citations) > 0


def test_live_indexing_and_research_events():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "events.db"
        doc_path = Path(tmpdir) / "notes.md"
        doc_path.write_text(
            "# Superposition\n\nQubits exist in a linear combination of 0 and 1 states.",
            encoding="utf-8",
        )

        progress_events = []
        engine = LocalEngine(db_path)
        nb = engine.create_notebook("Live Events")
        engine.add_source(nb.id, str(doc_path), on_progress=progress_events.append)

        stages = [e["stage"] for e in progress_events]
        assert "parsing" in stages
        assert "chunking" in stages
        assert "indexed" in stages

        research_events = []
        answer = engine.query(nb.id, "What states can qubits exist in?", on_event=research_events.append)
        assert len(answer.content) > 0

        steps = [(e.get("step"), e.get("status")) for e in research_events if e.get("type") == "step"]
        assert ("searching", "running") in steps
        assert ("searching", "done") in steps
        assert ("generating", "running") in steps
        assert ("generating", "done") in steps
        assert ("verifying", "done") in steps
        tokens = [e.get("delta", "") for e in research_events if e.get("type") == "token"]
        assert "".join(tokens).strip() != ""
