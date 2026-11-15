#!/usr/bin/env python3
"""
Video Dub Pipeline - 單元測試（不需要 nexora-core 在跑；HTTP 用假伺服器）
"""

import io
import os
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from aiohttp import web

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.db import models  # noqa: E402
from src.db.models import (  # noqa: E402
    TaskStatus, add_upload_record, create_task, find_successful_upload, get_session,
    init_db, update_task_status,
)
from src.nexora.audio_client import NexoraAudioClient, NexoraError  # noqa: E402
from src.pipeline import (  # noqa: E402
    format_ass_time, format_srt_time, place_on_timeline, resample, write_ass, write_srt,
)
from src.translation.nexora_translator import (  # noqa: E402
    NexoraTranslator, TranslationError, load_glossary, parse_translation,
)
from src.video.ffmpeg_muxer import FFmpegMuxer  # noqa: E402

ROOT = Path(__file__).parent.parent


@pytest.fixture(autouse=True)
def fresh_db():
    models._engine = None
    models._SessionFactory = None
    from sqlalchemy.pool import StaticPool
    from sqlalchemy import create_engine
    models._engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    init_db()
    yield
    models._engine.dispose()
    models._engine = None
    models._SessionFactory = None


# ===========================
# 翻譯
# ===========================

class TestGlossary:
    def test_repo_glossary_loads_sorted(self):
        text = load_glossary(ROOT / "config" / "glossary.yaml")
        lines = text.splitlines()
        assert len(lines) == 40
        assert lines[0].startswith("- RAG → RAG")

    def test_missing_file(self, tmp_path):
        assert load_glossary(tmp_path / "nope.yaml") == "（無術語表）"

    def test_disabled_and_limit(self, tmp_path):
        p = tmp_path / "g.yaml"
        p.write_text(
            "- {source: A, target: 甲, priority: 1}\n"
            "- {source: B, target: 乙, priority: 9}\n"
            "- {source: C, target: 丙, priority: 5, enabled: false}\n",
            encoding="utf-8",
        )
        assert load_glossary(p, limit=1) == "- B → 乙 [en-zh]"


class TestParseTranslation:
    SEGMENTS = [
        {"start": 0, "end": 1, "text": "Hello."},
        {"start": 1, "end": 2, "text": "World."},
        {"start": 2, "end": 3, "text": "Bye."},
    ]

    def test_matches_by_index_not_line_order(self):
        out = parse_translation("[1] World.|||世界。\n說明文字\n[0] Hello.|||你好。", self.SEGMENTS)
        assert [s["target_text"] for s in out] == ["你好。", "世界。", ""]
        assert out[0]["bilingual_text"] == "Hello.\n你好。"
        assert out[2]["bilingual_text"] == "Bye."
        assert out[0]["start"] == 0

    def test_line_without_separator_uses_whole_body(self):
        out = parse_translation("[0] 你好", self.SEGMENTS[:1])
        assert out[0]["target_text"] == "你好"


async def _fake_server(aiohttp_server, routes):
    app = web.Application()
    for method, path, handler in routes:
        app.router.add_route(method, path, handler)
    return await aiohttp_server(app)


class TestNexoraTranslator:
    async def test_sends_auth_and_parses(self, aiohttp_server, tmp_path):
        seen = {}

        async def chat(request):
            seen["auth"] = request.headers.get("Authorization")
            seen["body"] = await request.json()
            return web.json_response({"choices": [{"message": {"content": "[0] Hi|||嗨"}}]})

        server = await _fake_server(aiohttp_server, [("POST", "/v1/chat/completions", chat)])
        t = NexoraTranslator(str(server.make_url("")), "smart", "k-123", tmp_path / "none.yaml")
        try:
            out = await t.translate_segments([{"start": 0, "end": 1, "text": "Hi"}])
        finally:
            await t.close()
        assert out[0]["target_text"] == "嗨"
        assert seen["auth"] == "Bearer k-123"
        assert seen["body"]["model"] == "smart"
        assert "[0] Hi" in seen["body"]["messages"][1]["content"]

    async def test_error_raises_instead_of_writing_placeholder(self, aiohttp_server, tmp_path):
        async def chat(request):
            return web.Response(status=502, text="upstream down")

        server = await _fake_server(aiohttp_server, [("POST", "/v1/chat/completions", chat)])
        t = NexoraTranslator(str(server.make_url("")), "smart", None, tmp_path / "none.yaml")
        try:
            with pytest.raises(TranslationError, match="502"):
                await t.translate("[0] Hi")
        finally:
            await t.close()


# ===========================
# nexora-core 語音
# ===========================

