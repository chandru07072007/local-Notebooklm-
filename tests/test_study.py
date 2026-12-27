"""Study integration tests with isolated SQLite and fake Ollama responses."""
import csv
import time
import tkinter as tk

import pytest
from typer.testing import CliRunner

from local_notebook import config
from local_notebook.local import model_adapter
from local_notebook.local.storage import LocalStorage
from local_notebook.local.study import StudyService, validate
from local_notebook.models import Chunk
from local_notebook.study_ui import StudyWindow

TEXT = ("Photosynthesis converts sunlight into chemical energy. "
        "Chlorophyll absorbs sunlight in plant cells. "
        "Carbon dioxide enters the leaf through stomata.")


@pytest.fixture
def setup(tmp_path):
    db = LocalStorage(tmp_path / "study.db")
    nb = db.create_notebook("Science")
    s = db.add_source(nb.id, "Plants", "text", TEXT)
    db.save_chunks([Chunk(id="one", source_id=s.id, notebook_id=nb.id, chunk_index=0, text=TEXT)])
    return StudyService(db), nb, s


def test_resume_export_isolation_and_cleanup(setup, tmp_path):
    service, nb, source = setup
    deck = service.generate(nb.id, model="Source only", count=5, sources=[source.id])
    assert len(deck.items) == 3 and "Only 3" in deck.notice
    deck.submit(["Missed"], False)
    service.storage.save_study(deck)
    db = LocalStorage(service.storage.db_path)
    saved, = db.list_study(nb.id)
    assert saved.current == deck.items[1] and saved.missed() == [0]
    assert db.list_study(db.create_notebook("Other").id) == []
    for suffix, rows, columns in [("csv", 4, 4), ("tsv", 3, 2)]:
        path = tmp_path / ("study." + suffix)
        saved.export(path)
        with path.open(encoding="utf-8", newline="") as f:
            data = list(csv.reader(f, delimiter="," if suffix == "csv" else "\t"))
        assert len(data) == rows and len(data[0]) == columns
    db.delete_source(source.id)
    assert db.list_study(nb.id) == []


@pytest.mark.parametrize("size,batch", [("500M", 1), ("1.5B", 1), ("7B", 2), ("70B", 4)])
def test_model_profiles(monkeypatch, size, batch):
    def api(route, data=None):
        if route == "tags":
            return {"models": [{"name": name} for name in ("custom", "remote", "embed", "x:cloud")]}
        if data["model"] == "remote":
            return {"remote_host": "example.com"}
        return {"capabilities": ["embedding" if data["model"] == "embed" else "completion"],
                "details": {"parameter_size": size}}
    monkeypatch.setattr(model_adapter, "api", api)
    assert list(model_adapter.installed()) == ["custom"]
    assert model_adapter.Generator("custom").batch == batch


def test_remote_blocked_and_cancel(setup, monkeypatch):
    service, nb, source = setup
    monkeypatch.setattr(config, "OLLAMA_BASE_URL", "https://example.com")
    with pytest.raises(ValueError):
        model_adapter.installed()
    with pytest.raises(InterruptedError):
        service.generate(nb.id, cancelled=lambda: True)
    assert not service.storage.list_study(nb.id)
    assert service.generate(nb.id).current.origin == "Source only"
    with pytest.raises(ValueError):
        service.generate(nb.id, sources=["outside"])


def test_retry_and_citation(setup, monkeypatch):
    service, nb, source = setup
    monkeypatch.setattr(model_adapter, "installed", lambda: {"test": {}})
    draft = dict(question="What absorbs sunlight?", answers=["Chlorophyll"],
                 quote=TEXT.split(". ")[1], explanation="Plant pigment.")
    calls = []

    def ask(self, text, kind, batch, level, focus, retry):
        calls.append(retry)
        return [draft if retry else dict(draft, quote="Not present in the document.")]
    monkeypatch.setattr(model_adapter.Generator, "ask", ask)
    d = service.generate(nb.id, model="test", count=1, kind="card", topic="plant")
    assert calls == [False, True] and d.current.origin == "test"
    assert d.submit(["  chlorophyll. "])
    assert d.history == [(1, 1)]
    with pytest.raises(ValueError):
        validate(dict(draft, options=["x", "x", "y", "z"]), "choice", TEXT)


def test_schedule_and_adaptation(setup):
    service, nb, _ = setup
    d = service.generate(nb.id, model="Source only", count=1, level="Adaptive")
    assert d.level == "Easy"
    for days in (1, 3, 7):
        d.start()
        d.submit([], True)
        assert abs(d.items[0].due - time.time() - days * 86400) < 2
    service.storage.save_study(d)
    assert service.generate(nb.id, model="Source only", level="Adaptive").level == "Hard"
    d.start()
    d.submit([], False)
    assert d.items[0].streak == 0


