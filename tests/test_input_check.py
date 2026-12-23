"""處理前的輸入檔檢查（#6）"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from src.db import models  # noqa: E402
from src.pipeline import VideoDubPipeline  # noqa: E402
from src.video.ffmpeg_muxer import FFmpegMuxer, InputFileError  # noqa: E402

VIDEO = {"codec_type": "video", "disposition": {"attached_pic": 0}}
COVER = {"codec_type": "video", "disposition": {"attached_pic": 1}}
AUDIO = {"codec_type": "audio"}

BAD_INPUTS = [
    pytest.param({}, "損壞或不完整", id="損壞"),
    pytest.param({"streams": [VIDEO]}, "沒有聲音", id="無音訊"),
]

needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="需要 ffmpeg"
)


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    monkeypatch.setattr(models, "_engine", engine)
    monkeypatch.setattr(models, "_SessionFactory", None)
    models.init_db()
    yield
    engine.dispose()


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "in.mp4"
    path.write_bytes(b"x")
    return path


@pytest.fixture
def probe(monkeypatch):
    """假的 ffprobe 結果"""
    monkeypatch.setattr("src.video.ffmpeg_muxer.shutil.which", lambda name: name)

    def set_info(info):
        monkeypatch.setattr(FFmpegMuxer, "get_video_info", lambda self, path: info)
    return set_info


async def _run(path, tmp_path):
    """跑一次管線；ASR 換成記錄呼叫次數的假函式，呼叫到就中止"""
    pipeline = VideoDubPipeline()
    asr_calls = []

    async def transcribe(audio_path, language=None):
        asr_calls.append(audio_path)
        raise RuntimeError("已走到 ASR")

    pipeline.audio.transcribe = transcribe
    try:
        result = await pipeline.process_video(path, tmp_path)
    finally:
        await pipeline.close()
    with models.get_session() as s:
        task = s.query(models.Task).one()
    return result, task, asr_calls


@pytest.mark.parametrize("info, message", BAD_INPUTS)
async def test_bad_input_fails_before_asr(probe, video, tmp_path, info, message):
    probe(info)
    result, task, asr_calls = await _run(video, tmp_path)
    assert asr_calls == []
    assert not result["success"] and message in result["error"]
    assert task.status == models.TaskStatus.FAILED and message in task.message


@pytest.mark.parametrize("streams", [
    pytest.param([VIDEO, AUDIO], id="正常"),
    pytest.param([AUDIO], id="純音訊"),
])
async def test_usable_input_reaches_asr(probe, video, tmp_path, monkeypatch, streams):
    probe({"streams": streams})
    monkeypatch.setattr(FFmpegMuxer, "extract_audio", lambda self, src, dst: True)
    monkeypatch.setattr(FFmpegMuxer, "check_extracted_audio", lambda self, src, audio: None)
    result, _, asr_calls = await _run(video, tmp_path)
    assert len(asr_calls) == 1
    assert result["error"] == "已走到 ASR"


def test_embedded_cover_is_not_video():
    assert FFmpegMuxer.has_video({"streams": [VIDEO, AUDIO]})
    assert not FFmpegMuxer.has_video({"streams": [AUDIO]})
    assert not FFmpegMuxer.has_video({"streams": [AUDIO, COVER]})


def test_missing_file(tmp_path):
    with pytest.raises(InputFileError, match="找不到輸入檔"):
        FFmpegMuxer().check_input(tmp_path / "nope.mp4")


def test_missing_ffprobe_is_not_reported_as_broken_file(video, monkeypatch):
    monkeypatch.setattr("src.video.ffmpeg_muxer.shutil.which", lambda name: None)
    with pytest.raises(RuntimeError, match="找不到 ffprobe"):
        FFmpegMuxer().check_input(video)


@needs_ffmpeg
async def test_half_downloaded_file_with_header_first_stops_before_asr(tmp_path):
    """moov 在檔頭的 mp4 只下載一半：ffprobe 看起來正常，仍要在 ASR 前擋下"""
    whole, half = tmp_path / "whole.mp4", tmp_path / "half.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=10",
                    "-f", "lavfi", "-i", "sine=duration=10", "-movflags", "+faststart", str(whole)], check=True)
    data = whole.read_bytes()
    half.write_bytes(data[:len(data) // 2])

    FFmpegMuxer().check_input(half)  # 只看串流資訊時看不出問題
    result, _, asr_calls = await _run(half, tmp_path)
    assert asr_calls == [] and "損壞或不完整" in result["error"]


@needs_ffmpeg
async def test_whole_file_is_not_mistaken_for_truncated(tmp_path):
    for name in ("a.mp4", "a.mkv", "a.webm", "a.avi", "a.flv"):
        path = tmp_path / name
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=3",
                        "-f", "lavfi", "-i", "sine=duration=3", str(path)], check=True)
        muxer, audio = FFmpegMuxer(), tmp_path / f"{name}.mp3"
        assert muxer.extract_audio(path, audio)
        muxer.check_extracted_audio(path, audio)


@needs_ffmpeg
def test_audio_tracks_of_different_length_are_not_mistaken_for_truncated(tmp_path):
    """第一軌 6 秒、第二軌 3 秒且標為預設；ffmpeg 會自動選第二軌"""
    path, audio = tmp_path / "two.mp4", tmp_path / "two.mp3"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=6",
                    "-f", "lavfi", "-i", "sine=duration=6", "-f", "lavfi", "-i", "anullsrc=cl=stereo:d=3",
                    "-map", "0", "-map", "1", "-map", "2",
                    "-disposition:a:0", "0", "-disposition:a:1", "default", str(path)], check=True)
    muxer = FFmpegMuxer()
    assert muxer.extract_audio(path, audio) and muxer.get_duration(audio) < 4
    muxer.check_extracted_audio(path, audio)


@needs_ffmpeg
async def test_real_files(tmp_path):
    """用 ffmpeg 產生真的檔案，不靠假的 ffprobe 結果"""
    video_src = ["-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=2"]
    audio_src = ["-f", "lavfi", "-i", "sine=frequency=440:duration=2"]

    def make(name, *args):
        path = tmp_path / name
        subprocess.run(["ffmpeg", "-y", "-v", "error", *args, str(path)], check=True)
        return path

    normal = make("normal.mp4", *video_src, *audio_src)
    silent = make("silent.mp4", *video_src)
    audio_only = make("audio.mp4", *audio_src)
    # 沒下載完的 mp4：moov 在檔尾，截斷後讀不到
    truncated = tmp_path / "truncated.mp4"
    data = normal.read_bytes()
    truncated.write_bytes(data[:len(data) // 2])

    muxer = FFmpegMuxer()
    assert len(muxer.check_input(normal)["streams"]) == 2
    assert not muxer.has_video(muxer.check_input(audio_only))
    for path, message in ((silent, "沒有聲音"), (truncated, "損壞或不完整")):
        with pytest.raises(InputFileError, match=message):
            muxer.check_input(path)
