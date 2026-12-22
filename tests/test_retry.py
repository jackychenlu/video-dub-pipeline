"""API 重試與退避（#7）；用假的 HTTP 伺服器，等待時間只記錄、不真的等"""

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import pytest
from aiohttp import web

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.audio.audio_client import AudioApiError, AudioClient  # noqa: E402
from src.retry import RetryPolicy, parse_retry_after  # noqa: E402
from src.translation.translator import TranslationError, Translator  # noqa: E402

OK = {
    "/v1/audio/transcriptions": {"language": "en", "segments": [{"start": 0, "end": 1, "text": "Hi"}]},
    "/v1/chat/completions": {"choices": [{"message": {"content": "[0] Hi|||嗨"}}]},
    "/v1/audio/speech": {},
}
STEPS = ["asr", "translate", "tts"]


@pytest.fixture
def waits(monkeypatch):
    recorded = []

    async def fake_sleep(seconds):
        recorded.append(seconds)
    monkeypatch.setattr("src.retry._sleep", fake_sleep)
    return recorded


@pytest.fixture
async def api(aiohttp_server, tmp_path):
    """依序回應 script 裡的項目：狀態碼、(狀態碼, 標頭) 或 "drop"（中斷連線）；用完後回 200"""
    script, bodies = [], []

    async def handler(request):
        if request.path.endswith("transcriptions"):
            form = await request.post()
            bodies.append(form["file"].file.read())
        else:
            bodies.append(await request.read())
        step = script.pop(0) if script else 200
        if step == "drop":
            request.transport.close()
            return web.Response()
        status, headers = step if isinstance(step, tuple) else (step, {})
        if status != 200:
            return web.Response(status=status, headers=headers, text="nope")
        return web.json_response(OK[request.path])

    app = web.Application()
    app.router.add_post("/{tail:.*}", handler)
    url = str((await aiohttp_server(app)).make_url(""))
    audio_file = tmp_path / "a.mp3"
    audio_file.write_bytes(b"mp3-data")
    clients = []

    async def call(step, policy=RetryPolicy()):
        if step == "translate":
            client = Translator(url, "m", None, tmp_path / "none.yaml", retry=policy)
            clients.append(client)
            return await client.translate("[0] Hi")
        client = AudioClient(url, retry=policy)
        clients.append(client)
        return await (client.transcribe(audio_file) if step == "asr" else client.synthesize("嗨"))

    call.script, call.bodies = script, bodies
    yield call
    for client in clients:
        await client.close()


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("failure", [408, 429, 500, 503, "drop"])
async def test_transient_errors_recover(api, waits, step, failure):
    api.script[:] = [failure, failure]
    assert await api(step)
    assert len(api.bodies) == 3
    assert len(set(api.bodies)) == 1  # 每次重試都送出完整、相同的內容
    assert 0.5 <= waits[0] <= 1.0 and 1.0 <= waits[1] <= 2.0  # 指數退避加抖動


@pytest.mark.parametrize("step, error", [("asr", AudioApiError), ("translate", TranslationError),
                                         ("tts", AudioApiError)])
@pytest.mark.parametrize("status", [400, 401, 413])
async def test_request_errors_are_not_retried(api, waits, step, error, status):
    api.script[:] = [status]
    with pytest.raises(error, match=str(status)):
        await api(step)
    assert len(api.bodies) == 1 and waits == []


async def test_gives_up_with_original_error(api, waits):
    api.script[:] = [503] * 10
    with pytest.raises(AudioApiError, match="503"):
        await api("tts", RetryPolicy(max_retries=2))
    assert len(api.bodies) == 3


async def test_zero_retries_disables_it(api, waits):
    api.script[:] = [503]
    with pytest.raises(AudioApiError):
        await api("tts", RetryPolicy(max_retries=0))
    assert len(api.bodies) == 1


async def test_backoff_never_exceeds_max_wait(api, waits):
    api.script[:] = [503] * 6
    await api("tts", RetryPolicy(max_retries=6, max_wait=3))
    assert len(waits) == 6 and max(waits) <= 3


async def test_retry_after_is_honoured(api, waits):
    api.script[:] = [(429, {"Retry-After": "7"})]
    await api("tts")
    assert waits == [7]


async def test_retry_after_beyond_limit_fails_instead_of_retrying_early(api, waits):
    api.script[:] = [(429, {"Retry-After": "3600"})]
    with pytest.raises(AudioApiError, match="429"):
        await api("tts", RetryPolicy(max_wait=60))
    assert len(api.bodies) == 1 and waits == []


async def test_timeout_is_retried(aiohttp_server):
    calls = []

    async def speech(request):
        calls.append(1)
        if len(calls) == 1:
            await asyncio.sleep(1)
        return web.Response(body=b"RIFF")

    app = web.Application()
    app.router.add_post("/v1/audio/speech", speech)
    server = await aiohttp_server(app)
    client = AudioClient(str(server.make_url("")), timeout_seconds=0.2, retry=RetryPolicy(base_delay=0))
    try:
        assert await client.synthesize("嗨") == b"RIFF"
    finally:
        await client.close()
    assert len(calls) == 2


def test_parse_retry_after():
    assert parse_retry_after(None) is None
    assert parse_retry_after("12") == 12
    assert parse_retry_after("soon") is None
    later = datetime.now(timezone.utc) + timedelta(seconds=30)
    assert 25 <= parse_retry_after(format_datetime(later, usegmt=True)) <= 30
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0
