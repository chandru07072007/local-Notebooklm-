"""Tests for AI Studio Side Deck generators, Slide Deck HTML/MD export, and persistence."""
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from local_notebook.local.engine import LocalEngine
from local_notebook.local.slide_deck import SlideDeckGenerator
from local_notebook.local.storage import LocalStorage
from local_notebook.local.studio import StudioNoteGenerator
from local_notebook.models import Chunk, Source


def test_slide_deck_ollama_json_parsing_and_export():
    mocked_payload = json.dumps({
        "slides": [
            {
                "layout": "title",
                "title": "Quantum Systems",
                "subtitle": "Research Summary",
                "bullets": ["Qubits leverage superposition", "Entanglement links states"],
                "key_stat": "2x State Space",
                "speaker_notes": "Introduce quantum primitives.",
                "citations": ["Quantum Notes"],
            },
            {
                "layout": "content",
                "title": "Core Algorithms",
                "subtitle": "Key findings",
                "bullets": ["Grover speeds search", "Shor factors integers"],
                "speaker_notes": "Discuss Grover and Shor.",
                "citations": ["Quantum Notes"],
            },
        ]
    })
    fenced_response = f"```json\n{mocked_payload}\n```"

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        gen = SlideDeckGenerator(slides_dir=tmp)
        sources = [Source(id="s1", notebook_id="nb1", title="Quantum Notes", source_type="markdown", raw_text="# Qubits\nSuperposition enables quantum speedups.")]
        chunks = [Chunk(id="c1", source_id="s1", notebook_id="nb1", chunk_index=0, text="Qubits use superposition and entanglement.", start_char=0, end_char=42, page_number=1)]

        with patch("local_notebook.local.slide_deck.post_local_ollama_chat", return_value=fenced_response):
            deck = gen.generate_deck("nb1", "Quantum Lab", sources, chunks, slide_count=5, topic="Algorithms")

        assert deck.title == "Quantum Lab: Algorithms"
        assert len(deck.slides) == 2
        assert deck.slides[0].layout == "title"
        assert deck.slides[0].key_stat == "2x State Space"
        assert deck.slides[1].citations == ["Quantum Notes"]

        html_path = gen.export_html(deck)
        assert html_path.exists()
        html_content = html_path.read_text(encoding="utf-8")
        assert "Quantum Systems" in html_content
        assert "Introduce quantum primitives." in html_content

        md_path = gen.export_markdown(deck)
        assert md_path.exists()
        md_content = md_path.read_text(encoding="utf-8")
        assert "## Slide 2: Core Algorithms" in md_content
        assert "Speaker Notes:" in md_content


def test_slide_deck_and_studio_note_offline_fallback():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        slide_gen = SlideDeckGenerator(slides_dir=tmp)
        note_gen = StudioNoteGenerator()
        sources = [
            Source(
                id="s1",
                notebook_id="nb1",
                title="Architecture Paper",
                source_type="markdown",
                raw_text="# Vector Pipeline\nDense embeddings capture semantic similarity across documents. Hybrid retrieval merges BM25 and vector scores reliably.",
            )
        ]
        chunks = [
            Chunk(
                id="c1",
                source_id="s1",
                notebook_id="nb1",
                chunk_index=0,
                text="# Vector Pipeline\nDense embeddings capture semantic similarity across documents. Hybrid retrieval merges BM25 and vector scores reliably.",
                start_char=0,
                end_char=130,
                page_number=1,
            )
        ]

        with patch("local_notebook.local.slide_deck.post_local_ollama_chat", return_value=""):
            deck = slide_gen.generate_deck("nb1", "RAG Notebook", sources, chunks, slide_count=5)
        assert len(deck.slides) >= 4
        assert deck.slides[0].layout == "title"
        assert deck.slides[-1].layout == "takeaways"

        with patch("local_notebook.local.studio.post_local_ollama_chat", return_value=""):
            guide = note_gen.generate_note("nb1", "RAG Notebook", sources, chunks, kind="study_guide")
            briefing = note_gen.generate_note("nb1", "RAG Notebook", sources, chunks, kind="briefing")
        assert "Study Guide Overview" in guide.content_markdown
        assert "Executive Summary" in briefing.content_markdown


