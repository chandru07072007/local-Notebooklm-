"""Notebook-scoped generation, evidence checks and offline exercises."""
import random
import re

import requests
from pydantic import BaseModel, Field, StrictStr

from local_notebook.local.model_adapter import Generator
from local_notebook.local.revision import QUIZ_TYPES, Item, StudySet, normalize
from local_notebook.local.study_content import main_content

LEVELS = ("Easy", "Medium", "Hard")


class Draft(BaseModel):
    question: StrictStr = Field(min_length=6, max_length=450)
    answers: list[StrictStr]
    options: list[StrictStr] = Field(default_factory=list)
    terms: list[StrictStr] = Field(default_factory=list)
    quote: StrictStr = Field(min_length=10, max_length=650)
    explanation: StrictStr = Field(min_length=3, max_length=650)


def validate(raw, kind, passage):
    draft = Draft.model_validate(raw)
    if draft.quote not in passage:
        draft.quote = draft.quote.strip().strip('"“”')
    if not normalize(draft.question) or not draft.explanation.strip() or not draft.quote.strip() or draft.quote not in passage:
        raise ValueError("Missing source evidence")
    if kind == "matching":
        for side in (draft.terms, draft.answers):
            if len(side) != 2 or len(set(map(normalize, side))) != 2:
                raise ValueError("Two distinct pairs required")
            if any(not normalize(x) or x not in draft.quote or len(x) > 300 for x in side):
                raise ValueError("Pairs must come from the supporting excerpt")
        if any(normalize(t) in normalize(a) for t in draft.terms for a in draft.answers):
            raise ValueError("Description reveals the term")
        draft.options = random.sample(draft.answers, 2)
        return draft
    draft.terms = []
    if len(draft.answers) != 1 or not normalize(draft.answers[0]):
        raise ValueError("Exactly one answer is required")
    if kind == "card":
        draft.options = []
    elif kind == "blank":
        if "____" not in draft.question:
            pattern = r"(?<!\w)" + re.escape(draft.answers[0]) + r"(?!\w)"
            draft.question = re.sub(pattern, "____", draft.quote, flags=re.I)
        if (draft.question.count("____") != 1 or
                normalize(draft.question.replace("____", draft.answers[0])) != normalize(draft.quote)):
            raise ValueError("Missing word must reconstruct the excerpt")
        draft.options = []
    elif kind == "boolean":
        draft.options = ["True", "False"]
        answer = draft.answers[0].strip().title()
        if answer not in draft.options or (answer == "True") != (normalize(draft.question) == normalize(draft.quote)):
            raise ValueError("Statement and source disagree with the key")
        if answer == "False":
            original, changed = normalize(draft.quote).split(), normalize(draft.question).split()
            if (len(original) != len(changed) or sum(a != b for a, b in zip(original, changed)) != 1
                    or normalize(draft.question) in normalize(passage)):
                raise ValueError("Expected one altered term")
        draft.answers = [answer]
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


def matching_questions(text):
    # Pair short source clues with the words omitted from those clues.
    pending = None
    for clue in cloze(text):
        if clue.question.count("____") != 1:
            continue
        if pending is not None:
            first, second = pending.answers[0], clue.answers[0]
            start = text.index(pending.quote)
            end = text.find(clue.quote, start + len(pending.quote))
            if (end >= 0 and end + len(clue.quote) - start <= 650 and normalize(first) != normalize(second)
                    and normalize(first) not in normalize(clue.question)
                    and normalize(second) not in normalize(pending.question)):
                yield Draft(question="Match each source sentence to its missing term.",
                            terms=[pending.question, clue.question], answers=[first, second],
                            options=random.sample([first, second], 2), quote=text[start:end + len(clue.quote)],
                            explanation=f"{pending.quote} {clue.quote}")
                pending = None
                continue
        pending = clue


