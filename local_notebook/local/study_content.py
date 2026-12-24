"""Remove page furniture from study input without changing indexed source data."""
from collections import defaultdict
import re

# Limit repeated-line detection to page margins, separately for each source.
NOISE = re.compile(
    r"^(?:[-–—\s]*(?:(?:page|pg\.?|p\.)\s*)?\d+(?:\s*(?:of|/)\s*\d+)?[-–—\s]*"
    r"|(?:header|footer|running head)\s*[:|–—-].*|#{1,6}\s+.*"
    r"|(?:copyright\b|©|all rights reserved\b|printed (?:by|on)\b|downloaded from\b|"
    r"confidential\b|https?://|www\.).*|[-=_*]{3,})$", re.I)
EDGE = re.compile(r"^(?:chapter|unit|section|lesson|module|appendix)\s+[\w.:-]+.{0,90}$", re.I)


def margin_key(line):
    return re.sub(r"\d+", "#", " ".join(line.casefold().split()))


def main_content(chunks):
    pages = defaultdict(list)
    for chunk in chunks:
        pages[chunk.source_id, chunk.page_number].append(chunk)
    repeats = defaultdict(set)
    margins = defaultdict(set)
    for (source, page), group in pages.items():
        lines = [(c.id, i, line.strip()) for c in group
                 for i, line in enumerate(c.text.splitlines()) if line.strip()]
        for cid, i, line in lines[:2] + lines[-2:]:
            if len(line) > 140 or line.endswith((".", "?", "!", "。")):
                continue
            key = source, margin_key(line)
            repeats[key].add(page)
            margins[cid, i].add(key)
    for chunk in chunks:
        lines = chunk.text.splitlines(keepends=True)
        for i, line in enumerate(lines):
            value = line.strip()
            keys = margins.get((chunk.id, i), ())
            if (NOISE.fullmatch(value) or any(len(repeats[k]) >= 2 for k in keys)
                    or (keys and (EDGE.fullmatch(value) or
                                  (value.isupper() and len(value.split()) <= 10)))):
                # Split at removed lines so a quote never spans an omitted header.
                lines[i] = None
        start = 0
        for i, line in enumerate([*lines, None]):
            if line is None:
                text = "".join(lines[start:i]).strip()
                if text:
                    yield chunk.model_copy(update={"text": text})
                start = i + 1