def test_studio_persistence_engine_and_cascade_delete():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        db_path = tmp / "studio.db"
        engine = LocalEngine(db_path=db_path)
        nb = engine.create_notebook("Studio Persistence")
        engine.storage.add_source(
            nb.id,
            "Spec Doc",
            "markdown",
            "# Overview\nLocal Notebook stores vectors and Studio artifacts cleanly inside SQLite.",
        )

        with patch("local_notebook.local.slide_deck.post_local_ollama_chat", return_value=""), \
             patch("local_notebook.local.studio.post_local_ollama_chat", return_value=""):
            deck = engine.generate_slide_deck(nb.id, slide_count=5)
            note = engine.generate_studio_note(nb.id, kind="briefing")

        assert len(engine.list_slide_decks(nb.id)) == 1
        assert engine.list_slide_decks(nb.id)[0].id == deck.id
        assert len(engine.list_studio_notes(nb.id)) == 1
        assert engine.list_studio_notes(nb.id)[0].id == note.id

        # Delete cascade removes slide decks & studio notes
        assert engine.delete_notebook(nb.id) is True
        storage = LocalStorage(db_path)
        assert storage.list_slide_decks(nb.id) == []
        assert storage.list_studio_notes(nb.id) == []


def test_storyboarding_diagrams_locked_theme_and_6_word_condensation():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        db_path = tmp / "accel.db"
        engine = LocalEngine(db_path=db_path)
        nb = engine.create_notebook("AI Presentation")
        engine.storage.add_source(
            nb.id,
            "Pipeline Spec",
            "markdown",
            (
                "# Indexing Flow\n"
                "Documents enter the parsing layer and get chunked with semantic overlap. "
                "Local Ollama models generate dense vectors stored in SQLite blobs.\n"
                "# Retrieval Stage\n"
                "Hybrid retrieval merges dense similarity and BM25 sparse scores accurately."
            ),
        )

        # 1. Storyboarding returns 3 critiqued narrative angles (offline fallback)
        with patch("local_notebook.local.slide_deck.post_local_ollama_chat", return_value=""):
            angles = engine.generate_storyboards(nb.id, topic="Architecture")
        assert len(angles) == 3
        assert sum(1 for a in angles if a.recommended) == 1
        assert all(a.strength and a.risk and len(a.arc) >= 3 for a in angles)

        # 2. Generate deck locked to executive_slate theme with verbose bullets first
        chosen_angle = angles[1]
        with patch("local_notebook.local.slide_deck.post_local_ollama_chat", return_value=""):
            deck = engine.generate_slide_deck(
                nb.id,
                slide_count=5,
                topic="Architecture",
                angle=chosen_angle,
                theme_id="executive_slate",
                brand_label="ACME AI",
                concise_bullets=False,
            )

        assert deck.theme_id == "executive_slate"
        assert deck.brand_label == "ACME AI"
        assert deck.angle_title == chosen_angle.title
        assert any(s.diagram is not None and len(s.diagram.nodes) >= 2 for s in deck.slides)

        # Export HTML includes inline SVG flowchart and locked Executive Slate color token
        html_path = engine.export_slide_deck_html(deck, output_path=tmp / "themed.html")
        html_text = html_path.read_text(encoding="utf-8")
        assert "<svg class='diagram-svg'" in html_text
        assert "#2563EB" in html_text
        assert "ACME AI" in html_text

        # 3. Condense dense bullets to <=6 words while keeping original context in speaker notes
        deck.slides[2].bullets = [
            "Documents automatically pass through the recursive chunking engine with configurable semantic overlap",
            "Hybrid vector scoring cleanly merges dense embeddings alongside sparse keyword frequencies",
        ]
        with patch("local_notebook.local.slide_deck.post_local_ollama_chat", return_value=""):
            condensed = engine.condense_slide_deck(deck, slide_index=None, max_words=6)

        assert all(len(b.split()) <= 6 for b in condensed.slides[2].bullets)
        assert "Detail:" in condensed.slides[2].speaker_notes
        persisted = engine.list_slide_decks(nb.id)[0]
        assert persisted.theme_id == "executive_slate"
        assert all(len(b.split()) <= 6 for b in persisted.slides[2].bullets)


