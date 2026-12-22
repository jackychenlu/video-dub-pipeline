"""配音與字幕對齊（#8）"""

import io
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from aiohttp import web

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from src.config import settings  # noqa: E402
from src.db import models  # noqa: E402
from src.pipeline import DUB_SAMPLE_RATE, VideoDubPipeline  # noqa: E402

SECONDS_PER_CHAR = 0.1

needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="需要 ffmpeg"
)


def tone(freq: float, seconds: float) -> bytes:
    t = np.arange(int(round(seconds * DUB_SAMPLE_RATE))) / DUB_SAMPLE_RATE
    buf = io.BytesIO()
    sf.write(buf, (0.5 * np.sin(2 * np.pi * freq * t)).astype(np.float32), DUB_SAMPLE_RATE, format="WAV")
    return buf.getvalue()


def make_segments(lengths, slot=2.0):
    """每段字幕 slot 秒、首尾相接；lengths 是各段語音在原語速下的秒數"""
    return [
        {"start": i * slot, "end": (i + 1) * slot, "text": f"s{i}",
         "target_text": "字" * round(length / SECONDS_PER_CHAR)}
        for i, length in enumerate(lengths)
    ]


@pytest.fixture
async def dub(tmp_path):
    """用假的 synthesize（長度與 speed 成反比）跑 _synthesize_dub"""
    pipeline = VideoDubPipeline()

    async def run(lengths, slot=2.0, honours_speed=True, **kwargs):
        run.speeds = []

        async def synthesize(text, voice=None, speed=1.0):
            run.speeds.append(speed)
            return tone(440, len(text) * SECONDS_PER_CHAR / (speed if honours_speed else 1.0))
        pipeline.audio.synthesize = synthesize
        out = tmp_path / "dub.wav"
        stats = await pipeline._synthesize_dub(make_segments(lengths, slot), out, **kwargs)
        run.duration = sf.info(str(out)).duration
        return stats
    yield run
    await pipeline.close()


async def test_segments_that_fit_are_not_resynthesized(dub):
    stats = await dub([1.8, 2.0, 1.5])
    assert dub.speeds == [1.0] * 3
    assert stats == {"resynthesized": 0, "max_drift": 0.0, "final_drift": 0.0}


async def test_long_segments_do_not_accumulate_drift(dub):
    # 每段都比字幕長 30%；修正前最後一段會慢 29 × 0.6 = 17.4 秒
    stats = await dub([2.6] * 30)
    assert stats["resynthesized"] == 30
    assert stats["max_drift"] <= 0.05
    assert dub.duration == pytest.approx(60, abs=0.1)


async def test_small_overruns_below_threshold_stay_bounded(dub):
    # 每段只長 5%，單獨看都沒超過 1.1 倍的門檻，但累積起來仍要追回
    stats = await dub([2.1] * 40)
    assert stats["max_drift"] <= 0.2
    assert 0 < stats["resynthesized"] < 40


async def test_drift_beyond_max_speed_is_recovered_in_gaps(dub):
    # 第一段要 2.5 倍速才放得下，上限 1.5 倍；延遲由後面較短的段落吸收
    stats = await dub([5.0, 1.0, 1.0, 1.0])
    assert max(dub.speeds) == settings.tts_max_speed
    assert stats["max_drift"] > 1.0
    assert stats["final_drift"] == 0.0


async def test_last_segment_may_use_the_rest_of_the_video(dub):
    assert (await dub([1.0, 4.0], video_duration=10.0))["resynthesized"] == 0
    assert (await dub([1.0, 4.0]))["resynthesized"] == 1


async def test_provider_that_ignores_speed_is_given_up_after_three_tries(dub, caplog):
    stats = await dub([2.6] * 10, honours_speed=False)
    assert stats["resynthesized"] == 3 and len(dub.speeds) == 13
    assert "沒有依 speed" in caplog.text and "最多比字幕慢" in caplog.text


async def test_max_speed_one_disables_it(dub, monkeypatch):
    monkeypatch.setattr(settings, "tts_max_speed", 1.0)
    stats = await dub([2.6] * 5)
    assert stats["resynthesized"] == 0 and dub.speeds == [1.0] * 5
    assert stats["final_drift"] == pytest.approx(2.4, abs=0.01)


# ===========================
# 端到端：合成影片 → 假 API → 量成品音軌裡每段語音的開始時間
# ===========================

SEGMENTS = 20
SLOT = 2.0


def segment_freq(i: int) -> float:
    return 400.0 + 100.0 * i


async def fake_api(aiohttp_server):
    async def transcribe(request):
        await request.post()
        return web.json_response({"language": "en", "segments": [
            {"start": i * SLOT, "end": (i + 1) * SLOT, "text": f"line {i}"} for i in range(SEGMENTS)]})

    async def chat(request):
        prompt = (await request.json())["messages"][1]["content"]
        lines = re.findall(r"^\[(\d+)\] (line (\d+))$", prompt, re.M)
        return web.json_response({"choices": [{"message": {"content": "\n".join(
            f"[{n}] {src}|||譯文 {i}" for n, src, i in lines)}}]})

    async def speech(request):
        body = await request.json()
        i = int(body["input"].split()[-1])
        return web.Response(body=tone(segment_freq(i), 1.3 * SLOT / body["speed"]))  # 比字幕長 30%

    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.router.add_post("/v1/audio/transcriptions", transcribe)
    app.router.add_post("/v1/chat/completions", chat)
    app.router.add_post("/v1/audio/speech", speech)
    return await aiohttp_server(app)


def measure_onsets(video: Path, tmp_path: Path) -> list:
    """每段語音是不同音高；回傳成品音軌裡各音高第一次出現的秒數"""
    wav = tmp_path / "measured.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-map", "0:a:0", "-ac", "1",
                    "-ar", str(DUB_SAMPLE_RATE), str(wav)], check=True)
    data, sr = sf.read(str(wav))
    hop = sr // 50  # 20 毫秒
    frames = data[:len(data) // hop * hop].reshape(-1, hop) * np.hanning(hop)
    spectrum = np.abs(np.fft.rfft(frames, n=sr // 10, axis=1))  # 每格 10 Hz
    loud = spectrum.max(axis=1) > spectrum.max() * 0.3
    pitch = spectrum.argmax(axis=1) * 10.0
    return [float(np.flatnonzero(loud & (np.abs(pitch - segment_freq(i)) < 40))[0]) * hop / sr
            for i in range(SEGMENTS)]


@needs_ffmpeg
async def test_end_to_end_dub_stays_in_sync(aiohttp_server, tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    monkeypatch.setattr(models, "_engine", engine)
    monkeypatch.setattr(models, "_SessionFactory", None)
    models.init_db()

    source = tmp_path / "talk.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size=160x120:rate=10:duration={SEGMENTS * SLOT}",
         "-f", "lavfi", "-i", f"sine=frequency=200:duration={SEGMENTS * SLOT}", "-shortest", str(source)], check=True)

    server = await fake_api(aiohttp_server)
    monkeypatch.setattr(settings, "api_base_url", str(server.make_url("")))
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path / "cache"))
    pipeline = VideoDubPipeline()
    try:
        result = await pipeline.process_video(source, tmp_path)
    finally:
        await pipeline.close()
        engine.dispose()
    assert result["success"], result

    onsets = measure_onsets(Path(result["output_video"]), tmp_path)
    drifts = [onset - i * SLOT for i, onset in enumerate(onsets)]
    print("各段語音比字幕慢（秒）:", [round(d, 2) for d in drifts])
    assert max(map(abs, drifts)) < 0.2
