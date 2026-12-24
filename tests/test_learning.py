"""Offline tests for the local contextual bandit and feedback controls."""
import random
import sqlite3
from unittest.mock import patch

import numpy as np
import pytest

from local_notebook.desktop import LocalNotebookDesktop
from local_notebook.hybrid import HybridClient
from local_notebook.learning_ui import FeedbackBar, LearningSettings
from local_notebook.local.engine import LocalEngine
from local_notebook.local.learning import choose, classify
from local_notebook.models import Chunk


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    client = HybridClient()
    engine = client.local = LocalEngine(tmp_path / "notebook.db")
    nb = engine.create_notebook("Retrieval test")
    source = engine.storage.add_source(nb.id, "Physics", "text", "Two passages")
    engine.storage.save_chunks([
        Chunk(id=str(i), notebook_id=nb.id, source_id=source.id,
              chunk_index=i, text=text, page_number=i + 1)
        for i, text in enumerate(["Semantic result.", "Keyword result."])
    ])
    monkeypatch.setattr(engine.vector_store, "_dense_scores", lambda *a: np.array([.98, .33]))
    monkeypatch.setattr(engine.vector_store, "_sparse_scores", lambda *a: np.array([.07, .92]))
    monkeypatch.setattr(engine.rag, "_call_llm", lambda *a, **kw: "Supported answer [1].")
    return client, nb.id


def test_categories_and_learning():
    assert [classify(q) for q in ("When?", "How does this work?", "Compare ideas", "Summarize")] == [
        "factual", "explanatory", "comparison", "summary"
    ]
    rng = random.Random(42)
    counts = {}
    actions = []
    for _ in range(500):
        strategy = choose(counts, rng)
        wins, losses = counts.get(strategy, (0, 0))
        reward = rng.random() < (0.9 if strategy == "keyword" else 0.2)
        counts[strategy] = (wins + reward, losses + (not reward))
        actions.append(strategy)
    assert actions[0] == "default"
    assert actions[-100:].count("keyword") >= 90


def test_feedback_lifecycle_and_isolation(workspace):
    client, nb = workspace
    engine = client.local
    other = engine.create_notebook("Unrelated")
    answer = client.query(nb, "Explain gravity")
    assert answer.learning.strategy == "default"
    client.record_feedback(answer, True)
    client.record_feedback(answer, True)
    assert client.learning_stats(nb) == dict(enabled=True, total=1, helpful=1,
                                            helpful_percent=100, best_strategy="default")
    restarted = LocalEngine(engine.storage.db_path)
    assert restarted.learning_stats(nb) == client.learning_stats(nb)
    assert restarted.learning_stats(other.id)["total"] == 0
    assert restarted.storage.learning_counts(nb, "comparison") == (True, {})
    client.record_feedback(answer, False)
    assert restarted.storage.learning_counts(nb, "explanatory") == (True, {"default": (0, 1)})
    client.record_feedback(answer, None)
    assert restarted.learning_stats(nb)["total"] == 0
    client.record_feedback(answer, True)
    client.set_learning_enabled(nb, False)
    assert not restarted.learning_stats(nb)["enabled"]
    with pytest.raises(ValueError):
        client.record_feedback(answer, False)
    assert client.query(nb, "Explain gravity").learning is None
    assert restarted.learning_stats(nb)["total"] == 1
    client.reset_learning(nb)
    assert restarted.learning_stats(nb)["total"] == 0
    assert not restarted.learning_stats(nb)["enabled"]
    client.set_learning_enabled(nb, True)
    client.record_feedback(answer, False)
    engine.delete_notebook(nb)
    with sqlite3.connect(engine.storage.db_path) as conn:
        assert not conn.execute("SELECT * FROM retrieval_feedback").fetchall()
        assert not conn.execute("SELECT * FROM learning_settings").fetchall()