def test_slide_deck_pptx_pdf_and_study_guide_pdf_exports():
    from pptx import Presentation
    from pypdf import PdfReader

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        db_path = tmp / "exports.db"
        engine = LocalEngine(db_path=db_path)
        nb = engine.create_notebook("Export Verification")
        engine.storage.add_source(
            nb.id,
            "Architecture Notes",
            "markdown",
            "# Pipeline\nFirst ingest documents cleanly. Next index embeddings into SQLite storage. Finally synthesize grounded insights.",
        )

        with patch("local_notebook.local.slide_deck.post_local_ollama_chat", return_value=""), \
             patch("local_notebook.local.studio.post_local_ollama_chat", return_value=""):
            deck = engine.generate_slide_deck(nb.id, slide_count=5, theme_id="emerald_research", brand_label="RESEARCH LAB")
            guide = engine.generate_studio_note(nb.id, kind="study_guide")

        # Export Slide Deck as PowerPoint (.pptx)
        pptx_path = engine.export_slide_deck_pptx(deck, output_path=tmp / "deck.pptx")
        assert pptx_path.exists()
        prs = Presentation(str(pptx_path))
        assert len(prs.slides) == len(deck.slides)
        slide0_text = "\n".join(shape.text for shape in prs.slides[0].shapes if shape.has_text_frame)
        assert "RESEARCH LAB" in slide0_text
        assert deck.slides[0].speaker_notes in prs.slides[0].notes_slide.notes_text_frame.text

        # Export Slide Deck as PDF (.pdf)
        deck_pdf_path = engine.export_slide_deck_pdf(deck, output_path=tmp / "deck.pdf")
        assert deck_pdf_path.exists()
        deck_reader = PdfReader(str(deck_pdf_path))
        assert len(deck_reader.pages) == len(deck.slides)
        assert "RESEARCH LAB" in (deck_reader.pages[0].extract_text() or "")

        # Export Study Guide as PDF (.pdf)
        guide_pdf_path = engine.export_studio_note_pdf(guide, output_path=tmp / "study_guide.pdf")
        assert guide_pdf_path.exists()
        guide_reader = PdfReader(str(guide_pdf_path))
        assert len(guide_reader.pages) >= 1
        guide_text = "\n".join(page.extract_text() or "" for page in guide_reader.pages)
        assert "Study Guide" in guide_text
        assert "Architecture Notes" in guide_text


def test_anthropic_pptx_qa_layouts_and_sandwich_contrast():
    from pptx import Presentation
    from local_notebook.models import SlideDeck, SlideDiagram, DiagramNode, DiagramEdge, SlideItem

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        gen = SlideDeckGenerator(slides_dir=tmp)
        deck = SlideDeck(
            id="qa01",
            notebook_id="nb1",
            title="Executive Architecture Deck",
            theme_id="midnight_executive",
            brand_label="ANTHROPIC STYLE",
            slides=[
                SlideItem(index=1, layout="title", title="Zero-Friction Local AI.", subtitle="Executive Summary", bullets=["100% Private", "Local RAG"], icon="spark"),
                SlideItem(index=2, layout="agenda", title="Strategic Overview.", bullets=["System Architecture", "Retrieval Quality", "Impact Metrics"], icon="layers"),
                SlideItem(index=3, layout="stat", title="Latency & Accuracy.", key_stat="3.2x Faster", subtitle="Local Semantic Pipeline", bullets=["Sub-second chunk lookup", "Zero cloud round-trips"], icon="chart"),
                SlideItem(index=4, layout="comparison", title="Local vs Cloud Trade-offs.", bullets=["Full data privacy", "Zero API fees", "Needs local GPU for speed", "Initial model download"], icon="shield"),
                SlideItem(
                    index=5,
                    layout="diagram",
                    title="End-to-End Flow.",
                    bullets=["Parse local documents", "Embed into SQLite", "Answer with citations"],
                    diagram=SlideDiagram(
                        kind="flowchart",
                        title="RAG Flow",
                        nodes=[
                            DiagramNode(id="n1", label="Ingest", icon="layers", note="Parse & chunk"),
                            DiagramNode(id="n2", label="Index", icon="database", note="SQLite blobs"),
                            DiagramNode(id="n3", label="Respond", icon="spark", note="Cited Markdown"),
                        ],
                        edges=[DiagramEdge(source="n1", target="n2"), DiagramEdge(source="n2", target="n3")],
                    ),
                    icon="flow",
                ),
                SlideItem(index=6, layout="content", title="Core Capabilities.", bullets=["Multi-format ingestion", "Grounded citation pills", "Native PPTX export", "Executive PDF decks"], icon="cpu"),
                SlideItem(index=7, layout="takeaways", title="Key Takeaways.", bullets=["Deploy locally safely", "Keep full ownership"], icon="spark", speaker_notes="Closing notes."),
            ],
        )

        pptx_path = gen.export_pptx(deck, output_path=tmp / "anthropic_qa.pptx")
        qa = gen.validate_pptx(pptx_path)
        assert qa["valid"] is True, qa["errors"]
        assert qa["slide_count"] == 7
        assert qa["errors"] == []

        # Confirm Dark/Light Sandwich background fill on both first & last slides
        prs = Presentation(str(pptx_path))
        assert str(prs.slides[0].background.fill.fore_color.rgb) == "1E2761"
        assert str(prs.slides[1].background.fill.fore_color.rgb) == "FFFFFF"
        assert str(prs.slides[-1].background.fill.fore_color.rgb) == "1E2761"

        # Confirm trailing periods stripped from titles in HTML & PDF too
        html_text = gen.export_html(deck, output_path=tmp / "anthropic.html").read_text(encoding="utf-8")
        assert "dark-slide layout-takeaways" in html_text
        assert "<h1>Zero-Friction Local AI</h1>" in html_text
        assert gen.export_pdf(deck, output_path=tmp / "anthropic.pdf").exists()
