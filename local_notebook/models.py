"""Pydantic data models for Local & Google NotebookLM entities."""
from datetime import datetime
from typing import List, Optional, Literal
from pydantic import BaseModel, Field


class Notebook(BaseModel):
    id: str
    title: str
    description: Optional[str] = ""
    backend: Literal["local", "google"] = "local"
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    source_count: int = 0


class Source(BaseModel):
    id: str
    notebook_id: str
    title: str
    source_type: Literal["text", "markdown", "pdf", "url", "youtube"]
    path_or_url: Optional[str] = None
    raw_text: str = ""
    char_count: int = 0
    created_at: datetime = Field(default_factory=datetime.utcnow)


class Chunk(BaseModel):
    id: str
    source_id: str
    notebook_id: str
    chunk_index: int
    text: str
    start_char: int = 0
    end_char: int = 0
    page_number: Optional[int] = None


class Citation(BaseModel):
    number: int
    source_id: str
    source_title: str
    snippet: str
    page_number: Optional[int] = None


class Answer(BaseModel):
    content: str
    citations: List[Citation] = Field(default_factory=list)
    backend: Literal["local", "google"] = "local"
    notebook_id: str


class ChatTurn(BaseModel):
    """Single message in a multi-turn notebook conversation."""
    role: Literal["user", "assistant"]
    content: str


class PodcastTurn(BaseModel):
    speaker: Literal["Host 1", "Host 2"]
    text: str


class Podcast(BaseModel):
    notebook_id: str
    title: str
    transcript: List[PodcastTurn] = Field(default_factory=list)
    audio_path: Optional[str] = None
    duration_seconds: Optional[float] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
