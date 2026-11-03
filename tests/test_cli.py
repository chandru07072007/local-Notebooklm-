import tempfile
from pathlib import Path
from typer.testing import CliRunner
from local_notebook.cli import app

runner = CliRunner()


def test_cli_status():
    result = runner.invoke(app, ["status"])
    assert result.exit_code == 0
    assert "NotebookLM System Status" in result.stdout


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
