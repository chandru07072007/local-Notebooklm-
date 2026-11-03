from local_notebook.models import Chunk, Source
from local_notebook.local.vector_store import VectorStore
from local_notebook.local.rag import GroundedRAG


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
