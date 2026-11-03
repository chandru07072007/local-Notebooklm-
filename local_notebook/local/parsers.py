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
    def __init__(self):
        super().__init__()
        self.reset()
        self.fed = []
        self._ignore = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "header", "footer", "nav"):
            self._ignore = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "header", "footer", "nav"):
            self._ignore = False

    def handle_data(self, d):
        if not self._ignore:
            self.fed.append(d)

    def get_text(self) -> str:
        raw = " ".join(self.fed)
        # Normalize whitespace
        return re.sub(r"\s+", " ", raw).strip()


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
    def chunk_document(
        source_id: str,
        notebook_id: str,
        pages_or_sections: List[Tuple[str, Optional[int]]],
        chunk_size: int = 600,
        chunk_overlap: int = 100
    ) -> List[Chunk]:
        """Splits document content into chunks with character boundaries and page metadata."""
        chunks: List[Chunk] = []
        chunk_index = 0

        for text, page_num in pages_or_sections:
            if not text.strip():
                continue

            # Split into paragraphs or sliding window
            paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
            current_chunk = ""
            current_start = 0

            for p in paragraphs:
                if len(current_chunk) + len(p) + 1 <= chunk_size:
                    if current_chunk:
                        current_chunk += "\n\n" + p
                    else:
                        current_chunk = p
                else:
                    if current_chunk:
                        chunk_id = str(uuid.uuid4())[:8]
                        chunks.append(Chunk(
                            id=chunk_id,
                            source_id=source_id,
                            notebook_id=notebook_id,
                            chunk_index=chunk_index,
                            text=current_chunk,
                            start_char=current_start,
                            end_char=current_start + len(current_chunk),
                            page_number=page_num
                        ))
                        chunk_index += 1
                        current_start += len(current_chunk)
                    
                    # If paragraph itself is longer than chunk_size, slice it
                    if len(p) > chunk_size:
                        for i in range(0, len(p), chunk_size - chunk_overlap):
                            slice_text = p[i:i + chunk_size]
                            chunk_id = str(uuid.uuid4())[:8]
                            chunks.append(Chunk(
                                id=chunk_id,
                                source_id=source_id,
                                notebook_id=notebook_id,
                                chunk_index=chunk_index,
                                text=slice_text,
                                start_char=current_start + i,
                                end_char=current_start + i + len(slice_text),
                                page_number=page_num
                            ))
                            chunk_index += 1
                        current_chunk = ""
                    else:
                        current_chunk = p

            if current_chunk:
                chunk_id = str(uuid.uuid4())[:8]
                chunks.append(Chunk(
                    id=chunk_id,
                    source_id=source_id,
                    notebook_id=notebook_id,
                    chunk_index=chunk_index,
                    text=current_chunk,
                    start_char=current_start,
                    end_char=current_start + len(current_chunk),
                    page_number=page_num
                ))
                chunk_index += 1

        return chunks
