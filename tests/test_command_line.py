"""命令列：選項傳遞、處理結果摘要與結束碼"""

import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from src import pipeline as pipeline_module  # noqa: E402
from src.config import settings  # noqa: E402


@pytest.fixture
def run(monkeypatch, tmp_path, caplog):
    """用假的管線跑 main()；outcomes 是 {檔名: 結果}"""
    caplog.set_level(logging.INFO)
    source = tmp_path / "in"
    source.mkdir()
    seen = {}

    async def _run(outcomes, *options):
        for name in outcomes:
            (source / name).touch()

        class FakePipeline:
            def __init__(self, **kwargs):
                seen.update(kwargs)

            async def process_video(self, video, _out, **kwargs):
                seen.update(kwargs)
                return outcomes[video.name]

            async def close(self):
                seen["closed"] = True
        monkeypatch.setattr(pipeline_module, "VideoDubPipeline", FakePipeline)
        monkeypatch.setattr(pipeline_module, "setup_logging", lambda: None)
        monkeypatch.setattr(pipeline_module, "init_db", lambda: None)
        monkeypatch.setattr(sys, "argv", ["pipeline", "-i", str(source), "-o", str(tmp_path / "out"), *options])
        return await pipeline_module.main(), seen, caplog.text
    return _run


OK = {"success": True, "output_video": "a.zh-TW.mp4", "uploads": {}}


async def test_all_ok(run):
    code, seen, log = await run({"a.mp4": OK})
    assert code == 0 and seen["closed"] and "完成  a.mp4 → a.zh-TW.mp4" in log
    assert (seen["review"], seen["use_review"]) == (False, False)
    assert seen["background_volume"] is None and seen["keep_original_audio"] is None


@pytest.mark.parametrize("bad, message", [
    ({"success": False, "error": "輸入檔損壞"}, "失敗  b.mp4: 輸入檔損壞"),
    ({**OK, "uploads": {"youtube": {"error": "quota"}}}, "已配音，未上傳  b.mp4: youtube 上傳失敗: quota"),
])
async def test_failures_are_listed_and_change_exit_code(run, bad, message):
    code, _, log = await run({"a.mp4": OK, "b.mp4": bad})
    assert code == 1 and message in log and "完成  a.mp4" in log


async def test_empty_folder_is_reported(run):
    code, _, log = await run({})
    assert code == 1 and "沒有可處理的影片" in log


async def test_new_options(run):
    _, seen, _ = await run({"a.mp4": OK}, "--use-review", "--background-volume", "0.3", "--no-keep-original-audio")
    assert seen["use_review"] and seen["background_volume"] == 0.3 and seen["keep_original_audio"] is False


@pytest.mark.parametrize("options", [("--background-volume", "1.5"), ("--review", "--use-review")])
async def test_invalid_options(run, options):
    with pytest.raises(SystemExit):
        await run({}, *options)


async def test_settings_are_the_defaults(monkeypatch):
    monkeypatch.setattr(settings, "background_volume", 0.25)
    monkeypatch.setattr(settings, "keep_original_audio", True)
    p = pipeline_module.VideoDubPipeline()
    override = pipeline_module.VideoDubPipeline(background_volume=0.0, keep_original_audio=False)
    assert (p.background_volume, p.keep_original_audio) == (0.25, True)
    assert (override.background_volume, override.keep_original_audio) == (0.0, False)