def test_cli(setup, monkeypatch, tmp_path):
    from local_notebook import cli
    service, nb, _ = setup
    monkeypatch.setattr(cli.client.local, "study", service)
    out = tmp_path / "cards.tsv"
    result = CliRunner().invoke(cli.app, ["study", nb.id, "--model", "Source only",
                                          "--count", "1", "--export", str(out)])
    assert result.exit_code == 0, result.output
    assert out.exists()


def test_study_window(setup, monkeypatch):
    service, nb, _ = setup
    monkeypatch.setattr("local_notebook.study_ui.installed", lambda: {})
    root = tk.Tk()
    root.withdraw()
    try:
        win = StudyWindow(root, service, nb, True)
        win.setup()
        root.update()
        deck = service.generate(nb.id, model="Source only", count=1)
        win.play(deck)
        win.reveal(deck)
        deck.submit([], False)
        win.results(deck)
        win.mistakes(deck)
        win.switch()
        quiz = service.generate(nb.id, model="Source only", kind="mixed", minutes=1)
        win.play(quiz)
        quiz.deadline = time.time() - 1
        win.play(quiz)
        assert not quiz.current and sum(quiz.results) == 0
        win.close()
    finally:
        root.destroy()


@pytest.mark.parametrize("mode", ["Practice", "Exam"])
@pytest.mark.parametrize("correct", [True, False])
def test_quiz_submit_controls(setup, monkeypatch, mode, correct):
    service, nb, _ = setup
    deck = service.generate(nb.id, model="Source only", count=1, kind="choice", mode=mode)
    item = deck.current
    monkeypatch.setattr("local_notebook.study_ui.messagebox.showinfo", lambda *a, **kw: None)
    root = tk.Tk()
    root.withdraw()
    try:
        win = StudyWindow(root, service, nb, False)
        win.play(deck)
        controls = win.body.winfo_children()
        radios = [w for w in controls if isinstance(w, tk.Radiobutton)]
        assert len(radios) == 4
        for index, radio in enumerate(radios):
            assert radio.cget("text").startswith(chr(65 + index) + ".")
        next(w for w in radios if item.correct([w.cget("value")]) == correct).invoke()
        submit = next(w for row in controls for w in row.winfo_children()
                      if w.winfo_class() == "TButton" and w.cget("text") == "Submit answer")
        submit.invoke()
        assert service.storage.list_study(nb.id)[0].results == [correct]
        labels = [w.cget("text") for w in win.body.winfo_children() if isinstance(w, tk.Label)]
        assert any("[Your answer]" in v for v in labels)
        assert any("[Correct]" in v and item.answers[0] in v for v in labels)
        win.close()
    finally:
        root.destroy()


def test_source_only_never_calls_ollama(setup, monkeypatch):
    service, nb, _ = setup
    monkeypatch.setattr(model_adapter, "api", lambda *args: pytest.fail("Unexpected network request"))
    d = service.generate(nb.id, model="Source only", count=2)
    assert len(d.items) == 2
    service.storage.delete_notebook(nb.id)
    assert service.storage.list_study(nb.id) == []


def test_invalid_json_retries_plain_prompt(setup, monkeypatch):
    import json
    service, nb, _ = setup
    calls = []
    monkeypatch.setattr(model_adapter, "installed", lambda: {"test": {}})

    def fake(route, data, timeout):
        calls.append(data)
        result = dict(items=[dict(question="What absorbs sunlight?", answers=["Chlorophyll"],
                                  quote=TEXT.split(". ")[1], explanation="Plant pigment.")])
        return {"message": {"content": "broken" if len(calls) == 1 else json.dumps(result)}}
    monkeypatch.setattr(model_adapter, "api", fake)
    d = service.generate(nb.id, model="test", count=1)
    assert "format" in calls[0] and "format" not in calls[1]
    assert d.current.origin == "test"


@pytest.mark.parametrize("kind", ["choice", "quiz", "mcq", "mixed"])
def test_structured_options(setup, monkeypatch, kind):
    import json
    service, nb, _ = setup
    monkeypatch.setattr(model_adapter, "installed", lambda: {"test": {}})
    def respond(route, data, timeout):
        assert route == "chat" and isinstance(data["format"], dict)
        answer = ["sunlight"]
        wrong = ["water", "air", "soil"]
        result = dict(items=[dict(question="Which terms occur here?", answers=answer,
                                  distractors=wrong, quote=TEXT.split(". ")[0],
                                  explanation="Mentioned in the passage.")])
        return {"message": {"content": json.dumps(result)}}
    monkeypatch.setattr(model_adapter, "api", respond)
    d = service.generate(nb.id, model="test", count=1, kind=kind)
    assert d.current.kind == "choice" and len(d.current.options) == 4
    assert d.submit(list(reversed(d.current.answers)))


