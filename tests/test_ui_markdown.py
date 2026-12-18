import tempfile
import tkinter as tk
from pathlib import Path
from unittest.mock import patch
from local_notebook.desktop import (
    LocalNotebookDesktop,
    _SlideDeckOptionsDialog,
    _SlideDeckViewerDialog,
    _StudioNoteDialog,
)
from local_notebook.hybrid import HybridClient
from local_notebook.local.engine import LocalEngine
from local_notebook.models import (
    Answer,
    Citation,
    DiagramEdge,
    DiagramNode,
    SlideDeck,
    SlideDiagram,
    SlideItem,
    StoryboardAngle,
    StudioNote,
)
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
    with patch.object(LocalNotebookDesktop, "_refresh_status_async"):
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


@patch.object(LocalNotebookDesktop, "_refresh_status_async", lambda self: None)
@patch.object(LocalNotebookDesktop, "_run_startup_check_async", lambda self: None)
def test_desktop_search_and_compact_workspace():
    with tempfile.TemporaryDirectory() as tmpdir:
        client = HybridClient()
        client.local = LocalEngine(db_path=Path(tmpdir) / "workspace.db")
        client.create_notebook("Quantum Lab")
        second = client.create_notebook("Reading list")
        app = LocalNotebookDesktop(client=client)
        try:
            app.geometry("900x600")
            app.update()
            assert app.source_card.winfo_manager() == "pack"
            assert not app.studio_card.winfo_manager()
            app._toggle_studio_panel()
            assert app.studio_card.winfo_manager() == "pack"
            assert not app.source_card.winfo_manager()
            assert not app.sidebar.winfo_manager()
            app.library_button.invoke()
            app.update()
            assert app.sidebar.winfo_manager() == "place"
            app.search.set("READ")
            rows = app.notebook_rows_frame.winfo_children()
            assert len(rows) == 1
            rows[0].invoke()
            assert not app.sidebar.winfo_manager()
            assert app.selected_notebook.id == second.id
            assert [b.cget("text") for b in app.prompts_grid.winfo_children()] == [
                "Add a file", "Add a web link"
            ]
            app.search.set("")
            assert len(app.notebook_rows_frame.winfo_children()) == 2
            app.geometry("1360x740")
            app.update()
            assert app.source_card.winfo_manager() == app.studio_card.winfo_manager() == "pack"
        finally:
            app.destroy()


@patch.object(LocalNotebookDesktop, "_refresh_status_async", lambda self: None)
def test_desktop_notebook_management_source_cards_and_welcome_swap():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "ui_manage.db"
        client = HybridClient()
        client.local = LocalEngine(db_path=db_path)

        nb1 = client.create_notebook("Quantum Lab")
        nb2 = client.create_notebook("Temp Scratch")
        client.local.storage.add_source(nb1.id, "Qubits Notes", "markdown", "# Qubits\nSuperposition.")

        app = LocalNotebookDesktop(client=client)
        try:
            app.withdraw()
            app.update_idletasks()

            assert app.selected_notebook is not None
            assert app.selected_notebook.id == nb1.id
            assert app.sources_card_title.cget("text") == "Sources (1)"
            assert app.welcome_title_lbl.cget("text") == "Quantum Lab"
            assert app.prompts_grid.grid_size() == (2, 2)
            assert [button.cget("text") for button in app.prompts_grid.winfo_children()] == [
                "Summarize", "Key findings", "Explain terms", "Compare ideas"
            ]
            assert len(app.notebook_rows_frame.winfo_children()) == 2

            # Rename selected notebook without losing selection
            with patch("tkinter.simpledialog.askstring", return_value="Quantum Renamed"):
                app._rename_selected_notebook()
            assert app.selected_notebook.title == "Quantum Renamed"
            assert app.title_label.cget("text") == "Quantum Renamed"
            assert app.welcome_title_lbl.cget("text") == "Quantum Renamed"

            # Deleting second notebook cancels cleanly when user picks No, deletes on Yes
            with patch("tkinter.messagebox.askyesno", return_value=False):
                app._delete_notebook_by_id(nb2.id)
            assert len(app.notebooks) == 2

            with patch("tkinter.messagebox.askyesno", return_value=True):
                app._delete_notebook_by_id(nb2.id)
            assert [n.id for n in app.notebooks] == [nb1.id]

            # Deleting the remaining selected notebook resets UI cleanly to empty state
            with patch("tkinter.messagebox.askyesno", return_value=True):
                app._delete_selected_notebook()
            assert app.selected_notebook is None
            assert app.notebooks == []
            assert app.title_label.cget("text") == "No notebooks"
            assert app.sources_card_title.cget("text") == "Sources (0)"
        finally:
            app.destroy()


