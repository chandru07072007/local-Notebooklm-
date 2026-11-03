"""Dual-Host Audio Overview / Podcast Generator using multi-speaker neural TTS."""
import os
import re
import asyncio
from pathlib import Path
from typing import List, Optional
import edge_tts
from local_notebook.models import Podcast, PodcastTurn, Source
from local_notebook.config import AUDIO_DIR, VOICE_HOST_1, VOICE_HOST_2


class AudioOverviewGenerator:
    def __init__(self, audio_dir: Optional[Path] = None):
        self.audio_dir = audio_dir or AUDIO_DIR
        self.audio_dir.mkdir(parents=True, exist_ok=True)

    def generate_dialogue_script(
        self,
        notebook_title: str,
        sources: List[Source]
    ) -> List[PodcastTurn]:
        """Generates a lively, informative two-host podcast script from notebook sources."""
        # Aggregate source text highlights
        source_texts = [s.raw_text[:1200] for s in sources if s.raw_text]
        combined_text = "\n\n".join(source_texts)

        turns: List[PodcastTurn] = []

        if not combined_text:
            turns.append(PodcastTurn(
                speaker="Host 1",
                text=f"Welcome to today's deep dive into {notebook_title}!"
            ))
            turns.append(PodcastTurn(
                speaker="Host 2",
                text="We don't have many sources loaded up yet, but we're excited to explore more once you add your documents!"
            ))
            return turns

        # Generate conversational turns
        turns.append(PodcastTurn(
            speaker="Host 1",
            text=f"Welcome back everyone! Today, we're doing a comprehensive deep dive into {notebook_title}."
        ))
        turns.append(PodcastTurn(
            speaker="Host 2",
            text="Yeah, and honestly, the materials and notes here are pretty fascinating. Where do you want to kick things off?"
        ))

        # Extract major sentences/ideas from the sources
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", combined_text) if len(s.strip()) > 30]
        
        idx = 0
        step = max(1, len(sentences) // 4)
        selected_points = [sentences[i] for i in range(0, min(len(sentences), step * 4), step)]

        if selected_points:
            turns.append(PodcastTurn(
                speaker="Host 1",
                text=f"Well, let's start with the core foundation. The material highlights that {selected_points[0]}"
            ))
            if len(selected_points) > 1:
                turns.append(PodcastTurn(
                    speaker="Host 2",
                    text=f"Right, that really stands out. And that directly connects to what the sources say next: {selected_points[1]}"
                ))
            if len(selected_points) > 2:
                turns.append(PodcastTurn(
                    speaker="Host 1",
                    text=f"Exactly! Another crucial piece here is that {selected_points[2]}"
                ))
            if len(selected_points) > 3:
                turns.append(PodcastTurn(
                    speaker="Host 2",
                    text=f"Which brings the whole picture together. It shows how {selected_points[3]}"
                ))

        turns.append(PodcastTurn(
            speaker="Host 1",
            text="That's a powerful summary of what these sources reveal. It really changes how you look at the problem."
        ))
        turns.append(PodcastTurn(
            speaker="Host 2",
            text="Totally agree. That wraps up this episode of our Audio Overview. Thanks for listening, and keep exploring!"
        ))

        return turns

    async def render_audio(
        self,
        podcast: Podcast,
        output_filename: Optional[str] = None
    ) -> Path:
        """Renders speech for both hosts using Edge-TTS and stitches into an MP3 file."""
        filename = output_filename or f"podcast_{podcast.notebook_id}_{os.urandom(3).hex()}.mp3"
        output_path = self.audio_dir / filename

        temp_audio_files: List[Path] = []

        try:
            for i, turn in enumerate(podcast.transcript):
                voice = VOICE_HOST_1 if turn.speaker == "Host 1" else VOICE_HOST_2
                temp_file = self.audio_dir / f"temp_{podcast.notebook_id}_{i}.mp3"
                communicate = edge_tts.Communicate(turn.text, voice)
                await communicate.save(str(temp_file))
                temp_audio_files.append(temp_file)

            # Concatenate MP3 files
            with open(output_path, "wb") as outfile:
                for temp_file in temp_audio_files:
                    if temp_file.exists():
                        with open(temp_file, "rb") as infile:
                            outfile.write(infile.read())

            return output_path
        finally:
            # Clean up temporary individual turn files
            for temp_file in temp_audio_files:
                if temp_file.exists():
                    try:
                        temp_file.unlink()
                    except Exception:
                        pass

    def create_podcast_sync(
        self,
        notebook_id: str,
        notebook_title: str,
        sources: List[Source],
        output_path: Optional[str] = None
    ) -> Podcast:
        """Synchronous wrapper to create script and render audio."""
        transcript = self.generate_dialogue_script(notebook_title, sources)
        podcast = Podcast(
            notebook_id=notebook_id,
            title=f"Audio Overview: {notebook_title}",
            transcript=transcript
        )

        try:
            rendered_path = asyncio.run(self.render_audio(podcast, output_path))
            podcast.audio_path = str(rendered_path)
        except Exception as e:
            # If audio rendering encounters network/environment issues, preserve script
            podcast.audio_path = None

        return podcast
