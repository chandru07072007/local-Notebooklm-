import tempfile
from pathlib import Path
from local_notebook.local.parsers import DocumentParser, HTMLTextExtractor


def test_parse_markdown_file():
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = Path(tmpdir) / "notes.md"
        content = "# Machine Learning Notes\n\nSupervised learning uses labeled datasets.\n\nUnsupervised uses clustering."
        test_file.write_text(content, encoding="utf-8")

        title, raw_text, pages = DocumentParser.parse_file(test_file)
        assert title == "Notes"
        assert "Supervised learning" in raw_text
        assert len(pages) == 1


def test_chunking():
    sections = [
        ("Paragraph one is about neural networks and backprop.", 1),
        ("Paragraph two is about recurrent layers and transformers.", 2)
    ]
    chunks = DocumentParser.chunk_document(
        source_id="src1",
        notebook_id="nb1",
        pages_or_sections=sections,
        chunk_size=100
    )
    assert len(chunks) >= 2
    assert chunks[0].source_id == "src1"
    assert chunks[0].notebook_id == "nb1"
    assert chunks[0].page_number == 1


def test_html_extractor():
    html = "<html><head><title>Test</title><style>body { color: red; }</style></head><body><h1>Main Title</h1><p>Important article paragraph.</p></body></html>"
    extractor = HTMLTextExtractor()
    extractor.feed(html)
    text = extractor.get_text()
    assert "body { color: red; }" not in text
    assert "Important article paragraph." in text