class TestNexoraAudioClient:
    async def test_transcribe_verbose_json(self, aiohttp_server, tmp_path):
        seen = {}

        async def transcribe(request):
            form = await request.post()
            seen["model"] = form["model"]
            seen["format"] = form["response_format"]
            seen["file"] = form["file"].filename
            return web.json_response({
                "language": "english",
                "segments": [{"id": 0, "start": 0.0, "end": 1.5, "text": " Hello "}],
            })

        server = await _fake_server(aiohttp_server, [("POST", "/v1/audio/transcriptions", transcribe)])
        audio = tmp_path / "a.mp3"
        audio.write_bytes(b"fake")
        c = NexoraAudioClient(str(server.make_url("")), asr_model="whisper-large-v3")
        try:
            result = await c.transcribe(audio)
        finally:
            await c.close()
        assert result == {"language": "english", "segments": [{"start": 0.0, "end": 1.5, "text": "Hello"}]}
        assert seen == {"model": "whisper-large-v3", "format": "verbose_json", "file": "a.mp3"}

    async def test_transcribe_text_only_fallback(self, aiohttp_server, tmp_path):
        async def transcribe(request):
            await request.post()
            return web.json_response({"text": "整段", "duration": 4.0})

        server = await _fake_server(aiohttp_server, [("POST", "/v1/audio/transcriptions", transcribe)])
        audio = tmp_path / "a.mp3"
        audio.write_bytes(b"fake")
        c = NexoraAudioClient(str(server.make_url("")))
        try:
            result = await c.transcribe(audio)
        finally:
            await c.close()
        assert result["segments"] == [{"start": 0.0, "end": 4.0, "text": "整段"}]

    async def test_synthesize_and_error(self, aiohttp_server):
        async def speech(request):
            body = await request.json()
            if body["input"] == "bad":
                return web.Response(status=404, text="no such route")
            assert body["response_format"] == "wav" and body["voice"] == "v1"
            return web.Response(body=b"RIFFdata")

        server = await _fake_server(aiohttp_server, [("POST", "/v1/audio/speech", speech)])
        c = NexoraAudioClient(str(server.make_url("")), tts_voice="v1")
        try:
            assert await c.synthesize("嗨") == b"RIFFdata"
            with pytest.raises(NexoraError, match="404"):
                await c.synthesize("bad")
        finally:
            await c.close()


# ===========================
# 字幕與配音
# ===========================

class TestSubtitles:
    def test_time_formats_round_without_overflow(self):
        assert format_srt_time(3661.9996) == "01:01:02,000"
        assert format_srt_time(1.5) == "00:00:01,500"
        assert format_ass_time(59.999) == "0:01:00.00"
        assert format_ass_time(3725.25) == "1:02:05.25"

    def test_write_files(self, tmp_path):
        segs = [{"start": 0, "end": 1.2, "text": "Hi", "bilingual_text": "Hi\n嗨"}]
        write_srt(segs, tmp_path / "a.srt")
        write_ass(segs, tmp_path / "a.ass")
        assert (tmp_path / "a.srt").read_text(encoding="utf-8") == "1\n00:00:00,000 --> 00:00:01,200\nHi\n嗨\n\n"
        assert "Bilingual,,0,0,0,,Hi\\N嗨" in (tmp_path / "a.ass").read_text(encoding="utf-8")


class TestDubAudio:
    def test_place_on_timeline_pads_and_defers(self):
        sr = 10
        out = place_on_timeline([(1.0, np.ones(5, np.float32)), (1.2, np.full(3, 2, np.float32))], sr)
        # 1 秒前補 10 個靜音；第二段原本 1.2s 開始，但第一段到 1.5s 才結束，順延接上
        assert out.tolist() == [0] * 10 + [1] * 5 + [2] * 3

    def test_resample_length(self):
        assert len(resample(np.zeros(16000, np.float32), 16000, 24000)) == 24000
        x = np.arange(4, dtype=np.float32)
        assert resample(x, 8, 8) is x

    def test_wav_roundtrip_matches_pipeline_read(self):
        buf = io.BytesIO()
        sf.write(buf, np.zeros(100, np.float32), 16000, format="WAV")
        data, sr = sf.read(io.BytesIO(buf.getvalue()))
        assert sr == 16000 and len(data) == 100


class TestFFmpegMuxer:
    def test_cmd_build_soft_subs(self):
        cmd = FFmpegMuxer(hard_subtitles=False)._build_cmd(
            Path("in.mp4"), Path("dub.wav"), Path("sub.srt"), Path("out.mp4"),
            keep_original_audio=False, subtitle_lang="zh-TW",
        )
        assert "mov_text" in cmd and "-map" in cmd

    def test_cmd_build_hard_subs(self):
        cmd = " ".join(FFmpegMuxer(hard_subtitles=True)._build_cmd(
            Path("in.mp4"), Path("dub.wav"), Path("sub.ass"), Path("out.mp4"),
            keep_original_audio=False, subtitle_lang="zh-TW",
        ))
        assert "subtitles=" in cmd and "mov_text" not in cmd


# ===========================
# SQLite 狀態
# ===========================

class TestDatabase:
    def test_task_lifecycle(self):
        task = create_task("C:/v/a.mp4", "zh-TW")
        update_task_status(task.id, TaskStatus.PROCESSING, "ASR")
        update_task_status(task.id, TaskStatus.COMPLETED, "完成", {"output_video": "x.mp4"})
        with get_session() as s:
            t = s.get(models.Task, task.id)
            assert t.status == TaskStatus.COMPLETED
            assert t.result == {"output_video": "x.mp4"}
            assert t.started_at is not None and t.completed_at is not None

    def test_successful_upload_is_found_failed_is_not(self):
        t1 = create_task("C:/v/a.mp4", "zh-TW")
        add_upload_record(t1.id, "youtube", status="failed", error="quota")
        assert find_successful_upload("C:/v/a.mp4", "zh-TW", "youtube") is None

        t2 = create_task("C:/v/a.mp4", "zh-TW")
        add_upload_record(t2.id, "youtube", platform_video_id="abc", url="https://youtu.be/abc")
        found = find_successful_upload("C:/v/a.mp4", "zh-TW", "youtube")
        assert found is not None and found.url == "https://youtu.be/abc"

        assert find_successful_upload("C:/v/a.mp4", "en", "youtube") is None
        assert find_successful_upload("C:/v/a.mp4", "zh-TW", "bilibili") is None
