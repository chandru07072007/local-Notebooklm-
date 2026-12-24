"""Notebook-scoped generation, evidence checks and offline exercises."""
import random
import re

import requests
from pydantic import BaseModel, Field, StrictStr

from local_notebook.local.model_adapter import Generator
from local_notebook.local.revision import Item, StudySet, normalize
from local_notebook.local.study_content import main_content

LEVELS = ("Easy", "Medium", "Hard")


class Draft(BaseModel):
    question: StrictStr = Field(min_length=6, max_length=450)
    answers: list[StrictStr]
    options: list[StrictStr] = Field(default_factory=list)
    quote: StrictStr = Field(min_length=10, max_length=650)
    explanation: StrictStr = Field(min_length=3, max_length=650)


def validate(raw, kind, passage):
    draft = Draft.model_validate(raw)
    if not normalize(draft.question) or not draft.explanation.strip() or not draft.quote.strip() or draft.quote not in passage:
        raise ValueError("Missing source evidence")
    if len(draft.answers) != 1 or not normalize(draft.answers[0]):
        raise ValueError("Exactly one answer is required")
    if kind == "card":
        draft.options = []
    elif kind == "choice":
        options = [normalize(o) for o in draft.options]
        answer = normalize(draft.answers[0])
        if len(options) != 4 or len(set(options)) != 4 or "" in options or answer not in options:
            raise ValueError("Four distinct choices are required")
        if re.search(
                r"\b(?:header|footer|page number|copyright|running head)\b", draft.question, re.I):
            raise ValueError("Question about document layout")
        if not re.search(r"(?<!\w)" + re.escape(answer) + r"(?!\w)", normalize(draft.quote)):
            raise ValueError("The answer must occur in the supporting excerpt")
        if any(len(o) > 300 or re.match(r"^[A-D][.)]\s+", o, re.I) for o in draft.options):
            raise ValueError("Invalid or pre-labelled options")
        draft.answers = [draft.options[options.index(answer)]]
        random.shuffle(draft.options)
    else:
        raise ValueError("Unsupported study type")
    return draft


def passages(chunks, topic, limit):
    terms = set(re.findall(r"\w+", topic.casefold()))
    ranked = []
    for chunk in main_content(chunks):
        for start in range(0, len(chunk.text), limit):
            text = chunk.text[start:start + limit].strip()
            score = len(terms.intersection(re.findall(r"\w+", text.casefold())))
            if len(text) >= 20 and (not terms or score):
                ranked.append((score, chunk, text))
    # Interleave equally relevant sources so a long first file cannot monopolize a set.
    offsets = {}
    def priority(entry):
        score, chunk, _ = entry
        key = (score, chunk.source_id)
        offset = offsets.get(key, 0)
        offsets[key] = offset + 1
        return -score, offset
    return sorted(ranked, key=priority)


def cloze(text):
    for sentence in re.split(r"(?<=[.!?。])\s+|\n+", text):
        if not 20 <= len(sentence) <= 400:
            continue
        words = re.findall(r"\b\w{4,}\b", sentence)
        if words and len(max(words, key=len)) <= 100:
            answer = max(words, key=len)
            prompt = re.sub(r"\b" + re.escape(answer) + r"\b", "____", sentence, flags=re.I)
            if len(prompt.strip("_ .")) >= 8:
                yield Draft(question=prompt, answers=[answer], quote=sentence,
                            explanation="Complete the original sentence from your source.")


def offline_questions(pool, kind):
    # Build a vocabulary once, using only the selected body passages.
    words = {}
    if kind == "choice":
        for _, _, text in pool:
            for word in re.findall(r"\b[^\W\d_]{4,}\b", text):
                words.setdefault(normalize(word), word)
                if len(words) >= 500:
                    break
            if len(words) >= 500:
                break
    for _, chunk, text in pool:
        for draft in cloze(text):
            if kind == "choice":
                answer = draft.answers[0]
                alternatives = [word for key, word in words.items() if key != normalize(answer)]
                if len(alternatives) < 3:
                    continue
                draft.question = "Which word completes this source sentence?\n" + draft.question
                draft.options = [answer, *random.sample(alternatives, 3)]
                draft.explanation = "The cited sentence gives the exact wording."
                try:
                    draft = validate(draft.model_dump(), kind, text)
                except ValueError:
                    continue
            yield chunk, draft


