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


class RetrievalDecision(BaseModel):
    """Credit assignment for one eligible local answer."""
    answer_id: str
    category: Literal["factual", "explanatory", "comparison", "summary"]
    strategy: Literal["default", "semantic", "balanced", "keyword"]


class Answer(BaseModel):
    learning: Optional[RetrievalDecision] = None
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
    id: Optional[str] = None
    notebook_id: str
    title: str
    transcript: List[PodcastTurn] = Field(default_factory=list)
    audio_path: Optional[str] = None
    duration_seconds: Optional[float] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


class DiagramNode(BaseModel):
    """Single node inside an auto-generated slide flowchart or timeline."""
    id: str
    label: str
    icon: str = "layers"
    note: str = ""


class DiagramEdge(BaseModel):
    """Directed connection between two diagram nodes."""
    source: str
    target: str
    label: str = ""


class SlideDiagram(BaseModel):
    """Structured flowchart or process diagram attached to a slide."""
    kind: Literal["none", "flowchart", "timeline", "comparison"] = "none"
    title: str = ""
    nodes: List[DiagramNode] = Field(default_factory=list)
    edges: List[DiagramEdge] = Field(default_factory=list)


class StoryboardAngle(BaseModel):
    """LLM-generated and critiqued narrative angle for slide storyboarding."""
    id: str
    title: str
    audience: str = ""
    hook: str
    arc: List[str] = Field(default_factory=list)
    strength: str = ""
    risk: str = ""
    recommended: bool = False


class SlideItem(BaseModel):
    """Single presentation slide generated from notebook sources."""
    index: int
    layout: Literal["title", "agenda", "content", "comparison", "diagram", "stat", "takeaways"] = "content"
    title: str
    subtitle: str = ""
    bullets: List[str] = Field(default_factory=list)
    key_stat: str = ""
    icon: str = "spark"
    diagram: Optional[SlideDiagram] = None
    speaker_notes: str = ""
    citations: List[str] = Field(default_factory=list)


class SlideDeck(BaseModel):
    """Collection of generated presentation slides grounded in a notebook."""
    id: str = ""
    notebook_id: str
    title: str
    topic: str = ""
    theme_id: str = "midnight_plum"
    brand_label: str = "LOCAL NOTEBOOK"
    angle_title: str = ""
    slides: List[SlideItem] = Field(default_factory=list)
    html_path: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


class StudioNote(BaseModel):
    """Generated Markdown artifact (Study Guide, Executive Briefing, FAQ) saved per notebook."""
    id: str = ""
    notebook_id: str
    kind: Literal["study_guide", "briefing", "faq"]
    title: str
    content_markdown: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class ResearchStep(BaseModel):
    """Single investigative hop executed by the Deep Research Agent."""
    index: int
    sub_question: str
    query_used: str
    chunk_ids: List[str] = Field(default_factory=list)
    findings: str = ""
    gap_detected: str = ""


class ResearchReport(BaseModel):
    """Persistent multi-hop Deep Research dossier with verified citations and gap tracking."""
    id: str = ""
    notebook_id: str
    topic: str
    depth: Literal["quick", "standard", "deep"] = "standard"
    executive_summary: str
    report_markdown: str
    steps: List[ResearchStep] = Field(default_factory=list)
    citations: List[Citation] = Field(default_factory=list)
    gaps: List[str] = Field(default_factory=list)
    web_sources_added: int = 0
    created_at: datetime = Field(default_factory=datetime.utcnow)
