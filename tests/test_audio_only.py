"""只有聲音的檔案：輸出配音與字幕，不合成影片也不上傳（#6）"""

import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from src.config import settings  # noqa: E402
from src.db import models  # noqa: E402
from src.pipeline import VideoDubPipeline  # noqa: E402

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="需要 ffmpeg"
)

COVER = ["-f", "lavfi", "-i", "color=c=red:size=64x64:duration=0.04:rate=25"]


@pytest.fixture
async def pipeline(tmp_path, monkeypatch):
    """真的 ffmpeg 與管線，只把 API 和上傳換成假的"""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    monkeypatch.setattr(models, "_engine", engine)
    monkeypatch.setattr(models, "_SessionFactory", None)
    models.init_db()
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path / "cache"))
    p = VideoDubPipeline()

    async def transcribe(path, language=None):
        return {"language": "en", "segments": [{"start": 0.0, "end": 2.0, "text": "hello"}]}

    async def translate_segments(segments, target_lang, batch_size):
        return [{**s, "target_text": "哈囉", "bilingual_text": f"{s['text']}\n哈囉"} for s in segments]

    async def synthesize(text, voice=None, speed=1.0):
        buf = io.BytesIO()
        sf.write(buf, np.full(24000, 0.5, np.float32), 24000, format="WAV")
        return buf.getvalue()

    class Uploader:
        uploaded = []

        async def upload(self, path, **kwargs):
            self.uploaded.append(path)
            return {"url": "https://example.com/v"}

    p.audio.transcribe, p.audio.synthesize = transcribe, synthesize
    p.translator.translate_segments = translate_segments
    p.uploaders["youtube"] = Uploader()
    yield p
    await p.close()
    engine.dispose()


def make(path, *args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=duration=3", *args, str(path)], check=True)
    return path


@pytest.mark.parametrize("name, args", [
    ("talk.mp3", []),
    ("talk.m4a", []),
    ("talk.wav", []),
    ("cover.mp3", [*COVER, "-map", "0", "-map", "1", "-c:v", "png", "-frames:v", "1", "-disposition:v", "attached_pic"]),
])
async def test_audio_file_gets_dub_and_subtitles_only(pipeline, tmp_path, name, args):
    out = tmp_path / "out"
    out.mkdir()
    source = make(tmp_path / name, *args)
    result = await pipeline.process_video(source, out)

    assert result["success"], result
    assert result["output_video"] is None and result["uploads"] == {}
    assert pipeline.uploaders["youtube"].uploaded == []
    stem = source.stem
    assert sorted(p.name for p in out.iterdir()) == [f"{stem}.dub.wav", f"{stem}.zh-TW.ass", f"{stem}.zh-TW.srt"]
    assert sf.info(str(out / f"{stem}.dub.wav")).duration == pytest.approx(1.0)
    assert "哈囉" in (out / f"{stem}.zh-TW.srt").read_text(encoding="utf-8")
    with models.get_session() as s:
        assert s.query(models.Task).one().status == models.TaskStatus.COMPLETED


async def test_video_is_still_muxed_and_uploaded(pipeline, tmp_path):
    source = make(tmp_path / "v.mp4", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=3")
    result = await pipeline.process_video(source, tmp_path)
    assert result["success"], result
    assert Path(result["output_video"]).is_file()
    assert pipeline.uploaders["youtube"].uploaded == [Path(result["output_video"])]