class StudyService:
    def __init__(self, storage):
        self.storage = storage

    def generate(self, notebook_id, kind="card", count=10, model="Auto", topic="",
                 sources=None, level="Medium", instructions="", mode="Practice",
                 minutes=0, progress=lambda message: None, cancelled=lambda: False):
        if kind in ("mcq", "quiz", "mixed"):
            kind = "choice"
        if kind not in ("choice", "card"):
            raise ValueError("Use choice for single-answer MCQs or card for flashcards.")
        if not 1 <= count <= 100:
            raise ValueError("Choose a valid type and 1–100 items.")
        if level not in (*LEVELS, "Adaptive") or mode not in ("Practice", "Exam") or not 0 <= minutes <= 180:
            raise ValueError("Invalid difficulty, mode or timer.")
        titles = {s.id: s.title for s in self.storage.list_sources(notebook_id)}
        if sources is not None and not set(sources) <= titles.keys():
            raise ValueError("Unknown source for this notebook.")
        chunks = [c for c in self.storage.get_chunks_for_notebook(notebook_id)
                  if sources is None or c.source_id in sources]
        if level == "Adaptive":
            ids = {c.id for c in chunks}
            past = [i for d in self.storage.list_study(notebook_id) for i in d.items
                    if i.chunk_id in ids and (not topic or topic == i.topic)]
            accuracy = sum(i.hits for i in past) / max(1, sum(i.attempts for i in past))
            level = "Hard" if accuracy >= .85 else "Medium" if accuracy >= .55 else "Easy"
        generator = None
        notice = ""
        if model != "Source only":
            progress("Checking local models…")
            try:
                generator = Generator(model)
            except (ValueError, KeyError, requests.RequestException) as exc:
                notice = f"Local model unavailable ({exc}). "
        pool = passages(chunks, topic, min(2400, generator.context // 2) if generator else 1800)
        if not pool:
            raise ValueError("No matching indexed passages. Check your sources or topic.")
        items, seen = [], set()

        def add(draft, category, chunk, origin):
            key = normalize(draft.question)
            if key in seen or len(items) >= count:
                return
            seen.add(key)
            location = f"page {chunk.page_number}" if chunk.page_number else f"passage {chunk.chunk_index + 1}"
            items.append(Item(**draft.model_dump(), kind=category, chunk_id=chunk.id,
                              source=f"{titles[chunk.source_id]} · {location}",
                              origin=origin, topic=topic or titles[chunk.source_id]))
            progress(f"Prepared {len(items)} of {count}")

        fails = 0
        for step in range(count):
            if not generator or len(items) >= count or fails >= 2:
                break
            _, chunk, text = pool[step % len(pool)]
            before = len(items)
            for retry in (False, True):
                if cancelled():
                    raise InterruptedError()
                batch = 1 if retry else min(generator.batch, count - before)
                try:
                    drafts = generator.ask(text, kind, batch, level,
                                           f"{topic} {instructions}", retry)
                    for raw in drafts[:batch]:
                        try:
                            add(validate(raw, kind, text), kind, chunk, generator.name)
                        except ValueError:
                            continue
                except requests.RequestException:
                    generator = None
                    break
                except (ValueError, KeyError, TypeError, IndexError, AttributeError):
                    continue
                if len(items) > before:
                    break
            fails = fails + 1 if len(items) == before else 0

        generated = len(items)
        if len(items) < count:
            for chunk, draft in offline_questions(pool, kind):
                if cancelled():
                    raise InterruptedError()
                add(draft, kind, chunk, "Source only")
                if len(items) >= count:
                    break
        if not items and kind == "choice":
            raise ValueError("No valid MCQs. Select a longer passage with enough distinct terms for four options.")
        if not items:
            raise ValueError("No valid items. Try a longer passage or a different local model.")
        if generated < len(items):
            label = "flashcards" if kind == "card" else "MCQs"
            notice += f"{len(items)-generated} source-only {label}. "
        if len(items) < count:
            notice += f"Only {len(items)} distinct items available."
        title = topic or ("Flashcards" if kind == "card" else "MCQ quiz")
        deck = StudySet(notebook_id=notebook_id, title=title, kind=kind, items=items,
                        level=level, mode=mode, minutes=minutes, notice=notice)
        deck.start()
        if cancelled():
            raise InterruptedError()
        self.storage.save_study(deck)
        return deck