def test_unquoted_second_answer():
    draft = dict(question="What two things are mentioned?", answers=["sunlight", "water"],
                 options=["sunlight", "water", "soil", "air"], quote=TEXT.split(". ")[0],
                 explanation="Study statement.")
    with pytest.raises(ValueError, match="Exactly one"):
        validate(draft, "choice", TEXT)


def test_multiple_source_coverage(setup):
    service, nb, source = setup
    other = service.storage.add_source(nb.id, "Second", "text", TEXT)
    service.storage.save_chunks([Chunk(id="two", source_id=other.id, notebook_id=nb.id,
                                       chunk_index=0, text=TEXT)])
    from local_notebook.local.study import passages
    chunks = service.storage.get_chunks_for_notebook(nb.id)
    assert {c.source_id for _, c, _ in passages(chunks, "", 45)[:2]} == {source.id, other.id}


@pytest.mark.parametrize("kind", ["short", "multiple", "scenario"])
def test_unsupported_formats(setup, kind):
    service, nb, _ = setup
    with pytest.raises(ValueError, match="MCQs"):
        service.generate(nb.id, kind=kind, model="Source only")


def test_mcq_marks_and_expiry(setup):
    service, nb, _ = setup
    d = service.generate(nb.id, kind="quiz", model="Source only", minutes=1, count=3)
    for item in d.items:
        assert len(set(item.options)) == 4 and item.answers[0] in item.quote
        assert sum(item.correct([o]) for o in item.options) == 1
    with pytest.raises(ValueError):
        d.submit(d.current.options)
    assert d.submit(d.current.answers)
    wrong = next(x for x in d.current.options if x not in d.current.answers)
    assert not d.submit([wrong], True)
    d.deadline = time.time() - 1
    assert not d.submit(d.current.answers)
    assert d.marks() == (1, 1, 1)
    assert d.history == [(1, 3)]
    assert d.missed() == [1, 2]
    d.start(d.missed())
    assert d.submit(d.current.answers)
    assert d.submit(d.current.answers)
    assert d.marks() == (2, 0, 0)


def test_main_content_only(setup, monkeypatch):
    service, nb, _ = setup
    db = service.storage
    src = db.add_source(nb.id, "Book", "pdf", TEXT)
    chunks = [Chunk(id=f"pg{i}", source_id=src.id, notebook_id=nb.id, chunk_index=i,
                    page_number=i, text=f"Science workbook {i}\n# Unit title\n{TEXT}\nPublisher imprint\nPage {i} of 2")
              for i in (1, 2)]
    db.save_chunks(chunks)
    captured = []
    monkeypatch.setattr(model_adapter, "installed", lambda: {"test": {}})

    def ask(self, text, kind, *args):
        captured.append(text)
        assert kind == "choice"
        return []
    monkeypatch.setattr(model_adapter.Generator, "ask", ask)
    deck = service.generate(nb.id, kind="choice", sources=[src.id], model="test", count=3)
    assert captured and all(text == TEXT for text in captured)
    assert all(i.quote in TEXT and i.kind == "choice" for i in deck.items)
    assert all(x in TEXT for i in deck.items for x in i.options)
    with pytest.raises(ValueError, match="No matching"):
        service.generate(nb.id, sources=[src.id], topic="imprint", model="Source only")
    assert any("Publisher imprint" in c.text for c in db.get_chunks_for_notebook(nb.id))


def test_nested_html_header():
    from local_notebook.local.parsers import HTMLTextExtractor
    extractor = HTMLTextExtractor()
    extractor.feed("<head><title>Site</title></head><header><nav>Links</nav>Banner</header>"
                   "<main>Body</main><footer><nav>Links</nav>Credits</footer>")
    assert extractor.get_text() == "Body"


def test_key_must_appear_in_evidence():
    raw = dict(question="What absorbs sunlight?", answers=["water"],
               options=["water", "soil", "air", "chlorophyll"],
               quote=TEXT.split(". ")[1], explanation="Source.")
    with pytest.raises(ValueError, match="supporting excerpt"):
        validate(raw, "choice", TEXT)