@pytest.mark.parametrize("adapter", [False, True])
def test_strategy_changes_ranking_and_citation(workspace, adapter):
    client, nb = workspace
    retriever = client.local.rag.retriever
    if not adapter:
        retriever.available = False
    first = client.query(nb, "Explain gravity", top_k=1)
    assert first.citations[0].page_number == 1
    client.record_feedback(first, False)
    with patch("local_notebook.local.learning.random.betavariate", side_effect=[.1, .2, .3, .9]):
        second = client.query(nb, "Explain gravity", top_k=1)
    assert second.learning.strategy == "keyword"
    assert second.citations[0].page_number == 2
    assert second.learning.answer_id != first.learning.answer_id
    client.record_feedback(second, True)
    assert client.learning_stats(nb)["best_strategy"] == "keyword"
    assert client.query(nb, "Summarize").learning.strategy == "default"


def test_no_credit_for_unverified_or_sparse_only_answers(workspace, monkeypatch):
    client, nb = workspace
    engine = client.local
    monkeypatch.setattr(engine.rag, "_call_llm", lambda *a, **kw: "Bad citation [999].")
    invalid = client.query(nb, "Query")
    assert not invalid.citations and invalid.learning is None
    with pytest.raises(ValueError):
        client.record_feedback(invalid, True)
    monkeypatch.setattr(engine.rag, "_call_llm", lambda *a, **kw: "")
    monkeypatch.setattr(engine.vector_store, "_dense_scores", lambda *a: None)
    offline = client.query(nb, "Query")
    assert offline.citations and offline.learning is None
    monkeypatch.setattr(engine.vector_store, "_sparse_scores", lambda *a: np.zeros(2))
    empty = client.query(nb, "Query")
    assert not empty.citations and empty.learning is None


@patch.object(LocalNotebookDesktop, "_refresh_status_async", lambda self: None)
@patch.object(LocalNotebookDesktop, "_run_startup_check_async", lambda self: None)
def test_chat_feedback_and_settings(workspace):
    client, nb = workspace
    app = LocalNotebookDesktop(client)
    try:
        app.update_idletasks()
        for question in ("Explain gravity", "Compare ideas"):
            app._begin_chat_turn(question)
            app._finish_chat_turn(question, client.query(nb, question))
        bars = [w for w in app.answer_text.winfo_children() if isinstance(w, FeedbackBar)]
        assert len(bars) == 2
        bars[0].buttons[0].invoke()
        bars[0].buttons[1].invoke()
        bars[1].buttons[0].invoke()
        assert client.learning_stats(nb)["helpful_percent"] == 50
        bars[0].buttons[2].invoke()
        assert client.learning_stats(nb)["total"] == 1
        app.setup_button.invoke()
        settings = next(w for w in app.winfo_children() if isinstance(w, LearningSettings))
        assert settings.values["percent"].cget("text") == "100%"
        settings.toggle.invoke()
        assert bars[0].buttons[0].instate(["disabled"])
        settings.toggle.invoke()
        with patch("tkinter.messagebox.askyesno", return_value=True):
            settings.reset.invoke()
        assert client.learning_stats(nb)["total"] == 0
        assert all(bar.rating is None for bar in bars)
        assert len(app.chat_history) == 4
    finally:
        app.destroy()


def test_cli_feedback_is_opt_in(workspace, monkeypatch):
    from typer.testing import CliRunner
    from local_notebook import cli

    client, nb = workspace
    monkeypatch.setattr(cli, "client", client)
    runner = CliRunner()
    result = runner.invoke(cli.app, ["ask", nb, "Explain gravity"])
    assert result.exit_code == 0 and "Helpful?" not in result.stdout
    assert client.learning_stats(nb)["total"] == 0
    rated = runner.invoke(cli.app, ["ask", nb, "Explain gravity", "--rate"], input="y\n")
    assert "Feedback saved" in rated.stdout
    stats = runner.invoke(cli.app, ["learning", nb])
    assert "Rated answers: 1" in stats.stdout


def test_existing_database_upgrade_and_privacy(workspace):
    client, nb = workspace
    path = client.local.storage.db_path
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE retrieval_feedback")
        conn.execute("DROP TABLE learning_settings")
    client.local = LocalEngine(path)
    assert client.local.get_notebook(nb).title == "Retrieval test"
    assert len(client.local.list_sources(nb)) == 1
    assert client.learning_stats(nb)["enabled"]
    with sqlite3.connect(path) as conn:
        fields = {r[1] for r in conn.execute("PRAGMA table_info(retrieval_feedback)")}
        assert fields == {"notebook_id", "answer_id", "strategy", "category", "helpful", "rated_at"}
