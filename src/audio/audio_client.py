#!/usr/bin/env python3
"""
語音客戶端（OpenAI 相容 API）

- ASR：POST /v1/audio/transcriptions（multipart，verbose_json 取得逐段時間軸）
- TTS：POST /v1/audio/speech（JSON，回傳音訊位元組）
"""

import logging
from pathlib import Path
from typing import Any, Dict, Optional

import aiohttp

from src.retry import ApiStatusError, RetryPolicy, call_with_retry, parse_retry_after

logger = logging.getLogger(__name__)


class AudioApiError(ApiStatusError):
    """語音 API 回應非 200"""


class AudioClient:
    def __init__(
        self,
        base_url: str = "https://api.openai.com",
        api_key: Optional[str] = None,
        asr_model: str = "whisper-1",
        tts_model: str = "tts-1",
        tts_voice: str = "alloy",
        timeout_seconds: int = 600,
        retry: RetryPolicy = RetryPolicy(),
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.asr_model = asr_model
        self.tts_model = tts_model
        self.tts_voice = tts_voice
        self.retry = retry
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._session: Optional[aiohttp.ClientSession] = None

    def _headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def transcribe(self, audio_path: Path, language: Optional[str] = None) -> Dict[str, Any]:
        """語音轉文字，回傳 {"language": str, "segments": [{"start", "end", "text"}]}"""
        data = await call_with_retry(
            "ASR", lambda: self._post_transcription(audio_path, language), self.retry)

        segments = [
            {"start": float(s["start"]), "end": float(s["end"]), "text": s.get("text", "").strip()}
            for s in data.get("segments", [])
        ]
        if not segments and data.get("text"):
            # 沒有逐段時間軸時退回整段文字，時間軸用 duration
            segments = [{"start": 0.0, "end": float(data.get("duration", 0.0)), "text": data["text"].strip()}]
        return {"language": data.get("language", language or "auto"), "segments": segments}

    async def _post_transcription(self, audio_path: Path, language: Optional[str]) -> Dict[str, Any]:
        # 表單送出後不能重複使用，每次重試都要重建並重新開檔
        session = await self._get_session()
        form = aiohttp.FormData()
        form.add_field("model", self.asr_model)
        form.add_field("response_format", "verbose_json")
        form.add_field("timestamp_granularities[]", "segment")
        if language:
            form.add_field("language", language)

        with open(audio_path, "rb") as f:
            form.add_field("file", f, filename=Path(audio_path).name)
            async with session.post(
                f"{self.base_url}/v1/audio/transcriptions", data=form, headers=self._headers()
            ) as resp:
                await self._raise_for_status(resp, "ASR")
                return await resp.json()

    @staticmethod
    async def _raise_for_status(resp: aiohttp.ClientResponse, step: str):
        if resp.status != 200:
            raise AudioApiError(f"{step} 失敗 ({resp.status}): {await resp.text()}",
                                resp.status, parse_retry_after(resp.headers.get("Retry-After")))

    async def synthesize(self, text: str, voice: Optional[str] = None, speed: float = 1.0) -> bytes:
        """文字轉語音，回傳 WAV 位元組"""
        payload = {
            "model": self.tts_model,
            "input": text,
            "voice": voice or self.tts_voice,
            "response_format": "wav",
            "speed": speed,
        }

        async def request() -> bytes:
            session = await self._get_session()
            async with session.post(
                f"{self.base_url}/v1/audio/speech", json=payload, headers=self._headers()
            ) as resp:
                await self._raise_for_status(resp, "TTS")
                return await resp.read()

        return await call_with_retry("TTS", request, self.retry)


if __name__ == "__main__":
    import argparse
    import asyncio
    import json

    from src.config import settings

    parser = argparse.ArgumentParser(description="語音端點測試（OpenAI 相容 API）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_asr = sub.add_parser("asr", help="轉錄音訊檔")
    p_asr.add_argument("audio")
    p_asr.add_argument("--language")
    p_tts = sub.add_parser("tts", help="合成語音")
    p_tts.add_argument("text")
    p_tts.add_argument("--out", default="tts_test.wav")
    args = parser.parse_args()

    async def run():
        client = AudioClient(
            settings.api_base_url, settings.api_key,
            settings.asr_model, settings.tts_model, settings.tts_voice,
            retry=RetryPolicy(settings.api_max_retries, settings.api_retry_max_wait),
        )
        try:
            if args.cmd == "asr":
                result = await client.transcribe(Path(args.audio), args.language)
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                Path(args.out).write_bytes(await client.synthesize(args.text))
                print(f"已寫入 {args.out}")
        finally:
            await client.close()

    asyncio.run(run())
