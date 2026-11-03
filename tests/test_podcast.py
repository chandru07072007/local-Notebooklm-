from local_notebook.local.audio_overview import AudioOverviewGenerator
from local_notebook.models import Source


def test_dialogue_generation():
    gen = AudioOverviewGenerator()
    sources = [
        Source(
            id="s1",
            notebook_id="nb1",
            title="Deep Learning Primer",
            source_type="text",
            raw_text="Deep neural networks learn representations through multiple hierarchical layers. Backpropagation calculates the gradients of the loss function with respect to weights."
        )
    ]

    transcript = gen.generate_dialogue_script("Deep Learning Primer", sources)
    assert len(transcript) >= 4
    speakers = [t.speaker for t in transcript]
    assert "Host 1" in speakers
    assert "Host 2" in speakers
    assert any("Deep Learning Primer" in t.text for t in transcript)
