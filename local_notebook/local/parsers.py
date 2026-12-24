"""Source parsers for PDF, Markdown, Plain Text, and Web URLs."""
import os
import re
import uuid
from html.parser import HTMLParser
from pathlib import Path
from typing import List, Tuple, Optional
import requests
import pypdf
from local_notebook.models import Chunk


class HTMLTextExtractor(HTMLParser):
    _BLOCK_TAGS = frozenset({
        "p", "div", "section", "article", "blockquote",
        "li", "br", "h1", "h2", "h3", "h4", "h5", "h6",
    })
    _IGNORE_TAGS = frozenset({"head", "script", "style", "noscript", "header", "footer", "nav"})

    def __init__(self):
        super().__init__()
        self.reset()
        self.fed = []
        self._ignore = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._IGNORE_TAGS:
            self._ignore += 1
        elif not self._ignore and tag in self._BLOCK_TAGS:
            self.fed.append("\n\n")

    def handle_endtag(self, tag):
        if tag in self._IGNORE_TAGS:
            self._ignore = max(0, self._ignore - 1)
        elif not self._ignore and tag in self._BLOCK_TAGS:
            self.fed.append("\n\n")

    def handle_data(self, d):
        if not self._ignore:
            self.fed.append(d)

    def get_text(self) -> str:
        raw = "".join(self.fed)
        paragraphs = [
            re.sub(r"[ \t\r\f\v]+", " ", part).strip()
            for part in re.split(r"\n{2,}", raw)
        ]
        return "\n\n".join(p for p in paragraphs if p)


class DocumentParser:
    @staticmethod
    def parse_file(file_path: Path) -> Tuple[str, str, List[Tuple[str, Optional[int]]]]:
        """Parses a local file and returns (title, raw_text, [(page_or_section_text, page_number)])."""
        suffix = file_path.suffix.lower()
        title = file_path.stem.replace("_", " ").title()

        if suffix == ".pdf":
            reader = pypdf.PdfReader(str(file_path))
            pages = []
            full_text_parts = []
            for i, page in enumerate(reader.pages):
                page_text = page.extract_text() or ""
                pages.append((page_text, i + 1))
                full_text_parts.append(page_text)
            return title, "\n\n".join(full_text_parts), pages

        elif suffix in (".txt", ".md", ".markdown", ".rst"):
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            return title, content, [(content, 1)]
        else:
            # Fallback to plain text read
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            return title, content, [(content, 1)]

    @staticmethod
    def parse_url(url: str) -> Tuple[str, str, List[Tuple[str, Optional[int]]]]:
        """Downloads and extracts main text from a web URL."""
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LocalNotebook/1.0"}
        response = requests.get(url, headers=headers, timeout=15)
        response.raise_for_status()

        extractor = HTMLTextExtractor()
        extractor.feed(response.text)
        text = extractor.get_text()

        # Extract title from HTML
        title_match = re.search(r"<title>(.*?)</title>", response.text, re.IGNORECASE | re.DOTALL)
        title = title_match.group(1).strip() if title_match else url

        return title, text, [(text, 1)]

    @staticmethod
    def _overlap_tail(text: str, overlap: int) -> str:
        """Returns up to `overlap` trailing characters aligned on a word boundary."""
        if overlap <= 0 or not text:
            return ""
        if len(text) <= overlap:
            return text
        tail = text[-overlap:]
        first_space = tail.find(" ")
        if 0 < first_space < len(tail) - 1:
            return tail[first_space + 1:].strip()
        return tail.strip()

    @staticmethod
    def chunk_document(
        source_id: str,
        notebook_id: str,
        pages_or_sections: List[Tuple[str, Optional[int]]],
        chunk_size: int = 600,
        chunk_overlap: int = 100
    ) -> List[Chunk]:
        """Splits document content into chunks with character overlap and page metadata."""
        chunks: List[Chunk] = []
        chunk_index = 0
        overlap = max(0, min(chunk_overlap, max(0, chunk_size - 1)))
        step = max(1, chunk_size - overlap)

        def emit_chunk(chunk_text: str, start_char: int, page_num: Optional[int]) -> int:
            nonlocal chunk_index
            end_char = start_char + len(chunk_text)
            chunks.append(Chunk(
                id=str(uuid.uuid4())[:8],
                source_id=source_id,
                notebook_id=notebook_id,
                chunk_index=chunk_index,
                text=chunk_text,
                start_char=start_char,
                end_char=end_char,
                page_number=page_num,
            ))
            chunk_index += 1
            return end_char

        for text, page_num in pages_or_sections:
            if not text.strip():
                continue

            paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
            current_chunk = ""
            current_start = 0

            for p in paragraphs:
                if len(current_chunk) + (2 if current_chunk else 0) + len(p) <= chunk_size:
                    current_chunk = f"{current_chunk}\n\n{p}" if current_chunk else p
                    continue

                if current_chunk:
                    last_end = emit_chunk(current_chunk, current_start, page_num)
                    tail = DocumentParser._overlap_tail(current_chunk, overlap)
                    if tail and len(p) <= chunk_size and len(tail) + 2 + len(p) <= chunk_size:
                        current_chunk = f"{tail}\n\n{p}"
                        current_start = max(0, last_end - len(tail))
                        continue
                    current_start = last_end
                    current_chunk = ""

                if len(p) > chunk_size:
                    base_start = current_start
                    last_slice_end = base_start
                    for i in range(0, len(p), step):
                        slice_text = p[i:i + chunk_size]
                        last_slice_end = emit_chunk(slice_text, base_start + i, page_num)
                        if i + chunk_size >= len(p):
                            break
                    current_start = last_slice_end
                    current_chunk = ""
                else:
                    current_chunk = p

            if current_chunk:
                emit_chunk(current_chunk, current_start, page_num)

        return chunks
