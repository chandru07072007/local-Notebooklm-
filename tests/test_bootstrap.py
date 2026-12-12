import tempfile
from pathlib import Path
from local_notebook.local.bootstrap import (
    check_database,
    find_ollama_executable,
    inspect_environment,
    model_matches,
    run_auto_setup,
)
from local_notebook.local.engine import LocalEngine
from local_notebook.desktop import LocalNotebookDesktop, _SetupDialog


def test_check_database_initializes_schema():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "bootstrap_test.db"
        info = check_database(db_path)
        assert info["db_ready"] is True
        assert db_path.exists()
        assert info["notebook_count"] == 0
        assert info["chunk_count"] == 0


def test_model_matches_handles_tags():
    available = ["qwen2.5:7b", "nomic-embed-text:latest"]
    assert model_matches(available, "qwen2.5:7b") is True
    assert model_matches(available, "nomic-embed-text") is True
    assert model_matches(available, "llama3.2:latest") is False


def test_inspect_and_auto_setup_against_local_env():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "env_test.db"
        report = inspect_environment(db_path=db_path)
        assert report.db_ready is True
        if find_ollama_executable() is not None and report.ollama_running:
            assert report.all_ready is True

        events = []
        setup_report = run_auto_setup(
            db_path=db_path,
            auto_install_ollama=False,
            auto_pull_models=False,
            on_progress=events.append,
        )
        assert setup_report.db_ready is True
        stages = [e["stage"] for e in events]
        assert "database" in stages
        assert "complete" in stages
        logs = "\n".join(e.get("log") or "" for e in events)
        assert str(db_path) in logs


def test_seed_sample_notebook_and_setup_dialog():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "seed_test.db"
        engine = LocalEngine(db_path)
        nb = engine.seed_sample_notebook()
        assert nb is not None
        sources = engine.list_sources(nb.id)
        assert len(sources) == 1
        assert "Quantum" in sources[0].title

        app = LocalNotebookDesktop()
        try:
            dlg = _SetupDialog(
                parent=app,
                colors=app.COLORS,
                db_path=db_path,
                initial_report=inspect_environment(db_path=db_path),
                on_complete=lambda: None,
                on_seed_sample=lambda: None,
            )
            dlg.update_idletasks()
            term_content = dlg.terminal_text.get("1.0", "end")
            assert str(db_path) in term_content
            assert "nomic-embed-text" in term_content
            dlg.destroy()
        finally:
            app.destroy()
