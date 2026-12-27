"""Persistent study sessions and deterministic scoring."""
import csv
import random
import time
import uuid
from pathlib import Path

from pydantic import BaseModel, Field

QUIZ_TYPES = {"choice": "Multiple Choice", "boolean": "True / False",
              "blank": "Fill in the Blank", "matching": "Matching", "mixed": "Mixed Quiz"}


def normalize(text):
    return " ".join(text.casefold().split()).rstrip(".")


class Item(BaseModel):
    kind: str
    question: str
    answers: list[str]
    options: list[str] = Field(default_factory=list)
    terms: list[str] = Field(default_factory=list)
    explanation: str
    quote: str
    source: str
    chunk_id: str
    topic: str
    origin: str
    streak: int = 0
    due: float = 0
    attempts: int = 0
    hits: int = 0

    def prompt_text(self):
        parts = [self.question, *self.terms]
        if self.options:
            parts.append("(" + " / ".join(self.options) + ")")
        return " ".join(parts)

    def answer_text(self):
        if self.terms:
            return " | ".join(f"{term} → {answer}" for term, answer in zip(self.terms, self.answers))
        return " / ".join(self.answers)

    def correct(self, response):
        if self.kind == "matching":
            return response == self.answers
        if self.kind in ("choice", "boolean"):
            return (len(response) == len(self.answers) == 1 and response[0] in self.options
                    and normalize(response[0]) == normalize(self.answers[0]))
        return {normalize(x) for x in response} == {normalize(x) for x in self.answers}

    def grade(self, passed):
        self.attempts += 1
        self.hits += int(passed)
        self.streak = self.streak + 1 if passed else 0
        self.due = time.time() + (600, 86400, 259200, 604800, 1209600, 2592000)[min(5, self.streak)]


class StudySet(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    notebook_id: str
    title: str
    kind: str
    items: list[Item]
    level: str = "Medium"
    mode: str = "Practice"
    minutes: int = 0
    deadline: float = 0
    order: list[int] = Field(default_factory=list)
    results: list[bool] = Field(default_factory=list)
    responses: list[list[str]] = Field(default_factory=list)
    history: list[tuple[int, int]] = Field(default_factory=list)
    notice: str = ""

    def start(self, indices=None, shuffle=False):
        self.order = list(range(len(self.items))) if indices is None else list(indices)
        if shuffle:
            random.shuffle(self.order)
        self.results, self.responses = [], []
        self.deadline = time.time() + self.minutes * 60 if self.minutes else 0

    @property
    def current(self):
        if len(self.results) < len(self.order):
            return self.items[self.order[len(self.results)]]

    def submit(self, response, rating=None):
        item = self.current
        if item is None:
            raise ValueError("Session finished")
        if item.kind != "card":
            if self.deadline and time.time() >= self.deadline:
                response = []
            elif item.kind in ("choice", "boolean") and (len(response) != 1 or response[0] not in item.options):
                raise ValueError("Select exactly one listed option.")
            elif item.kind == "matching" and sorted(response) != sorted(item.options):
                raise ValueError("Use each match exactly once.")
            elif item.kind == "blank" and (len(response) != 1 or not response[0].strip()):
                raise ValueError("Enter one answer.")
            passed = item.correct(response)
        else:
            passed = item.correct(response) if rating is None else rating
        item.grade(passed)
        self.results.append(passed)
        self.responses.append(response)
        if not self.current:
            self.history.append((sum(self.results), len(self.order)))
        return passed

    def marks(self):
        correct = sum(self.results)
        unanswered = len(self.order) - sum(bool(r) for r in self.responses)
        return correct, len(self.order) - correct - unanswered, unanswered

    def missed(self):
        return [i for i, ok in zip(self.order, self.results) if not ok]

    def export(self, path):
        anki = Path(path).suffix.lower() == ".tsv"
        with open(path, "w", encoding="utf-8", newline="") as out:
            writer = csv.writer(out, delimiter="\t" if anki else ",")
            if not anki:
                writer.writerow(["Question", "Answer", "Source", "Evidence"])
            for item in self.items:
                fields = [item.prompt_text(), item.answer_text(), item.source, item.quote]
                if anki:
                    fields = [fields[0], " | ".join(fields[1:])]
                clean = [" ".join(x.split()) for x in fields]
                writer.writerow(["'" + x if x.startswith(("=", "+", "-", "@")) else x for x in clean])
