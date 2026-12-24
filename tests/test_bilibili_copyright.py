"""Bilibili 投稿的自製／轉載設定（#11）；不連 Bilibili"""

import os
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from src import pipeline as pipeline_module  # noqa: E402
from src.config import Settings, settings  # noqa: E402
from src.db import models  # noqa: E402
from src.pipeline import VideoDubPipeline  # noqa: E402
from src.upload.bilibili_uploader import BilibiliUploader  # noqa: E402

SOURCE = "https://example.com/original"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(settings, "bilibili_cookie", "SESSDATA=x; bili_jct=y; DedeUserID=1")
    monkeypatch.setattr(settings, "bilibili_copyright", "original")
    monkeypatch.setattr(settings, "bilibili_source", "")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    monkeypatch.setattr(models, "_engine", engine)
    monkeypatch.setattr(models, "_SessionFactory", None)
    models.init_db()
    yield
    engine.dispose()


@pytest.fixture
def submitted(monkeypatch):
    """把 Bilibili 的網路步驟換掉，只留下最後送出的版權欄位"""
    seen = {}

    async def get_mid(self):
        return 1

    async def preupload(self, path):
        return {"upos_uri": "u", "auth": "a", "endpoint": "e"}

    async def nothing(self, *args):
        return {}

    async def submit(self, info, title, desc, tags, tid, cover, copyright, source, dynamic, no_reprint, sub):
        seen.update(copyright=copyright, source=source, no_reprint=no_reprint)
        return {"bvid": "BV1", "url": "https://www.bilibili.com/video/BV1"}

    monkeypatch.setattr(BilibiliUploader, "_get_mid", get_mid)
    monkeypatch.setattr(BilibiliUploader, "_preupload", preupload)
    monkeypatch.setattr(BilibiliUploader, "_upload_chunks", nothing)
    monkeypatch.setattr(BilibiliUploader, "_complete_upload", nothing)
    monkeypatch.setattr(BilibiliUploader, "_submit_video", submit)
    return seen


async def _upload(tmp_path, **kwargs):
    pipeline = VideoDubPipeline(upload_platforms=["bilibili"], **kwargs)
    task_id = models.create_task("in.mp4").id
    try:
        return await pipeline._upload(task_id, "in.mp4", "in", tmp_path / "out.mp4")
    finally:
        await pipeline.close()


async def test_default_stays_original(submitted, tmp_path):
    await _upload(tmp_path)
    assert submitted == {"copyright": 1, "source": "", "no_reprint": 1}


async def test_repost_from_settings(submitted, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "bilibili_copyright", "repost")
    monkeypatch.setattr(settings, "bilibili_source", SOURCE)
    await _upload(tmp_path)
    assert submitted == {"copyright": 2, "source": SOURCE, "no_reprint": 0}


async def test_argument_overrides_settings(submitted, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "bilibili_copyright", "original")
    await _upload(tmp_path, bilibili_copyright="repost", bilibili_source=SOURCE)
    assert submitted["copyright"] == 2 and submitted["source"] == SOURCE


@pytest.mark.parametrize("source", [None, "", "  "])
def test_repost_without_source_stops_before_processing(source):
    with pytest.raises(ValueError, match="必須填寫來源"):
        VideoDubPipeline(upload_platforms=["bilibili"], bilibili_copyright="repost", bilibili_source=source)


async def test_uploader_itself_blocks_before_any_request(tmp_path, monkeypatch):
    async def no_network(self):
        raise AssertionError("不應該連線")
    monkeypatch.setattr(BilibiliUploader, "_get_session", no_network)
    uploader = BilibiliUploader()
    with pytest.raises(ValueError, match="必須填寫來源"):
        await uploader.upload(tmp_path / "a.mp4", "t", copyright=2)
    with pytest.raises(ValueError, match="不支援的版權類型"):
        await uploader.upload(tmp_path / "a.mp4", "t", copyright=3)


def test_invalid_setting_is_rejected(monkeypatch):
    monkeypatch.setenv("BILIBILI_COPYRIGHT", "mine")
    with pytest.raises(ValidationError):
        Settings()


async def test_command_line_options_reach_pipeline(monkeypatch, tmp_path):
    seen = {}

    class FakePipeline:
        def __init__(self, **kwargs):
            seen.update(kwargs)

        async def process_video(self, *args, **kwargs):
            return {"success": True}

        async def close(self):
            pass
    monkeypatch.setattr(pipeline_module, "VideoDubPipeline", FakePipeline)
    monkeypatch.setattr(pipeline_module, "setup_logging", lambda: None)
    monkeypatch.setattr(sys, "argv", [
        "pipeline", "-i", str(tmp_path / "a.mp4"), "-o", str(tmp_path), "-u", "bilibili",
        "--bilibili-copyright", "repost", "--bilibili-source", SOURCE])
    await pipeline_module.main()
    assert seen["bilibili_copyright"] == "repost" and seen["bilibili_source"] == SOURCE
