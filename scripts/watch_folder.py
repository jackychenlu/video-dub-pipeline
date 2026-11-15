#!/usr/bin/env python3
"""
watch_folder - 監控輸入目錄，新影片寫入完成後依序交給管線處理

- 啟動時先把目錄裡既有、還沒成功處理過的影片排進佇列
- watchdog 執行緒只負責把路徑丟進佇列；等檔案寫完（大小穩定）在主事件迴圈裡做，不卡住事件接收
"""

import asyncio
import logging
import os
import sys
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.config import settings  # noqa: E402
from src.db.models import has_completed_task, init_db  # noqa: E402
from src.pipeline import VIDEO_EXTS, VideoDubPipeline, collect_videos, setup_logging  # noqa: E402

logger = logging.getLogger(__name__)


async def wait_for_stable(path: Path, check_interval: float = 1.0, stable_duration: float = 3.0) -> bool:
    """等檔案大小連續 stable_duration 秒不變；檔案消失回傳 False"""
    last_size = -1
    stable_for = 0.0
    while True:
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            return False
        if size == last_size:
            stable_for += check_interval
            if stable_for >= stable_duration:
                return True
        else:
            stable_for = 0.0
            last_size = size
        await asyncio.sleep(check_interval)


class VideoHandler(FileSystemEventHandler):
    """在 watchdog 執行緒收事件，丟進主事件迴圈的佇列"""

    def __init__(self, loop: asyncio.AbstractEventLoop, queue: "asyncio.Queue[Path]"):
        self.loop = loop
        self.queue = queue

    def on_created(self, event):
        if not event.is_directory:
            self._enqueue(Path(os.fsdecode(event.src_path)))

    def on_moved(self, event):
        if not event.is_directory:
            self._enqueue(Path(os.fsdecode(event.dest_path)))

    def _enqueue(self, path: Path):
        if path.suffix.lower() in VIDEO_EXTS:
            self.loop.call_soon_threadsafe(self.queue.put_nowait, path)


async def main(watch_dir: Path, output_dir: Path, target_lang: str, upload_platforms: list):
    init_db()
    watch_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    pipeline = VideoDubPipeline(
        target_lang=target_lang, hard_subtitles=settings.ffmpeg_hard_subtitles,
        upload_platforms=upload_platforms,
    )
    queue: "asyncio.Queue[Path]" = asyncio.Queue()
    for existing in collect_videos(watch_dir):
        queue.put_nowait(existing)

    observer = Observer()
    observer.schedule(VideoHandler(asyncio.get_running_loop(), queue), str(watch_dir), recursive=False)
    observer.start()

    logger.info(f"開始監控: {watch_dir} → {output_dir}，目標語言 {target_lang}，上傳 {upload_platforms or '無'}")
    try:
        while True:
            video = await queue.get()
            if has_completed_task(str(video.resolve()), target_lang):
                continue  # 已成功處理過（含重複事件）
            if not await wait_for_stable(video):
                continue
            logger.info(f"處理影片: {video.name}")
            await pipeline.process_video(video, output_dir)
    finally:
        observer.stop()
        observer.join()
        await pipeline.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="目錄監控自動處理")
    parser.add_argument("--watch", "-w", default=settings.input_dir, help="監控目錄")
    parser.add_argument("--output", "-o", default=settings.output_dir, help="輸出目錄")
    parser.add_argument("--lang", "-l", default=settings.default_target_lang, help="目標語言")
    parser.add_argument("--upload", "-u", default="", help="上傳平台 (youtube,bilibili)")
    args = parser.parse_args()

    setup_logging("logs/watch_folder.log")
    try:
        asyncio.run(main(
            Path(args.watch), Path(args.output), args.lang,
            [p.strip() for p in args.upload.split(",") if p.strip()],
        ))
    except KeyboardInterrupt:
        logger.info("收到中斷信號，停止監控")