def test_mixed_offline_roundtrip(setup, tmp_path):
    service, nb, _ = setup
    deck = service.generate(nb.id, kind="mixed", model="Source only", count=4)
    assert [i.kind for i in deck.items] == ["choice", "boolean", "blank", "matching"]
    for item in deck.items:
        assert item.quote in TEXT
        with pytest.raises(ValueError):
            deck.submit([])
        if item.kind == "matching":
            with pytest.raises(ValueError):
                deck.submit([item.answers[0]] * 2)
            assert not deck.submit(item.answers[::-1])
        else:
            assert deck.submit(["  " + item.answers[0].upper() + ". "] if item.kind == "blank" else item.answers)
        service.storage.save_study(deck)
        deck, = service.storage.list_study(nb.id)
    assert deck.marks() == (3, 1, 0)
    deck.start(deck.missed())
    assert deck.submit(deck.current.answers)
    for ext in ("csv", "tsv"):
        path = tmp_path / ("quiz." + ext)
        deck.export(path)
        assert deck.items[-1].answer_text() in path.read_text(encoding="utf-8")


def test_mixed_model(setup, monkeypatch):
    import json
    service, nb, _ = setup
    monkeypatch.setattr(model_adapter, "installed", lambda: {"test": {}})
    quote = TEXT.split(". ")[0]
    drafts = iter([
        dict(question="What is converted?", answers=["sunlight"], distractors=["air", "soil", "water"]),
        dict(question=quote.replace("sunlight", "water"), answers=["False"]),
        dict(question=quote.replace("sunlight", "____"), answers=["sunlight"]),
        dict(question="Match each term to its role.", terms=["Photosynthesis", "Chlorophyll"],
             answers=["converts sunlight", "absorbs sunlight"], quote=TEXT)
    ])

    def respond(route, data, timeout):
        item = dict(quote=quote, explanation="See the cited source.")
        item.update(next(drafts))
        return {"message": {"content": json.dumps({"items": [item]})}}

    monkeypatch.setattr(model_adapter, "api", respond)
    deck = service.generate(nb.id, kind="mixed", count=4, model="test")
    for item in deck.items:
        assert item.origin == "test" and deck.submit(item.answers)


def test_mixed_batches_are_counted_per_format(setup, monkeypatch):
    service, nb, _ = setup
    monkeypatch.setattr(model_adapter, "installed", lambda: {"test": {}})
    calls = []

    def ask(self, text, kind, batch, *args):
        calls.append(kind)
        if kind == "blank":
            quote = TEXT.split(". ")[calls.count(kind) - 1]
            return [dict(question="What word is missing?", quote=f'"{quote}"',
                         answers=["sunlight"], explanation="The energy source.")]
        return []

    monkeypatch.setattr(model_adapter.Generator, "ask", ask)
    deck = service.generate(nb.id, kind="mixed", count=8, model="test")
    blanks = [item for item in deck.items if item.kind == "blank"]
    assert len(blanks) == 2 and all(i.origin == "test" and "____" in i.question for i in blanks)


@pytest.mark.parametrize("kind,inputs", [("blank", "photosynthesis\n"), ("boolean", "1\n"), ("matching", "1\n2\n")])
def test_quiz_cli(setup, monkeypatch, kind, inputs):
    from local_notebook import cli
    service, nb, _ = setup
    monkeypatch.setattr(cli.client.local, "study", service)
    result = CliRunner().invoke(cli.app, ["study", nb.id, "--model", "Source only", "--kind", kind,
                                          "--count", "1", "--play"], input=inputs)
    assert result.exit_code == 0, result.output
    assert "Score:" in result.output


@pytest.mark.parametrize("kind", ["boolean", "blank", "matching"])
def test_new_controls(setup, kind):
    service, nb, _ = setup
    deck = service.generate(nb.id, kind=kind, count=1, model="Source only")
    item = deck.current
    root = tk.Tk()
    root.withdraw()
    try:
        win = StudyWindow(root, service, nb, False)
        win.play(deck)
        controls = win.body.winfo_children()
        children = [w for row in controls for w in row.winfo_children()]
        if kind == "boolean":
            next(w for w in controls if isinstance(w, tk.Radiobutton) and w.cget("value") == item.answers[0]).invoke()
        elif kind == "blank":
            next(w for w in children if w.winfo_class() == "TEntry").insert(0, item.answers[0])
        else:
            combos = [w for w in children if w.winfo_class() == "TCombobox"]
            for box, answer in zip(combos, item.answers):
                box.current(item.options.index(answer))
        next(w for w in children if w.winfo_class() == "TButton" and w.cget("text") == "Submit answer").invoke()
        assert deck.results == [True]
        win.close()
    finally:
        root.destroy()
