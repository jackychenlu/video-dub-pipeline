"""保留原片聲音：墊底混音與第二音軌（真的 ffmpeg）"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.video.ffmpeg_muxer import FFmpegMuxer  # noqa: E402

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="需要 ffmpeg")

MUSIC_HZ, DUB_HZ = 300, 2000


def ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-y", "-hide_banner", *map(str, args)], check=True, capture_output=True,
                          encoding="utf-8").stderr


def level(path, freq, start, end, stream=0):
    """某條音軌在一段時間內、freq 附近的平均音量（dB）"""
    out = ffmpeg("-i", path, "-map", f"0:a:{stream}", "-af",
                 f"atrim={start}:{end},bandpass=f={freq}:w=50,bandpass=f={freq}:w=50,volumedetect", "-f", "null", "-")
    return float(out.split("mean_volume:")[1].split("dB")[0])


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         check=True, capture_output=True, encoding="utf-8").stdout
    return json.loads(out)


@pytest.fixture
def media(tmp_path):
    """8 秒影片（全程音樂）；配音只在 2～4 秒有聲音，6 秒處就結束"""
    video, dub, srt = tmp_path / "v.mp4", tmp_path / "dub.wav", tmp_path / "s.srt"
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=8",
           "-f", "lavfi", "-i", f"sine=frequency={MUSIC_HZ}:duration=8", "-ac", "2", "-pix_fmt", "yuv420p", video)
    ffmpeg("-f", "lavfi", "-i", f"sine=frequency={DUB_HZ}:duration=6:sample_rate=24000",
           "-af", "volume='between(t,2,4)':eval=frame", dub)
    srt.write_text("1\n00:00:02,000 --> 00:00:04,000\n嗨\n", encoding="utf-8")
    return {"video_path": video, "audio_path": dub, "subtitle_path": srt, "output_path": tmp_path / "o.mp4"}


@pytest.mark.parametrize("hard", [False, True])
def test_background_is_ducked_under_speech_and_lasts_to_the_end(media, hard):
    assert FFmpegMuxer(hard_subtitles=hard).mux(**media, background_volume=0.5)
    out = media["output_path"]
    alone = level(out, MUSIC_HZ, 0.5, 1.8)
    under_speech = level(out, MUSIC_HZ, 2.6, 3.8)
    after_dub_ended = level(out, MUSIC_HZ, 6.5, 7.8)

    source = level(media["video_path"], MUSIC_HZ, 0.5, 1.8)
    assert alone == pytest.approx(source - 6, abs=1.5)  # 音量 0.5 約等於 -6 dB
    assert alone - under_speech > 5
    assert after_dub_ended == pytest.approx(alone, abs=1.5)
    assert level(out, DUB_HZ, 2.6, 3.8) == pytest.approx(level(media["audio_path"], DUB_HZ, 2.6, 3.8), abs=1.5)
    assert float(probe(out)["format"]["duration"]) == pytest.approx(8, abs=0.3)


def test_dub_longer_than_video_is_not_cut(media):
    ffmpeg("-f", "lavfi", "-i", f"sine=frequency={DUB_HZ}:duration=10:sample_rate=24000", media["audio_path"])
    assert FFmpegMuxer().mux(**media, background_volume=0.3)
    assert level(media["output_path"], DUB_HZ, 9, 9.8) > -40


def test_background_off_by_default(media):
    assert FFmpegMuxer().mux(**media)
    assert level(media["output_path"], MUSIC_HZ, 0.5, 1.8) < -60


@pytest.mark.parametrize("volume", [0.0, 0.3])
def test_original_audio_as_second_track(media, volume):
    assert FFmpegMuxer().mux(**media, keep_original_audio=True, background_volume=volume)
    audio = [s for s in probe(media["output_path"])["streams"] if s["codec_type"] == "audio"]
    assert [s["disposition"]["default"] for s in audio] == [1, 0]
    assert level(media["output_path"], DUB_HZ, 2.6, 3.8, stream=0) > -40
    assert level(media["output_path"], MUSIC_HZ, 2.6, 3.8, stream=1) > -40
