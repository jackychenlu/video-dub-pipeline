"""中途失敗後續跑（#9）"""

import io
import os
import sys
from collections import Counter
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
from src.resume import ResumeCache  # noqa: E402


def wav(seconds=0.5):
    buf = io.BytesIO()
    sf.write(buf, np.zeros(int(24000 * seconds), np.float32), 24000, format="WAV")
    return buf.getvalue()


class Harness:
    """真的管線，但 API 與 ffmpeg 換成記錄呼叫次數的假函式；fail_on 指定要失敗的步驟"""

    def __init__(self, tmp_path):
        self.video = tmp_path / "in.mp4"
        self.video.write_bytes(b"video-1")
        self.out = tmp_path / "out"
        self.out.mkdir()
        self.calls = Counter()
        self.fail_on = None
        self.uploader = None

    def _hit(self, step):
        self.calls[step] += 1
        if self.fail_on == step:
            raise RuntimeError(f"{step} 掛了")

    async def run(self, lang="zh-TW", model="chat-1", review=False, use_review=False, **audio_overrides):
        """回傳 (結果, 這次各步驟的呼叫次數)"""
        self.calls.clear()
        p = VideoDubPipeline(target_lang=lang, model=model)
        for name, value in audio_overrides.items():
            setattr(p.audio, name, value)
        if self.uploader:
            p.uploaders["youtube"] = self.uploader

        async def transcribe(path, language=None):
            self._hit("asr")
            return {"language": "en", "segments": [
                {"start": float(i), "end": i + 1.0, "text": f"line {i}"} for i in range(3)]}

        async def translate_segments(segments, target_lang, batch_size):
            self._hit("translate")
            return [{**s, "target_text": f"{target_lang} {s['text']}", "bilingual_text": s["text"]}
                    for s in segments]

        async def synthesize(text, voice=None, speed=1.0):
            self._hit("tts")
            self._hit(f"tts:{text}")
            return wav()

        def mux(**kwargs):
            self._hit("mux")
            kwargs["output_path"].write_bytes(b"mp4")
            return True

        p.audio.transcribe, p.audio.synthesize = transcribe, synthesize
        p.translator.translate_segments = translate_segments
        p.muxer.mux = mux
        p.muxer.extract_audio = lambda src, dst: True
        p.muxer.check_input = lambda path: {"streams": [{"codec_type": "video"}, {"codec_type": "audio"}]}
        p.muxer.check_extracted_audio = lambda src, audio: None
        p.muxer.get_duration = lambda path: 3.0
        try:
            result = await p.process_video(self.video, self.out, review=review, use_review=use_review)
        finally:
            await p.close()
        return result, {k: self.calls[k] for k in ("asr", "translate", "tts", "mux")}


