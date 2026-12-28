"""Tests for the AI Deep Research Agent, SQLite cascade, PDF/MD exports, CLI, and Desktop UI."""
import tempfile
from pathlib import Path
from typer.testing import CliRunner

from local_notebook.cli import app
from local_notebook.desktop import LocalNotebookDesktop
from local_notebook.hybrid import HybridClient
from local_notebook.local.engine import LocalEngine
from local_notebook.local.parsers import DocumentParser


def test_deep_research_multi_hop_offline_fallback():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        d1 = tmp_path / "architecture.md"
        d1.write_text("# Retrieval Architecture\nHybrid retrieval blends dense cosine similarity with TF-IDF.", encoding="utf-8")
        d2 = tmp_path / "benchmarks.md"
        d2.write_text("# Benchmarks\nHybrid retrieval improved Recall@5 by 18 percent over sparse baselines.", encoding="utf-8")
        d3 = tmp_path / "limitations.md"
        d3.write_text("# Limitations\nLarge PDFs increase CPU indexing latency without GPU acceleration.", encoding="utf-8")

        engine = LocalEngine(db_path=tmp_path / "research.db")
        engine.vector_store._dense_available = False
        engine.rag._post_ollama_chat = lambda *_args, **_kwargs: ""

        nb = engine.create_notebook("Deep Research Lab")
        for doc in (d1, d2, d3):
            engine.add_source(nb.id, str(doc))

        events = []
        report = engine.run_deep_research(
            nb.id,
            "Compare hybrid retrieval architecture, benchmarks, and limitations",
            depth="standard",
            on_event=events.append,
        )

        assert report.id
        assert len(report.steps) == 4
        assert "## Executive Summary" in report.report_markdown
        assert "## Key Findings by Sub-Question" in report.report_markdown
        assert len(report.citations) >= 1
        stages = [ev.get("step") for ev in events if ev.get("type") == "step"]
        assert "planning" in stages
        assert "investigating" in stages
        assert "synthesizing" in stages
        assert "verifying" in stages


def test_deep_research_llm_reflection_seed_url_and_citation_sanitization(monkeypatch):
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        doc = tmp_path / "notes.md"
        doc.write_text("# Qubits\nSuperposition enables parallel amplitude interference.", encoding="utf-8")

        monkeypatch.setattr(
            DocumentParser,
            "parse_url",
            staticmethod(lambda url: ("Quantum Error Notes", "Surface codes mitigate decoherence errors.", [("Surface codes mitigate decoherence errors.", 1)])),
        )

        engine = LocalEngine(db_path=tmp_path / "llm_research.db")
        engine.vector_store._dense_available = False

        calls = {"n": 0}

        def fake_chat(messages, timeout=30.0):
            calls["n"] += 1
            user_txt = messages[-1]["content"]
            if "Output only a JSON array" in messages[0]["content"] or "research planner" in user_txt.lower():
                return '["How does superposition work?", "How do surface codes mitigate completely unknown moonbeams?"]'
            if "alternative search query" in user_txt.lower():
                return "surface codes decoherence"
            return (
                "# Deep Research: Quantum Computing\n\n"
                "## Executive Summary\nSuperposition and surface codes mitigate errors [1][99].\n\n"
                "## Key Findings by Sub-Question\n- Evidence grounded [1][2].\n\n"
                "## Cross-Source Synthesis & Contradictions\n- Consistent findings [1].\n\n"
                "## Evidence Gaps & Confidence\n- High confidence.\n\n"
                "## Recommended Next Steps\n- Benchmark fault tolerance.\n"
            )

        engine.rag._post_ollama_chat = fake_chat
        nb = engine.create_notebook("LLM Research")
        engine.add_source(nb.id, str(doc))

        report = engine.run_deep_research(
            nb.id,
            "Quantum error correction and superposition",
            depth="quick",
            seed_urls=["https://example.org/qec"],
        )

        assert report.web_sources_added == 1
        assert "[99]" not in report.report_markdown  # Out-of-range citation sanitized cleanly
        assert any(c.number == 1 for c in report.citations)


def test_deep_research_persistence_cascade_and_exports():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        doc = tmp_path / "source.md"
        doc.write_text("# Systems\nRaft achieves consensus through leader election and log replication.", encoding="utf-8")

        engine = LocalEngine(db_path=tmp_path / "persist_research.db")
        engine.vector_store._dense_available = False
        engine.rag._post_ollama_chat = lambda *_args, **_kwargs: ""

        nb = engine.create_notebook("Persistence Research")
        engine.add_source(nb.id, str(doc))

        report = engine.run_deep_research(nb.id, "How does Raft achieve consensus?", depth="quick")
        listed = engine.list_research_reports(nb.id)
        assert len(listed) == 1
        assert listed[0].id == report.id

        md_path = engine.export_research_report_markdown(report, output_path=tmp_path / "dossier.md")
        pdf_path = engine.export_research_report_pdf(report, output_path=tmp_path / "dossier.pdf")
        assert md_path.exists() and "Grounded References" in md_path.read_text(encoding="utf-8")
        assert pdf_path.exists() and pdf_path.read_bytes().startswith(b"%PDF")

        # Deleting parent notebook cascades to research_reports
        assert engine.delete_notebook(nb.id)
        assert engine.list_research_reports(nb.id) == []


def test_cli_and_desktop_deep_research_integration(monkeypatch):
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        client = HybridClient()
        client.local = LocalEngine(db_path=tmp_path / "ui_cli_research.db")
        client.local.vector_store._dense_available = False
        client.local.rag._post_ollama_chat = lambda *_args, **_kwargs: ""

        doc = tmp_path / "guide.md"
        doc.write_text("# Consensus\nPaxos and Raft guarantee safety under network partitions.", encoding="utf-8")
        nb = client.create_notebook("Research Desktop")
        client.add_source(nb.id, str(doc))

        import local_notebook.cli as cli_mod
        monkeypatch.setattr(cli_mod, "client", client)
        runner = CliRunner()
        md_file = tmp_path / "cli_out.md"
        res = runner.invoke(
            app,
            ["deep-research", nb.id, "Compare Paxos and Raft", "--depth", "quick", "--md", str(md_file)],
        )
        assert res.exit_code == 0
        assert "Deep Research:" in res.stdout
        assert md_file.exists()

        desktop = LocalNotebookDesktop(client=client)
        try:
            desktop.withdraw()
            desktop.selected_notebook = nb
            desktop._refresh_studio_outputs()
            assert "SAVED OUTPUTS (1)" in desktop.studio_outputs_title.cget("text")

            desktop.deep_research_var.set(True)
            desktop._sync_deep_research_toggle_style()
            assert "Research" in desktop.ask_button.cget("text")
        finally:
            desktop.destroy()
