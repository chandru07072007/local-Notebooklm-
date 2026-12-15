from unittest.mock import MagicMock, patch
import sys
import tempfile
from pathlib import Path
from local_notebook import config as app_config
from local_notebook.local.bootstrap import (
    SetupReport,
    _choose_docker_port,
    _stream_command,
    check_database,
    classify_ollama_models,
    find_docker_executable,
    find_ollama_executable,
    inspect_environment,
    install_ollama_windows,
    model_matches,
    pick_best_system_models,
    recommended_local_model,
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
        report = inspect_environment(db_path=db_path, runtime_mode="native")
        assert report.db_ready is True
        if find_ollama_executable() is not None and report.ollama_running:
            assert report.all_ready is True

        events = []
        setup_report = run_auto_setup(
            db_path=db_path,
            runtime_mode="native",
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


def test_docker_port_fallback_and_dynamic_url():
    original_url = app_config.get_ollama_base_url()
    try:
        with patch("local_notebook.local.bootstrap.is_port_free", return_value=True):
            assert _choose_docker_port() == app_config.DOCKER_PRIMARY_PORT
        with patch("local_notebook.local.bootstrap.is_port_free", return_value=False):
            assert _choose_docker_port() == app_config.DOCKER_FALLBACK_PORT

        app_config.set_ollama_base_url("http://localhost:11435/")
        assert app_config.get_ollama_base_url() == "http://localhost:11435"

        if find_docker_executable():
            docker_report = inspect_environment(runtime_mode="docker")
            assert docker_report.docker_installed is True
    finally:
        app_config.set_ollama_base_url(original_url)


def test_stream_command_handles_carriage_return_lines():
    events = []
    rc = _stream_command(
        [sys.executable, "-c", "import sys; sys.stdout.write('Pulling\\rPull complete\\n')"],
        stage="container",
        on_progress=events.append,
        timeout=15,
    )
    assert rc == 0
    logs = [e.get("log", "").strip() for e in events]
    assert "Pulling" in logs
    assert "Pull complete" in logs


def test_install_ollama_windows_direct_download_fallback():
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"content-length": "10"}
    mock_resp.iter_content.return_value = [b"0123456789"]
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False

    events = []
    with (
        patch("local_notebook.local.bootstrap.os.name", "nt"),
        patch("local_notebook.local.bootstrap.shutil.which", return_value=None),
        patch("local_notebook.local.bootstrap.requests.get", return_value=mock_resp),
        patch("local_notebook.local.bootstrap.subprocess.run", return_value=MagicMock(returncode=0)),
        patch("local_notebook.local.bootstrap.find_ollama_executable", return_value="C:\\Ollama\\ollama.exe"),
    ):
        assert install_ollama_windows(on_progress=events.append) is True

    logs = "\n".join(e.get("log") or "" for e in events)
    assert "OllamaSetup.exe" in logs
    assert "C:\\Ollama\\ollama.exe" in logs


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
            assert dlg._details_visible is False
            dlg._toggle_details()
            assert dlg._details_visible is True
            term_content = dlg.terminal_text.get("1.0", "end")
            assert str(db_path) in term_content
            assert "nomic-embed-text" in term_content
            dlg.destroy()
        finally:
            app.destroy()


def test_recommended_model_and_settings_roundtrip():
    with patch("local_notebook.local.bootstrap.detect_gpu_vram_gb", return_value=None):
        model, desc = recommended_local_model()
        assert model == app_config.LIGHT_LOCAL_MODEL
        assert "Light & Fast" in desc

    with patch("local_notebook.local.bootstrap.detect_gpu_vram_gb", return_value=8.0):
        model, desc = recommended_local_model()
        assert model == app_config.DEFAULT_LOCAL_MODEL
        assert "8.0 GB GPU" in desc

    with tempfile.TemporaryDirectory() as tmpdir:
        settings_file = Path(tmpdir) / "settings.json"
        app_config.save_user_settings({"llm_model": "qwen2.5:3b", "offline_lite": True}, path=settings_file)
        loaded = app_config.load_user_settings(path=settings_file)
        assert loaded["llm_model"] == "qwen2.5:3b"
        assert loaded["offline_lite"] is True


def test_classify_and_auto_adopt_existing_system_models():
    installed = ["llama3.2:latest", "mxbai-embed-large:latest", "mistral:7b"]
    llms, embeds = classify_ollama_models(installed)
    assert llms == ["llama3.2:latest", "mistral:7b"]
    assert embeds == ["mxbai-embed-large:latest"]

    picked_llm, picked_embed = pick_best_system_models(installed)
    assert picked_llm == "llama3.2:latest"
    assert picked_embed == "mxbai-embed-large:latest"

    orig_llm = app_config.get_local_model()
    orig_embed = app_config.get_embedding_model()
    try:
        app_config.set_local_model("qwen2.5:7b")
        app_config.set_embedding_model("nomic-embed-text")
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "adopt_test.db"
            settings_path = Path(tmpdir) / "settings.json"
            with (
                patch("local_notebook.local.bootstrap.find_ollama_executable", return_value="C:\\Ollama\\ollama.exe"),
                patch("local_notebook.local.bootstrap.query_ollama_models", return_value=installed),
                patch("local_notebook.local.bootstrap.pull_ollama_model") as pull_mock,
                patch("local_notebook.config.SETTINGS_PATH", settings_path),
                patch("local_notebook.local.bootstrap.save_user_settings") as save_mock,
            ):
                report = run_auto_setup(
                    db_path=db_path,
                    runtime_mode="native",
                    adopt_existing_models=True,
                    auto_pull_models=True,
                )
            pull_mock.assert_not_called()
            save_mock.assert_called()
            assert report.all_ready is True
            assert report.llm_model == "llama3.2:latest"
            assert report.embed_model == "mxbai-embed-large:latest"
            assert report.reused_existing_llm is True
            assert report.reused_existing_embed is True
    finally:
        app_config.set_local_model(orig_llm)
        app_config.set_embedding_model(orig_embed)


def test_setup_wizard_shows_4_steps_and_detected_models():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "wizard_ui.db"
        fake_report = SetupReport(
            runtime_mode="native",
            db_ready=True,
            db_path=str(db_path),
            ollama_installed=True,
            ollama_running=True,
            available_models=["llama3.2:latest", "nomic-embed-text:latest"],
            detected_llms=["llama3.2:latest"],
            detected_embeds=["nomic-embed-text:latest"],
            llm_model="llama3.2:latest",
            embed_model="nomic-embed-text:latest",
            llm_ready=True,
            embed_ready=True,
            reused_existing_llm=True,
        )
        app = LocalNotebookDesktop()
        try:
            dlg = _SetupDialog(
                parent=app,
                colors=app.COLORS,
                db_path=db_path,
                initial_report=fake_report,
                on_complete=lambda: None,
                on_seed_sample=lambda: None,
            )
            dlg.update_idletasks()
            assert len(dlg.step_badges) == 4
            assert "Found 1 AI model(s)" in dlg.detected_banner.cget("text")
            assert any("llama3.2:latest" in v for v in dlg.model_combo.cget("values"))
            assert dlg._ready_to_finish is True
            assert "Start App" in dlg.install_btn.cget("text")
            dlg.destroy()
        finally:
            app.destroy()
