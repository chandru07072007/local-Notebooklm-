"""Local study workspace for the desktop Studio panel."""
from collections import defaultdict
from queue import Queue
from threading import Event, Thread
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from local_notebook.local.model_adapter import installed
from local_notebook.local.revision import QUIZ_TYPES, StudySet
from local_notebook.local.study import LEVELS

INK = "#192944"
TEAL = "#086B63"
MUTED = "#52657C"


class StudyWindow(tk.Toplevel):
    def __init__(self, parent, service, notebook, cards):
        super().__init__(parent)
        self.title(f"Study Studio  ·  {notebook.title}")
        self.geometry("790x650")
        self.minsize(620, 450)
        self.transient(parent)
        self.grab_set()
        self.service, self.db = service, service.storage
        self.nb, self.cards = notebook.id, cards
        self.cancel = Event()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.clock = None
        self.home()

    def close(self):
        self.cancel.set()
        self.destroy()

    def page(self, heading, back=True):
        if self.clock:
            self.after_cancel(self.clock)
            self.clock = None
        for child in self.winfo_children():
            child.destroy()
        head = tk.Frame(self, bg=INK, padx=22, pady=14)
        head.pack(fill="x")
        if back:
            ttk.Button(head, text="Library", command=self.home).pack(side="right")
        tk.Label(head, text=heading, font=("Segoe UI", 15, "bold"), bg=INK,
                 fg="white", anchor="w").pack(fill="x")
        canvas = tk.Canvas(self, bg="white", highlightthickness=0)
        scroll = ttk.Scrollbar(self, command=canvas.yview)
        scroll.pack(side="right", fill="y")
        canvas.pack(fill="both", expand=True)
        canvas.configure(yscrollcommand=scroll.set)
        self.body = tk.Frame(canvas, bg="white", padx=26, pady=16)
        window = canvas.create_window(0, 0, anchor="nw", window=self.body)
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        self.body.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        self.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-int(e.delta/120), "units"))

    def label(self, text, size=11, color=INK, bold=False):
        widget = tk.Label(self.body, text=text, bg="white", fg=color, anchor="w",
                          justify="left", wraplength=540, font=("Segoe UI", size, "bold" if bold else "normal"))
        widget.pack(fill="x", pady=5)
        widget.bind("<Configure>", lambda e: widget.configure(wraplength=max(100, e.width-8)))
        return widget

    def row(self):
        bar = tk.Frame(self.body, bg="white")
        bar.pack(fill="x", pady=5)
        return bar

    def actions(self, *pairs):
        bar = self.row()
        for label, fn in pairs:
            ttk.Button(bar, text=label, command=fn).pack(side="left", padx=(0, 7))

    def field(self, label, value, choices=None):
        row = self.row()
        tk.Label(row, text=label, width=20, anchor="w", bg="white", fg=MUTED,
                 font=("Segoe UI", 10)).pack(side="left")
        if choices:
            widget = ttk.Combobox(row, values=choices, state="readonly")
            widget.set(value)
        else:
            widget = ttk.Entry(row)
            widget.insert(0, value)
        widget.pack(side="left", fill="x", expand=True)
        return widget

    def home(self):
        self.page("Flashcards" if self.cards else "Interactive quizzes", False)
        decks = [d for d in self.db.list_study(self.nb) if (d.kind == "card") == self.cards]
        items = [item for d in decks for item in d.items]
        attempts = sum(i.attempts for i in items)
        accuracy = sum(i.hits for i in items) / max(1, attempts)
        due = sum(i.due <= time.time() for i in items)
        self.label(f"{sum(i.streak >= 3 for i in items)} mastered     ·     {due} due or new     ·     "
                   f"{accuracy:.0%} correct across {attempts} attempts", 11, TEAL, True)
        self.actions(("Create new", self.setup),
                     ("Switch to quizzes" if self.cards else "Switch to flashcards", self.switch))
        self.label("Saved in this notebook", 14, INK, True)
        if not decks:
            self.label("Choose Create new to study from your indexed sources.", color=MUTED)
        for d in decks:
            self.label(f"{d.title}   ·   {d.level}   ·   {len(d.items)} items", 12, INK, True)
            self.label(f"{d.mode}   /   {len(d.results)} of {len(d.order)} answered   /   "
                       f"{len(d.history)} completed sessions", 10, MUTED)
            self.actions(("Resume" if d.current else "Results", lambda x=d: self.play(x)),
                         ("Review due", lambda x=d: self.due(x)),
                         ("Export", lambda x=d: self.export(x)),
                         ("Delete", lambda x=d: self.delete(x)))

    def switch(self):
        self.cards = not self.cards
        self.home()

    def delete(self, d):
        if messagebox.askyesno("Delete study set", "Delete this set and its progress?", parent=self):
            self.db.delete_study(self.nb, d.id)
            self.home()

    def export(self, d):
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv",
                    filetypes=[("CSV", "*.csv"), ("Anki text import", "*.tsv")])
        if path:
            try:
                d.export(path)
            except OSError as exc:
                messagebox.showerror("Export failed", str(exc), parent=self)

    def setup(self):
        self.page("New flashcards" if self.cards else "New quiz")
        self.label("Select sources  ·  Ctrl-click to select more than one", 10, MUTED)
        sources = self.db.list_sources(self.nb)
        box = tk.Listbox(self.body, height=4, selectmode="extended", exportselection=False,
                         font=("Segoe UI", 10), selectbackground=TEAL)
        box.pack(fill="x")
        for source in sources:
            box.insert("end", source.title)
        box.selection_set(0, "end")
        topic = self.field("Topic (optional)", "")
        instructions = self.field("AI instructions", "")
        model = self.field("Local model", "Auto", ["Auto", "Source only"])
        names = Queue()

        def discover():
            try:
                names.put(list(installed()))
            except Exception:
                names.put([])

        def poll():
            if model.winfo_exists():
                if names.empty():
                    self.after(150, poll)
                else:
                    model.configure(values=["Auto", "Source only", *names.get()])

        Thread(target=discover, daemon=True).start()
        poll()
        count = self.field("Items (1–100)", "10")
        level = self.field("Difficulty", "Adaptive", ["Adaptive", *LEVELS])
        if not self.cards:
            formats = {label: key for key, label in QUIZ_TYPES.items()}
            question_type = self.field("Question type", QUIZ_TYPES["choice"], list(formats))
            self.label("1 mark per question. Matching requires every pair to be correct.", 10, TEAL, True)
            mode = self.field("Feedback", "Practice", ["Practice", "Exam"])
            minutes = self.field("Minutes (0 = off)", "0")
        self.label("Auto uses an installed chat model. Source only uses the original text without AI.", 10, MUTED)

        def create():
            try:
                kwargs = dict(topic=topic.get().strip(), instructions=instructions.get(),
                              model=model.get(), count=int(count.get()), level=level.get(),
                              sources=[sources[i].id for i in box.curselection()])
                if not self.cards:
                    kwargs.update(kind=formats[question_type.get()], mode=mode.get(), minutes=int(minutes.get()))
            except ValueError:
                messagebox.showerror("Invalid settings", "Use whole numbers for items and minutes.", parent=self)
                return
            self.generate(kwargs)
        self.actions(("Generate", create))

    def generate(self, kwargs):
        self.page("Preparing study material", False)
        status = self.label("Reading selected sources…", 13, TEAL)
        bar = ttk.Progressbar(self.body, mode="indeterminate")
        bar.pack(fill="x", pady=12)
        bar.start()
        events, stop = Queue(), Event()
        self.cancel = stop

        def worker():
            try:
                events.put(self.service.generate(self.nb, progress=events.put,
                                                 cancelled=stop.is_set, **kwargs))
            except Exception as exc:
                events.put(exc)

        def poll():
            while not events.empty():
                event = events.get()
                if isinstance(event, StudySet):
                    self.play(event)
                    return
                if isinstance(event, Exception):
                    if not stop.is_set():
                        messagebox.showerror("Study generation", str(event), parent=self)
                    self.home()
                    return
                status.configure(text=event)
            self.after(150, poll)

        def cancel():
            stop.set()
            status.configure(text="Stopping after the current local request…")

        self.actions(("Cancel", cancel))
        Thread(target=worker, daemon=True).start()
        poll()


    def restart(self, d, indices=None, shuffle=False):
        if d.current and d.results and not messagebox.askyesno(
                "Restart session", "Replace this attempt? Item progress will be kept.", parent=self):
            return
        d.start(indices, shuffle)
        self.db.save_study(d)
        self.play(d)

    def due(self, d):
        indices = [i for i, item in enumerate(d.items) if item.due <= time.time()]
        if indices:
            self.restart(d, indices)
        else:
            messagebox.showinfo("Review", "Nothing due yet.", parent=self)

    def play(self, d):
        if not d.current:
            self.results(d)
            return
        self.page(d.title)
        item = d.current
        info = self.label(f"{len(d.results)+1} / {len(d.order)}    ·    {QUIZ_TYPES.get(item.kind, item.kind.title())}    ·    "
                          f"{item.origin}    ·    {d.mode}", 11, TEAL, True)
        if d.notice and not d.results:
            self.label(d.notice, 10, MUTED)
        self.label(item.question, 16, INK, True)
        if self.cards:
            self.actions(("Reveal answer", lambda: self.reveal(d)),
                         ("Shuffle", lambda: self.restart(d, shuffle=True)),
                         ("Edit", lambda: self.edit(d)), ("Remove", lambda: self.remove(d)))
            return

        def expire():
            if d.deadline and d.deadline <= time.time():
                while d.current:
                    d.submit([], False)
                self.db.save_study(d)
                self.results(d)
                return True
            return False

        if d.deadline:
            title = info.cget("text")

            def tick():
                if expire():
                    return
                minutes, seconds = divmod(int(d.deadline - time.time()), 60)
                info.configure(text=f"{title}    ·    {minutes}:{seconds:02d}")
                self.clock = self.after(500, tick)
            tick()
            if not d.current:
                return
        if item.kind == "matching":
            self.label("Use each option once.", 10, MUTED)
            numbers = [str(i) for i in range(1, len(item.options) + 1)]
            for number, option in zip(numbers, item.options):
                self.label(f"{number}.  {option}")
            selectors = []
            for term in item.terms:
                self.label(term, 11, INK, True)
                selectors.append(self.field("Matching option", "", numbers))

            def response():
                return [item.options[int(s.get()) - 1] for s in selectors if s.get()]
        elif item.options:
            multi = item.kind == "multiple"
            self.label("Choose two answers" if multi else "Choose one answer", 10, MUTED)
            choice = tk.StringVar(self, "")
            checks = {}
            for i, option in enumerate(item.options):
                if multi:
                    checks[option] = tk.BooleanVar(self)
                    widget = tk.Checkbutton(self.body, variable=checks[option])
                else:
                    widget = tk.Radiobutton(self.body, variable=choice, value=option)
                label = f"{chr(65+i)}.  {option}" if item.kind == "choice" else option
                widget.configure(text=label, bg="white", fg=INK, font=("Segoe UI", 11),
                                 wraplength=500, justify="left", anchor="w")
                widget.pack(fill="x", pady=4)

            def response():
                if multi:
                    return [o for o, v in checks.items() if v.get()]
                return [choice.get()] if choice.get() else []
        else:
            entry = self.field("Your answer", "")
            entry.focus_set()
            self.label("Short responses use exact wording, ignoring case and extra spaces.", 10, MUTED)

            def response():
                return [entry.get().strip()] if entry.get().strip() else []

        def submit():
            if expire():
                return
            values = response()
            if len(values) != len(item.answers):
                messagebox.showinfo("Answer required", "Complete the answer before continuing.", parent=self)
                return
            try:
                passed = d.submit(values)
            except ValueError as exc:
                messagebox.showinfo("Check your answer", str(exc), parent=self)
                return
            self.db.save_study(d)
            if d.mode == "Practice":
                self.page("Correct   +1 mark" if passed else "Incorrect   0 marks")
                self.label(f"Score   {sum(d.results)} / {len(d.results)} answered", 11, TEAL, True)
                self.label(item.question, 14, INK, True)
                self.evidence(item, values)
                self.actions(("Next" if d.current else "Results", lambda: self.play(d)))
            else:
                self.play(d)
        self.actions(("Submit answer", submit))

    def evidence(self, item, response=None):
        if item.kind == "matching":
            for i, (term, answer) in enumerate(zip(item.terms, item.answers)):
                self.label(term, 11, INK, True)
                if response and response[i] != answer:
                    self.label(f"{response[i]}   [Your answer]", 11, "#AC2945")
                self.label(f"{answer}   [Correct]", 11, TEAL)
        elif item.kind in ("choice", "boolean") and response is not None:
            for i, option in enumerate(item.options):
                correct = item.correct([option])
                chosen = option in response
                tag = "   [Correct]" if correct else ""
                if chosen:
                    tag += "   [Your answer]"
                color = TEAL if correct else "#AC2945" if chosen else MUTED
                self.label(f"{chr(65+i)}.  {option}{tag}", 11, color, correct or chosen)
        else:
            if response and item.kind == "blank":
                self.label(f"{response[0]}   [Your answer]", 11, TEAL if item.correct(response) else "#AC2945")
            self.label(item.answer_text(), 14, TEAL, True)
        self.label(item.explanation)
        self.label(item.source, 10, MUTED, True)
        self.label(item.quote, 10, MUTED)

    def reveal(self, d):
        self.page(d.title)
        self.label(d.current.question, 15, INK, True)
        self.evidence(d.current)

        def mark(ok):
            d.submit(["Got it" if ok else "Missed"], ok)
            self.db.save_study(d)
            self.play(d)
        self.actions(("Missed it", lambda: mark(False)), ("Got it", lambda: mark(True)))

    def edit(self, d):
        item = d.current
        question = simpledialog.askstring("Edit card", "Front", initialvalue=item.question, parent=self)
        if question and question.strip():
            answer = simpledialog.askstring("Edit card", "Back", initialvalue=item.answers[0], parent=self)
            if answer and answer.strip():
                item.question, item.answers = question.strip(), [answer.strip()]
                item.origin, item.explanation = "Edited", "Manually edited. Check against the original passage."
                item.streak = item.due = item.attempts = item.hits = 0
                self.db.save_study(d)
                self.play(d)

    def remove(self, d):
        if len(d.items) == 1:
            self.delete(d)
        elif messagebox.askyesno("Remove card", "Delete this card and restart the session?", parent=self):
            d.items.pop(d.order[len(d.results)])
            d.start()
            self.db.save_study(d)
            self.play(d)

    def mistakes(self, d):
        items = []
        for idx in d.missed():
            item = d.items[idx].model_copy(deep=True)
            item.question = item.prompt_text()
            item.answers = [item.answer_text()]
            item.kind, item.options, item.terms = "card", [], []
            item.streak = item.attempts = item.hits = item.due = 0
            items.append(item)
        new = StudySet(notebook_id=self.nb, title="Review · " + d.title, kind="card",
                       items=items, level=d.level)
        new.start()
        self.db.save_study(new)
        self.cards = True
        self.play(new)

    def results(self, d):
        self.page("Session results")
        score = sum(d.results)
        self.label(f"{score / len(d.order):.0%}    ·    {score} of {len(d.order)} correct", 18, TEAL, True)
        if d.kind != "card":
            right, wrong, unanswered = d.marks()
            self.label(f"Marks   {right}/{len(d.order)}     Correct   {right}     Wrong   {wrong}     Unanswered   {unanswered}", 11, INK, True)
        self.actions(("Try all again", lambda: self.restart(d)), ("Export", lambda: self.export(d)))
        if d.missed():
            self.actions(("Retry missed", lambda: self.restart(d, d.missed())),
                         ("Make review cards", lambda: self.mistakes(d)))
        topics = defaultdict(list)
        formats = defaultdict(list)
        passages = {}
        for idx, ok in zip(d.order, d.results):
            item = d.items[idx]
            topics[item.topic].append(ok)
            formats[item.kind].append(ok)
            if not ok:
                passages.setdefault(item.topic, item.source)
        if d.kind != "card":
            for kind, scores in formats.items():
                self.label(f"{QUIZ_TYPES.get(kind, kind.title())}   {sum(scores)}/{len(scores)}"
                           f"   ({sum(scores)/len(scores):.0%})", 11, TEAL)
        for topic, scores in sorted(topics.items(), key=lambda pair: sum(pair[1])/len(pair[1])):
            rate = sum(scores) / len(scores)
            self.label(f"{topic}    ·    {rate:.0%}" + ("    ·    Needs review" if rate < .75 else ""), 11, MUTED)
            if d.kind != "card" and topic in passages:
                self.label(f"Revisit {passages[topic]} and retry the missed questions.", 11, INK, rate < .75)
        for idx, ok, answer in zip(d.order, d.results, d.responses):
            item = d.items[idx]
            self.label(("Correct   ·   " if ok else "Missed   ·   ") + item.question, 12, INK, True)
            if item.kind not in QUIZ_TYPES or not answer:
                self.label("Your response   " + (", ".join(answer) or "Timed out"), 10, MUTED)
            self.evidence(item, answer)