def offline_questions(pool, kind):
    # Build a vocabulary once, using only the selected body passages.
    words = {}
    if kind in ("choice", "boolean"):
        for _, _, text in pool:
            for word in re.findall(r"\b[^\W\d_]{4,}\b", text):
                words.setdefault(normalize(word), word)
                if len(words) >= 500:
                    break
            if len(words) >= 500:
                break
    make_false = random.choice([True, False])
    for _, chunk, text in pool:
        if kind == "matching":
            for draft in matching_questions(text):
                yield chunk, draft
            continue
        for draft in cloze(text):
            if kind in ("choice", "boolean"):
                answer = draft.answers[0]
                used = set(re.findall(r"\w+", normalize(draft.quote)))
                alternatives = [word for key, word in words.items() if key not in used]
                # Favor similarly shaped terms, especially for sentence subjects.
                random.shuffle(alternatives)
                alternatives.sort(key=lambda word: (word[0].isupper() != answer[0].isupper(),
                                                    abs(len(word) - len(answer))))
            if kind == "choice":
                if len(alternatives) < 3:
                    continue
                draft.question = "Which word completes this source sentence?\n" + draft.question
                draft.options = [answer, *alternatives[:3]]
                draft.explanation = f"Only “{answer}” restores the original wording. The other options change the sentence."
            elif kind == "boolean":
                altered = make_false and bool(alternatives) and draft.question.count("____") == 1
                draft.question = draft.quote
                draft.answers = ["True"]
                draft.explanation = "This statement matches the source word for word."
                if altered:
                    replacement = alternatives[0]
                    if draft.quote.startswith(answer) and answer[0].isupper():
                        replacement = replacement[0].upper() + replacement[1:]
                    draft.question = draft.question.replace(answer, replacement, 1)
                    draft.answers = ["False"]
                    draft.explanation = f"The source says “{answer}”, not “{replacement}”."
                make_false = not make_false
            elif kind == "blank":
                draft.explanation = f"“{draft.answers[0]}” completes the cited sentence."
            if kind != "card":
                try:
                    draft = validate(draft.model_dump(), kind, text)
                except ValueError:
                    continue
            if kind == "boolean":
                draft.question = "Does this match the exact wording of the source?\n" + draft.question
            yield chunk, draft


class StudyService:
    def __init__(self, storage):
        self.storage = storage

    def generate(self, notebook_id, kind="card", count=10, model="Auto", topic="",
                 sources=None, level="Medium", instructions="", mode="Practice",
                 minutes=0, progress=lambda message: None, cancelled=lambda: False):
        if kind in ("mcq", "quiz"):
            kind = "choice"
        if kind != "card" and kind not in QUIZ_TYPES:
            raise ValueError("Use choice for MCQs, boolean, blank, matching, mixed or card.")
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
        totals = {}

        def add(draft, category, chunk, origin):
            key = (normalize(draft.question), tuple(sorted(map(normalize, draft.terms))))
            if key in seen or len(items) >= count:
                return
            seen.add(key)
            totals[category] = totals.get(category, 0) + 1
            location = f"page {chunk.page_number}" if chunk.page_number else f"passage {chunk.chunk_index + 1}"
            items.append(Item(**draft.model_dump(), kind=category, chunk_id=chunk.id,
                              source=f"{titles[chunk.source_id]} · {location}",
                              origin=origin, topic=topic or titles[chunk.source_id]))
            progress(f"Prepared {len(items)} of {count}")

        def candidates(category, target):
            nonlocal generator
            fails = 0
            for step in range(target):
                before = totals.get(category, 0)
                if not generator or before >= target or fails >= 2:
                    break
                _, chunk, text = pool[step % len(pool)]
                origin = generator.name
                for retry in (False, True):
                    if cancelled():
                        raise InterruptedError()
                    batch = 1 if retry else min(generator.batch, target - before)
                    try:
                        drafts = generator.ask(text, category, batch, level, f"{topic} {instructions}", retry)
                        for raw in drafts[:batch]:
                            try:
                                draft = validate(raw, category, text)
                            except ValueError:
                                continue
                            yield draft, chunk, origin
                    except requests.RequestException:
                        generator = None
                        break
                    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
                        continue
                    if totals.get(category, 0) > before:
                        break
                fails = fails + 1 if totals.get(category, 0) == before else 0
            for chunk, draft in offline_questions(pool, category):
                yield draft, chunk, "Source only"

        formats = ["choice", "boolean", "blank", "matching"] if kind == "mixed" else [kind]
        streams = {key: candidates(key, (count + len(formats) - 1 - i) // len(formats))
                   for i, key in enumerate(formats)}
        while streams and len(items) < count:
            for category, stream in list(streams.items()):
                if len(items) >= count:
                    break
                before = len(items)
                for draft, chunk, origin in stream:
                    if cancelled():
                        raise InterruptedError()
                    add(draft, category, chunk, origin)
                    if len(items) > before:
                        break
                else:
                    del streams[category]
                    if kind == "mixed":
                        notice += f"No more {QUIZ_TYPES[category]} questions available. "
        if not items:
            raise ValueError("No valid items. Try a longer passage or a different local model.")
        offline = sum(i.origin == "Source only" for i in items)
        if offline:
            notice += f"{offline} source-only items. "
        if len(items) < count:
            notice += f"Only {len(items)} distinct items available."
        title = topic or QUIZ_TYPES.get(kind, "Flashcards")
        deck = StudySet(notebook_id=notebook_id, title=title, kind=kind, items=items,
                        level=level, mode=mode, minutes=minutes, notice=notice)
        deck.start()
        if cancelled():
            raise InterruptedError()
        self.storage.save_study(deck)
        return deck