@pytest.fixture
def harness(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    monkeypatch.setattr(models, "_engine", engine)
    monkeypatch.setattr(models, "_SessionFactory", None)
    models.init_db()
    monkeypatch.setattr(settings, "cache_dir", str(tmp_path / "cache"))
    yield Harness(tmp_path)
    engine.dispose()


def cached_files(harness):
    root = Path(settings.cache_dir)
    return [p for p in root.rglob("*") if p.is_file()] if root.exists() else []


async def test_failure_at_each_step_resumes_after_it(harness):
    harness.fail_on = "translate"
    result, calls = await harness.run()
    assert not result["success"] and calls == {"asr": 1, "translate": 1, "tts": 0, "mux": 0}

    harness.fail_on = "tts:zh-TW line 2"  # 前兩段成功，第三段失敗
    result, calls = await harness.run()
    assert not result["success"] and calls == {"asr": 0, "translate": 1, "tts": 3, "mux": 0}

    harness.fail_on = "mux"
    result, calls = await harness.run()
    assert not result["success"] and calls == {"asr": 0, "translate": 0, "tts": 1, "mux": 1}

    harness.fail_on = None
    result, calls = await harness.run()
    assert result["success"] and calls == {"asr": 0, "translate": 0, "tts": 0, "mux": 1}


async def test_success_clears_cache_and_next_run_starts_over(harness):
    result, _ = await harness.run()
    assert result["success"] and cached_files(harness) == []
    _, calls = await harness.run()
    assert calls == {"asr": 1, "translate": 1, "tts": 3, "mux": 1}


@pytest.fixture
async def failed_at_mux(harness):
    """所有 API 步驟都已完成並保存，只有合成失敗"""
    harness.fail_on = "mux"
    await harness.run()
    harness.fail_on = None
    return harness


async def test_changed_input_file_ignores_old_results(failed_at_mux):
    failed_at_mux.video.write_bytes(b"video-2")
    _, calls = await failed_at_mux.run()
    assert calls == {"asr": 1, "translate": 1, "tts": 3, "mux": 1}


async def test_changed_language_ignores_old_results(failed_at_mux):
    _, calls = await failed_at_mux.run(lang="ja")
    assert calls == {"asr": 1, "translate": 1, "tts": 3, "mux": 1}


@pytest.mark.parametrize("changes, expected", [
    ({"asr_model": "asr-2"}, {"asr": 1, "translate": 0, "tts": 0}),  # 辨識結果相同，後面不必重做
    ({"model": "chat-2"}, {"asr": 0, "translate": 1, "tts": 0}),
    ({"tts_model": "tts-2"}, {"asr": 0, "translate": 0, "tts": 3}),
    ({"tts_voice": "nova"}, {"asr": 0, "translate": 0, "tts": 3}),
    ({"base_url": "http://other"}, {"asr": 1, "translate": 0, "tts": 3}),
])
async def test_changed_model_reruns_only_affected_steps(failed_at_mux, changes, expected):
    _, calls = await failed_at_mux.run(**changes)
    assert calls == {**expected, "mux": 1}


async def test_changed_glossary_reruns_translation(failed_at_mux, tmp_path, monkeypatch):
    glossary = tmp_path / "g.yaml"
    glossary.write_text("- {source: A, target: 甲}\n", encoding="utf-8")
    monkeypatch.setattr("src.pipeline.GLOSSARY_PATH", glossary)
    _, calls = await failed_at_mux.run()
    assert calls["asr"] == 0 and calls["translate"] == 1


async def test_failed_upload_keeps_results_for_retry(harness):
    class Uploader:
        async def upload(self, *args, **kwargs):
            return {"error": "quota"}
    harness.uploader = Uploader()
    await harness.run()
    _, calls = await harness.run()
    assert calls == {"asr": 0, "translate": 0, "tts": 0, "mux": 1}


async def test_upload_timeout_is_a_failure_even_without_message(harness):
    class Uploader:
        async def upload(self, *args, **kwargs):
            raise TimeoutError  # str() 是空字串
    harness.uploader = Uploader()
    for expected_tts in (3, 0):  # 第二次會再試著上傳，且沿用暫存
        result, calls = await harness.run()
        assert result["uploads"]["youtube"] == {"error": "TimeoutError"}
        assert calls["tts"] == expected_tts


async def test_unreadable_tts_response_is_not_saved(harness, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "wav", lambda: b"not audio")
    result, _ = await harness.run()
    assert not result["success"]
    assert not [p for p in cached_files(harness) if p.name.startswith("tts-")]


def test_corrupt_cache_file_is_ignored(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    cache = ResumeCache(tmp_path / "cache", video, "zh-TW")
    cache.save_json("asr", {"m": 1}, [1])
    assert cache.load_json("asr", {"m": 1}) == [1]
    next(cache.dir.iterdir()).write_text("{", encoding="utf-8")
    assert cache.load_json("asr", {"m": 1}) is None


def test_language_cannot_escape_cache_dir(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    assert ResumeCache(tmp_path / "cache", video, "../../x").dir.parent == tmp_path / "cache"
