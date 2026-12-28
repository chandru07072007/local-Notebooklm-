import tempfile
from pathlib import Path
from typer.testing import CliRunner
from unittest.mock import patch
from local_notebook import config as app_config
from local_notebook.cli import app
from local_notebook.local.bootstrap import SetupReport

runner = CliRunner()


def test_cli_status():
    result = runner.invoke(app, ["status"])
    assert result.exit_code == 0
    assert "NotebookLM System Status" in result.stdout


def test_cli_setup_recommends_when_empty_and_selects_after_download():
    orig_llm = app_config.get_local_model()
    try:
        empty_report = SetupReport(
            runtime_mode="native",
            db_ready=True,
            ollama_installed=True,
            ollama_running=True,
            detected_llms=[],
            llm_model="qwen3.5:4b",
            embed_model="nomic-embed-text",
            llm_ready=False,
            embed_ready=True,
        )
        final_report = SetupReport(
            runtime_mode="native",
            db_ready=True,
            ollama_installed=True,
            ollama_running=True,
            detected_llms=["llama3.2:latest", "qwen3.5:4b"],
            detected_embeds=["nomic-embed-text:latest"],
            llm_model="qwen3.5:4b",
            embed_model="nomic-embed-text:latest",
            llm_ready=True,
            embed_ready=True,
        )
        with (
            patch("local_notebook.cli.inspect_environment", return_value=empty_report),
            patch("local_notebook.cli.recommended_local_model", return_value=("qwen3.5:4b", "Standard")),
            patch("local_notebook.cli.run_auto_setup", return_value=final_report) as setup_mock,
        ):
            res = runner.invoke(app, ["setup", "--yes"])
        assert res.exit_code == 0
        assert "Qwen3.5 4B Vision" in res.stdout
        assert "Bonsai 2 2B 1.58-bit" in res.stdout
        assert "Ministral 3 3B Vision" in res.stdout
        assert "Gemma 3 4B Vision" in res.stdout
        assert "Active selected model: qwen3.5:4b" in res.stdout
        setup_mock.assert_called_once()
        assert setup_mock.call_args.kwargs["llm_model"] == "qwen3.5:4b"
    finally:
        app_config.set_local_model(orig_llm)


def test_cli_setup_reuses_existing_model_first():
    existing_report = SetupReport(
        runtime_mode="native",
        db_ready=True,
        ollama_installed=True,
        ollama_running=True,
        detected_llms=["llama3.2:latest"],
        detected_embeds=["nomic-embed-text:latest"],
        llm_model="llama3.2:latest",
        embed_model="nomic-embed-text:latest",
        llm_ready=True,
        embed_ready=True,
        reused_existing_llm=True,
    )
    with (
        patch("local_notebook.cli.inspect_environment", return_value=existing_report),
        patch("local_notebook.cli.run_auto_setup", return_value=existing_report) as setup_mock,
    ):
        res = runner.invoke(app, ["setup", "--yes"])
    assert res.exit_code == 0
    assert "Detected installed AI model(s): llama3.2:latest" in res.stdout
    setup_mock.assert_called_once()
    assert setup_mock.call_args.kwargs["llm_model"] is None
    assert setup_mock.call_args.kwargs["adopt_existing_models"] is True


def test_cli_lifecycle():
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create notebook
        create_res = runner.invoke(app, ["create", "CLI Test Notebook", "--desc", "Automated test"])
        assert create_res.exit_code == 0
        assert "Created notebook 'CLI Test Notebook'" in create_res.stdout

        # List notebooks
        list_res = runner.invoke(app, ["list"])
        assert list_res.exit_code == 0
        assert "CLI Test Notebook" in list_res.stdout

        # Extract ID
        for line in list_res.stdout.splitlines():
            if "CLI Test Notebook" in line:
                nb_id = line.split()[1]  # Extract ID from table column
                break
        else:
            nb_id = None

        if nb_id:
            # Create a sample text file
            sample_file = Path(tmpdir) / "source.txt"
            sample_file.write_text("Local NotebookLM allows querying documents with citations.", encoding="utf-8")

            # Add source
            add_res = runner.invoke(app, ["source", "add", nb_id, str(sample_file)])
            assert add_res.exit_code == 0

            # List sources
            src_list_res = runner.invoke(app, ["source", "list", nb_id])
            assert src_list_res.exit_code == 0
            assert "SOURCE" in src_list_res.stdout.upper()

            # Ask question
            ask_res = runner.invoke(app, ["ask", nb_id, "What does Local NotebookLM do?"])
            assert ask_res.exit_code == 0
            assert "NotebookLM Answer" in ask_res.stdout

            # Clean up
            del_res = runner.invoke(app, ["delete", nb_id])
            assert del_res.exit_code == 0
