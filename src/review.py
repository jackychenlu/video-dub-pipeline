#!/usr/bin/env python3
"""
校稿檔：配音前先讓人改譯文

格式就是 SRT，每段先列出以「# 」開頭的原文，下面是譯文。改譯文、改時間、刪掉整段都可以；
「# 」那幾行只用來做雙語字幕，不會念出來。檔案本身含所有需要的資訊，後續步驟不必再呼叫 ASR 與翻譯。
"""

import os
import re
import tempfile
from pathlib import Path
from typing import List

SOURCE_PREFIX = "# "
_TIME = r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})"
_TIMING = re.compile(rf"^\s*{_TIME}\s*-->\s*{_TIME}")


class ReviewFileError(RuntimeError):
    """校稿檔不存在或格式有問題"""


def review_path(output_dir: Path, video_name: str, target_lang: str) -> Path:
    return output_dir / f"{video_name}.{target_lang}.review.srt"


def write_review(segments: List[dict], path: Path, format_time):
    blocks = []
    for i, seg in enumerate(segments, 1):
        # 空行是 SRT 的分段符號，內文裡不能有
        source = [SOURCE_PREFIX + line.strip() for line in (seg.get("text") or "").splitlines() if line.strip()]
        target = [line.strip() for line in (seg.get("target_text") or "").splitlines() if line.strip()]
        blocks.append("\n".join([
            str(i), f"{format_time(seg['start'])} --> {format_time(seg['end'])}", *source, *target]) + "\n")
    # 先寫暫存檔再改名，寫到一半中斷不會留下看似可用的校稿檔
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(blocks))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _seconds(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def read_review(path: Path) -> List[dict]:
    """讀回校稿後的片段；格式與翻譯步驟的輸出相同"""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise ReviewFileError(f"找不到校稿檔: {path}（先用 --review 產生）") from None
    except UnicodeDecodeError:
        raise ReviewFileError(f"校稿檔不是 UTF-8 編碼: {path}") from None

    segments: List[dict] = []
    body: List[str] = []
    for number, line in enumerate(text.splitlines(), 1):
        match = _TIMING.match(line)
        if not match:
            if "-->" in line:
                raise ReviewFileError(f"校稿檔第 {number} 行的時間格式不對: {line.strip()}")
            body.append(line.strip())
            continue
        start, end = _seconds(*match.groups()[:4]), _seconds(*match.groups()[4:])
        if end <= start:
            raise ReviewFileError(f"校稿檔第 {number} 行的結束時間要晚於開始時間: {line.strip()}")
        # 時間軸上一行是這一段的編號，不屬於前一段的內文
        if body and body[-1].isdigit():
            body.pop()
        _attach(segments, body)
        body = []
        segments.append({"start": start, "end": end})
    _attach(segments, body)

    segments = [s for s in segments if s["text"] or s["target_text"]]
    if not segments:
        raise ReviewFileError(f"校稿檔沒有任何內容: {path}")
    return sorted(segments, key=lambda s: s["start"])


def _attach(segments: List[dict], body: List[str]):
    """把累積的內文行放進最後一段"""
    if not segments:
        return
    # 只認「# 」：譯文本身可能以 #標籤 開頭
    source = [line[len(SOURCE_PREFIX):].strip() for line in body if line.startswith(SOURCE_PREFIX)]
    target = [line for line in body if line and line != "#" and not line.startswith(SOURCE_PREFIX)]
    segment = segments[-1]
    segment["text"] = "\n".join(line for line in source if line)
    segment["target_text"] = "\n".join(target)
    segment["bilingual_text"] = "\n".join(t for t in (segment["text"], segment["target_text"]) if t)
