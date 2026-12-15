"""Tests for programmatic motion-graphics video composer and MP4 export."""
import importlib.util
import sys
import tempfile
from pathlib import Path

import pytest

PROMO_SCRIPT = Path(__file__).resolve().parent.parent / "promo" / "render_launch_video.py"
pytestmark = pytest.mark.skipif(not PROMO_SCRIPT.exists(), reason="promo/ folder is gitignored")


def _load_renderer():
    spec = importlib.util.spec_from_file_location("render_launch_video", str(PROMO_SCRIPT))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["render_launch_video"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_compose_all_7_scenes_16x9_and_9x16():
    mod = _load_renderer()
    sample_times = [1.5, 6.0, 11.5, 16.0, 18.0, 22.0, 26.5, 30.5]

    widescreen = mod.LaunchVideoComposer(width=1920, height=1080)
    for t in sample_times:
        img = widescreen.render_frame(t)
        assert img.size == (1920, 1080)

    vertical = mod.LaunchVideoComposer(width=1080, height=1920)
    for t in sample_times:
        img = vertical.render_frame(t)
        assert img.size == (1080, 1920)


def test_render_short_mp4_via_ffmpeg():
    mod = _load_renderer()
    with tempfile.TemporaryDirectory() as tmpdir:
        out_mp4 = Path(tmpdir) / "smoke.mp4"
        res = mod.render_mp4(out_mp4, width=640, height=360, fps=10, duration_sec=0.8)
        assert res.exists()
        assert res.stat().st_size > 5000
