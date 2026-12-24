"""配音前校稿：產生、讀回與沿用校稿檔"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.db import models  # noqa: E402
from src.pipeline import format_srt_time  # noqa: E402
from src.review import ReviewFileError, read_review, review_path, write_review  # noqa: E402
from test_resume import harness  # noqa: E402, F401

SEGMENTS = [
    {"start": 0.0, "end": 1.5, "text": "Hello\nthere", "target_text": "你好", "bilingual_text": "Hello\nthere\n你好"},
    {"start": 61.25, "end": 3661.007, "text": "In 1999", "target_text": "在\n1999", "bilingual_text": "In 1999\n在\n1999"},
    {"start": 3662.0, "end": 3663.0, "text": "missing", "target_text": "", "bilingual_text": "missing"},
]


def test_round_trip(tmp_path):
    path = tmp_path / "v.review.srt"
    write_review(SEGMENTS, path, format_srt_time)
    assert read_review(path) == SEGMENTS
    assert [p.name for p in tmp_path.iterdir()] == ["v.review.srt"]


def read_text(tmp_path, text, encoding="utf-8"):
    path = tmp_path / "v.srt"
    path.write_bytes(text.encode(encoding))
    return read_review(path)


def test_edits_from_other_editors(tmp_path):
    """BOM、CRLF、改過時間、刪掉原文或整段、順序打亂都要能讀"""
    out = read_text(tmp_path, "1\r\n00:00:05,500 --> 00:00:06.5\r\n新譯文\r\n第二行\r\n\r\n"
                              "2\r\n00:00:01,000 --> 00:00:02,000\r\n# hi\r\n#嗨\r\n\r\n"
                              "3\r\n00:00:08,000 --> 00:00:09,000\r\n\r\n", "utf-8-sig")
    assert out == [
        {"start": 1.0, "end": 2.0, "text": "hi", "target_text": "#嗨", "bilingual_text": "hi\n#嗨"},
        {"start": 5.5, "end": 6.5, "text": "", "target_text": "新譯文\n第二行", "bilingual_text": "新譯文\n第二行"},
    ]


@pytest.mark.parametrize("text, message", [
    ("", "沒有任何內容"),
    ("1\n00:00:01 --> 00:00:02\n嗨\n", "第 2 行的時間格式"),
    ("1\n00:00:02,000 --> 00:00:01,000\n嗨\n", "第 2 行的結束時間"),
])
def test_broken_file_says_where(tmp_path, text, message):
    with pytest.raises(ReviewFileError, match=message):
        read_text(tmp_path, text)


def test_wrong_encoding(tmp_path):
    with pytest.raises(ReviewFileError, match="UTF-8"):
        read_text(tmp_path, "1\n00:00:01,000 --> 00:00:02,000\n中文\n", "big5")


async def test_review_then_dub_with_edited_text(harness):  # noqa: F811
    path = review_path(harness.out, "in", "zh-TW")
    result, calls = await harness.run(review=True)
    assert result == {"success": True, "review_file": str(path)}
    assert calls == {"asr": 1, "translate": 1, "tts": 0, "mux": 0}
    assert [p.name for p in harness.out.iterdir()] == [path.name]
    assert not models.has_completed_task(str(harness.video.resolve()), "zh-TW")

    path.write_text(path.read_text(encoding="utf-8").replace("zh-TW line 1", "改過的譯文"), encoding="utf-8")
    result, calls = await harness.run(use_review=True)
    assert result["success"] and calls == {"asr": 0, "translate": 0, "tts": 3, "mux": 1}
    assert harness.calls["tts:改過的譯文"] == 1 and harness.calls["tts:zh-TW line 1"] == 0
    assert "line 1\n改過的譯文" in Path(result["subtitle_srt"]).read_text(encoding="utf-8")
    assert path.exists()


async def test_existing_review_file_is_never_overwritten(harness):  # noqa: F811
    path = review_path(harness.out, "in", "zh-TW")
    path.write_text("改到一半", encoding="utf-8")
    result, calls = await harness.run(review=True)
    assert not result["success"] and "已經存在" in result["error"]
    assert calls["asr"] == 0 and path.read_text(encoding="utf-8") == "改到一半"


async def test_use_review_without_file(harness):  # noqa: F811
    result, calls = await harness.run(use_review=True)
    assert not result["success"] and "找不到校稿檔" in result["error"]
    assert sum(calls.values()) == 0