def test_desktop_studio_side_deck_and_slide_viewer():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "studio_ui.db"
        client = HybridClient()
        client.local = LocalEngine(db_path=db_path)

        nb = client.create_notebook("Studio Demo")
        client.local.storage.add_source(nb.id, "Quantum Notes", "markdown", "# Qubits\nSuperposition.")
        deck = client.local.storage.save_slide_deck(
            SlideDeck(
                notebook_id=nb.id,
                title="Quantum Slides",
                slides=[
                    SlideItem(
                        index=1,
                        layout="title",
                        title="Quantum Computing",
                        subtitle="Starter Deck",
                        bullets=["Superposition enables parallel amplitude encoding."],
                        speaker_notes="Opening speaker remark.",
                        citations=["Quantum Notes"],
                    ),
                    SlideItem(
                        index=2,
                        layout="diagram",
                        title="Architecture Flowchart",
                        icon="flow",
                        bullets=[
                            "Documents enter parsing pipeline and split into clean overlapping chunks accurately",
                            "Embeddings index directly in local SQLite storage",
                        ],
                        diagram=SlideDiagram(
                            kind="flowchart",
                            title="RAG Flow",
                            nodes=[
                                DiagramNode(id="n1", label="Parse Docs", icon="layers", note="Stage 1"),
                                DiagramNode(id="n2", label="Vector Index", icon="database", note="Stage 2"),
                                DiagramNode(id="n3", label="Grounded Answer", icon="spark", note="Stage 3"),
                            ],
                            edges=[
                                DiagramEdge(source="n1", target="n2"),
                                DiagramEdge(source="n2", target="n3"),
                            ],
                        ),
                        speaker_notes="Closing summary remark.",
                        citations=["Quantum Notes"],
                    ),
                ],
            )
        )
        note = client.local.storage.save_studio_note(
            StudioNote(
                notebook_id=nb.id,
                kind="study_guide",
                title="Quantum Guide",
                content_markdown="## Study Guide Overview\n\n- Review **qubits** and gates.",
            )
        )

        with patch.object(LocalNotebookDesktop, "_refresh_status_async"):
            app = LocalNotebookDesktop(client=client)
        try:
            app.withdraw()
            app.update_idletasks()

            assert app._studio_visible is True
            assert app.studio_outputs_title.cget("text") == "SAVED OUTPUTS (2)"
            assert len(app.studio_outputs_frame.winfo_children()) == 2

            # Toggle Side Deck collapse / expand
            app._toggle_studio_panel()
            assert app._studio_visible is False
            app._toggle_studio_panel()
            assert app._studio_visible is True

            # Open Interactive Slide Deck Viewer & verify navigation + speaker notes
            viewer = _SlideDeckViewerDialog(app, app.COLORS, deck)
            viewer.withdraw()
            viewer.update_idletasks()
            assert "Slide 1 of 2" in viewer.counter_label.cget("text")
            assert viewer.notes_label.cget("text") == "Opening speaker remark."

            viewer.next_slide()
            assert "Slide 2 of 2" in viewer.counter_label.cget("text")
            assert viewer.notes_label.cget("text") == "Closing summary remark."

            viewer.prev_slide()
            assert "Slide 1 of 2" in viewer.counter_label.cget("text")

            # Verify locked theme switch & 6-word bullet tightening inside viewer
            viewer.theme_var.set("Midnight Executive")
            viewer._handle_theme_selected()
            assert viewer.deck.theme_id == "midnight_executive"

            viewer._handle_condense_all()
            assert all(len(b.split()) <= 6 for b in viewer.deck.slides[1].bullets)

            ui_pptx = Path(tmpdir) / "ui_deck.pptx"
            ui_pdf = Path(tmpdir) / "ui_deck.pdf"
            assert viewer._handle_export_pptx(save_path=str(ui_pptx)) == ui_pptx
            assert ui_pptx.exists() and ui_pptx.stat().st_size > 1000
            assert viewer._handle_export_pdf(save_path=str(ui_pdf)) == ui_pdf
            assert ui_pdf.exists() and ui_pdf.stat().st_size > 1000
            viewer.destroy()

            # Verify Storyboard Options dialog renders 3 narrative angle cards
            opts = _SlideDeckOptionsDialog(app, app.COLORS, nb.title)
            opts.withdraw()
            opts.grab_release()
            opts._on_storyboard_done([
                StoryboardAngle(id="a1", title="Exec Angle", hook="Lead with outcomes", arc=["Hook", "Flow", "Close"], strength="Fast", risk="Short", recommended=True),
                StoryboardAngle(id="a2", title="Tech Angle", hook="Deep architecture", arc=["Spec", "Diagrams", "Proof"], strength="Rigorous", risk="Dense", recommended=False),
                StoryboardAngle(id="a3", title="Story Angle", hook="First principles", arc=["Why", "How", "What"], strength="Clear", risk="Longer", recommended=False),
            ])
            assert len(opts.angles_frame.winfo_children()) == 3
            assert opts.selected_angle is not None and opts.selected_angle.id == "a1"
            opts.destroy()

            # Open Studio Note viewer & verify Study Guide PDF download
            note_dlg = _StudioNoteDialog(app, app.COLORS, note)
            note_dlg.withdraw()
            note_dlg.update_idletasks()
            guide_pdf = Path(tmpdir) / "ui_guide.pdf"
            assert note_dlg._save_pdf(save_path=str(guide_pdf)) == guide_pdf
            assert guide_pdf.exists() and guide_pdf.stat().st_size > 1000
            note_dlg.destroy()
        finally:
            app.destroy()
