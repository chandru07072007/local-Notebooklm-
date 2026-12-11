import tkinter as tk
from local_notebook.desktop import LocalNotebookDesktop
from local_notebook.models import Answer, Citation
from local_notebook.ui_markdown import (
    configure_markdown_tags,
    format_table_lines,
    highlight_code,
    insert_markdown,
    parse_markdown_tokens,
    tokenize_citations,
)


def test_parse_markdown_tokens_commonmark_and_gfm():
    md = (
        "## Answer\n\n"
        "A multi-line\nparagraph with **bold**, *italic*, ~~old~~, and [link](https://example.com) [1].\n\n"
        "> Grounded quote\n\n"
        "- Parent\n"
        "  - Nested\n\n"
        "| Bit | State |\n"
        "|---|---|\n"
        "| Qubit | Superposition |\n"
    )
    tokens = parse_markdown_tokens(md)
    types = {t.type for t in tokens}
    assert "heading_open" in types
    assert "blockquote_open" in types
    assert "bullet_list_open" in types
    assert "table_open" in types


def test_format_table_lines_aligns_columns():
    header, sep, rows = format_table_lines(
        ["Term", "Meaning"],
        [["Qubit", "Quantum bit"], ["Bit", "0 or 1"]],
    )
    assert "Term " in header and "Meaning" in header
    assert "┼" in sep
    assert len(header) == len(sep) == len(rows[0]) == len(rows[1])


def test_highlight_code_uses_pygments():
    highlighted = highlight_code("def add(a, b):\n    return a + b", "python")
    tags = {tag for tag, _ in highlighted}
    assert "pyg_kw" in tags
    assert "pyg_fn" in tags


def test_tokenize_citations_extracts_badges():
    parts = tokenize_citations("Facts [1] and [1, 2].")
    assert ("citation", "[1]") in parts
    assert ("citation", "[1, 2]") in parts


def test_insert_markdown_renders_into_tk_text():
    root = tk.Tk()
    root.withdraw()
    try:
        text = tk.Text(root)
        configure_markdown_tags(text, {})
        insert_markdown(
            text,
            "## Summary\n\n> Quoted fact [1]\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```python\nx = 1\n```\n",
        )
        rendered = text.get("1.0", "end")
        assert "Summary" in rendered
        assert "Quoted fact" in rendered
        assert "│" in rendered
        assert "x = 1" in rendered
        assert len(text.tag_ranges("md_citation")) > 0
        assert len(text.tag_ranges("md_table_header")) > 0
    finally:
        root.destroy()


def test_desktop_multi_turn_chat_renders_in_forward_order():
    app = LocalNotebookDesktop()
    try:
        app.update_idletasks()
        app._begin_chat_turn("First question?")
        app._append_stream_token("streaming...")
        app._finish_chat_turn(
            "First question?",
            Answer(
                content="## Heading One\n\nParagraph one [1][2].\n\n- Bullet A\n- Bullet B\n",
                citations=[
                    Citation(number=1, source_id="s1", source_title="Doc 1", snippet="Quote 1", page_number=1),
                ],
                notebook_id="nb1",
            ),
        )

        # Simulate clicking at the top of the transcript before asking a follow-up.
        app.answer_text.mark_set("insert", "1.0")
        app._begin_chat_turn("Second question?")
        app._append_stream_token("streaming two...")
        app._finish_chat_turn(
            "Second question?",
            Answer(
                content="## Heading Two\n\nParagraph two.\n",
                citations=[],
                notebook_id="nb1",
            ),
        )

        rendered = app.answer_text.get("1.0", "end")
        expected_sequence = [
            "First question?",
            "Heading One",
            "Paragraph one [1] [2].",
            "Bullet A",
            "Bullet B",
            "Sources",
            "Doc 1",
            "Second question?",
            "Heading Two",
            "Paragraph two.",
        ]
        positions = [rendered.index(token) for token in expected_sequence]
        assert positions == sorted(positions)
    finally:
        app.destroy()
