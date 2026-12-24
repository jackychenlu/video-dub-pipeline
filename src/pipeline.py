#!/usr/bin/env python3
"""
Video Dub Pipeline - 主管線入口
流程：抽音訊 → ASR → 翻譯 → 字幕 → TTS → 合成 → 上傳（ASR、翻譯、TTS 都呼叫 OpenAI 相容 API）
"""

import argparse
import asyncio
import io
import logging
import math
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import soundfile as sf

from src.config import GLOSSARY_PATH, settings
from src.db.models import (
    TaskStatus, add_upload_record, create_task, find_successful_upload, init_db,
    update_task_status,
)
from src.audio.audio_client import AudioClient
from src.resume import ResumeCache
from src.retry import RetryPolicy
from src.review import read_review, review_path, write_review
from src.translation.translator import Translator
from src.video.ffmpeg_muxer import FFmpegMuxer

logger = logging.getLogger(__name__)

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v"}
DUB_SAMPLE_RATE = 24000
DRIFT_WARNING_SECONDS = 1.0  # 配音比字幕慢超過這個秒數就記警告
MAX_INEFFECTIVE_SPEEDUPS = 3  # 連續幾次加速後語音沒有變短，就當作 TTS 不支援 speed


def setup_logging(log_file: str = "logs/pipeline.log"):
    Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(log_file, encoding="utf-8")],
    )


def to_mono_float(data: np.ndarray) -> np.ndarray:
    data = np.asarray(data, dtype=np.float32)
    return data.mean(axis=1) if data.ndim > 1 else data


def resample(data: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """線性內插重採樣（語音配音用已足夠）"""
    if orig_sr == target_sr or len(data) == 0:
        return data
    n_out = int(round(len(data) * target_sr / orig_sr))
    x_old = np.linspace(0.0, 1.0, num=len(data), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return np.interp(x_new, x_old, data).astype(np.float32)


def place_on_timeline(clips: List[tuple], sample_rate: int) -> np.ndarray:
    """把 (start 秒, 音訊) 依序排到時間軸上；前一段太長時往後順延，不截斷"""
    parts: List[np.ndarray] = []
    cursor = 0
    for start, audio in clips:
        start_sample = int(round(start * sample_rate))
        if start_sample > cursor:
            parts.append(np.zeros(start_sample - cursor, dtype=np.float32))
            cursor = start_sample
        parts.append(audio)
        cursor += len(audio)
    return np.concatenate(parts) if parts else np.zeros(sample_rate, dtype=np.float32)


def format_srt_time(seconds: float) -> str:
    total_ms = int(round(seconds * 1000))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_ass_time(seconds: float) -> str:
    total_cs = int(round(seconds * 100))
    h, rem = divmod(total_cs, 360_000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


ASS_HEADER = """[Script Info]
Title: Video Dub Pipeline
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Microsoft JhengHei,48,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2,2,2,20,20,20,1
Style: Bilingual,Microsoft JhengHei,36,&H00FFFF00,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2,2,2,20,20,60,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def write_srt(segments: List[dict], path: Path):
    with open(path, "w", encoding="utf-8") as f:
        for i, seg in enumerate(segments, 1):
            text = seg.get("bilingual_text", seg.get("text", ""))
            f.write(f"{i}\n{format_srt_time(seg['start'])} --> {format_srt_time(seg['end'])}\n{text}\n\n")


def write_ass(segments: List[dict], path: Path):
    with open(path, "w", encoding="utf-8") as f:
        f.write(ASS_HEADER)
        for seg in segments:
            text = seg.get("bilingual_text", seg.get("text", ""))
            style = "Bilingual" if "\n" in text else "Default"
            text = text.replace("\n", "\\N")
            f.write(
                f"Dialogue: 0,{format_ass_time(seg['start'])},{format_ass_time(seg['end'])},{style},,0,0,0,,{text}\n"
            )


class VideoDubPipeline:
    """端到端影片配音管線"""

    def __init__(self, target_lang: str = "zh-TW", hard_subtitles: bool = False,
                 upload_platforms: Optional[List[str]] = None, model: Optional[str] = None,
                 bilibili_copyright: Optional[str] = None, bilibili_source: Optional[str] = None,
                 background_volume: Optional[float] = None, keep_original_audio: Optional[bool] = None):
        self.target_lang = target_lang
        self.background_volume = (
            settings.background_volume if background_volume is None else background_volume)
        self.keep_original_audio = (
            settings.keep_original_audio if keep_original_audio is None else keep_original_audio)
        self.hard_subtitles = hard_subtitles
        self.upload_platforms = upload_platforms or []

        retry = RetryPolicy(settings.api_max_retries, settings.api_retry_max_wait)
        self.audio = AudioClient(
            settings.api_base_url, settings.api_key,
            settings.asr_model, settings.tts_model, settings.tts_voice, retry=retry,
        )
        self.translator = Translator(
            settings.api_base_url, model or settings.chat_model, settings.api_key, GLOSSARY_PATH,
            retry=retry,
        )
        self.muxer = FFmpegMuxer(hard_subtitles=hard_subtitles, video_codec=settings.ffmpeg_video_codec)

        self.uploaders: Dict[str, Any] = {}
        if "youtube" in self.upload_platforms:
            from src.upload.youtube_uploader import YouTubeUploader
            self.uploaders["youtube"] = YouTubeUploader()
        if "bilibili" in self.upload_platforms:
            from src.upload.bilibili_uploader import COPYRIGHT_TYPES, BilibiliUploader, check_copyright
            source = settings.bilibili_source if bilibili_source is None else bilibili_source
            self.bilibili_rights = {
                "copyright": COPYRIGHT_TYPES[bilibili_copyright or settings.bilibili_copyright],
                "source": source.strip(),
            }
            check_copyright(**self.bilibili_rights)  # 開始處理前就擋下，不要等到上傳
            self.uploaders["bilibili"] = BilibiliUploader()

    async def close(self):
        await self.audio.close()
        await self.translator.close()
        for uploader in self.uploaders.values():
            close = getattr(uploader, "close", None)
            if close is not None:
                await close()

    async def process_video(self, input_path: Path, output_dir: Path,
                            review: bool = False, use_review: bool = False) -> dict:
        """
        處理單支影片；每次處理都建一筆任務紀錄

        review: 翻譯完就停下來，產生校稿檔，不配音也不上傳
        use_review: 用改好的校稿檔配音，不再呼叫 ASR 與翻譯
        """
        video_name = input_path.stem
        input_key = str(input_path.resolve())
        task_id = create_task(input_key, self.target_lang).id
        logger.info(f"開始處理: {video_name} (Task #{task_id})")

        try:
            # 先擋下不能處理的檔案，避免白白呼叫 ASR、翻譯與 TTS
            has_video = self.muxer.has_video(self.muxer.check_input(input_path))
            if not has_video:
                logger.info("  輸入檔沒有影像，只輸出配音與字幕，不合成影片也不上傳")

            cache = ResumeCache(settings.cache_dir, input_path, self.target_lang)
            review_file = review_path(output_dir, video_name, self.target_lang)
            if use_review:
                bilingual = read_review(review_file)
                logger.info(f"步驟 1、2/5: 使用校稿檔，共 {len(bilingual)} 段（{review_file}）")
            else:
                if review and review_file.exists():
                    # 裡面可能有改到一半的譯文，不能蓋掉
                    raise RuntimeError(f"校稿檔已經存在，沒有覆蓋: {review_file}（要重新產生請先刪除它）")
                update_task_status(task_id, TaskStatus.PROCESSING, "ASR 進行中")
                logger.info("步驟 1/5: ASR 轉錄中...")
                segments = await self._transcribe(input_path, cache)

                update_task_status(task_id, TaskStatus.PROCESSING, "翻譯進行中")
                logger.info("步驟 2/5: 翻譯中...")
                bilingual = await self._translate(segments, cache)

            if review:
                write_review(bilingual, review_file, format_srt_time)
                logger.info(f"校稿檔: {review_file}；改好後用 --use-review 繼續")
                # 不算完成：目錄監控與上傳都還要處理這支影片
                update_task_status(task_id, TaskStatus.PENDING, "等待校稿")
                return {"success": True, "review_file": str(review_file)}

            logger.info("步驟 3/5: 產生字幕檔...")
            srt_path = output_dir / f"{video_name}.{self.target_lang}.srt"
            ass_path = output_dir / f"{video_name}.{self.target_lang}.ass"
            write_srt(bilingual, srt_path)
            write_ass(bilingual, ass_path)

            update_task_status(task_id, TaskStatus.PROCESSING, "TTS 配音中")
            logger.info("步驟 4/5: 語音合成中...")
            dub_audio_path = output_dir / f"{video_name}.dub.wav"
            dub_sync = await self._synthesize_dub(
                bilingual, dub_audio_path, self.muxer.get_duration(input_path), cache)

            final_video, uploads = None, {}
            if has_video:
                update_task_status(task_id, TaskStatus.PROCESSING, "影片合成中")
                logger.info("步驟 5/5: 影片合成中...")
                final_video = output_dir / f"{video_name}.{self.target_lang}.mp4"
                if not self.muxer.mux(
                    video_path=input_path, audio_path=dub_audio_path,
                    subtitle_path=ass_path if self.hard_subtitles else srt_path, output_path=final_video,
                    keep_original_audio=self.keep_original_audio, background_volume=self.background_volume,
                ):
                    raise RuntimeError("ffmpeg 合成失敗")
                uploads = await self._upload(task_id, input_key, video_name, final_video)
            logger.info(f"完成: {final_video or dub_audio_path}")

            result = {
                "output_video": str(final_video) if final_video else None, "subtitle_srt": str(srt_path),
                "subtitle_ass": str(ass_path), "dub_audio": str(dub_audio_path),
                "dub_sync": dub_sync, "uploads": uploads,
            }
            update_task_status(task_id, TaskStatus.COMPLETED, "完成", result)
            # 有平台上傳失敗時保留暫存，重跑補上傳就不必再呼叫 ASR、翻譯與 TTS
            if not any(upload.get("error") for upload in uploads.values()):
                cache.clear()
            return {"success": True, **result}

        except Exception as e:
            logger.exception(f"處理失敗: {video_name}")
            error = str(e) or type(e).__name__  # 逾時錯誤的 str() 是空字串
            update_task_status(task_id, TaskStatus.FAILED, error)
            return {"success": False, "error": error}

    async def _transcribe(self, input_path: Path, cache: ResumeCache) -> List[dict]:
        inputs = {"api": self.audio.base_url, "model": self.audio.asr_model}
        segments = cache.load_json("asr", inputs)
        if segments:
            logger.info(f"  沿用上次的 ASR 結果，片段數: {len(segments)}")
            return segments

        with tempfile.TemporaryDirectory() as tmp:
            audio_path = Path(tmp) / f"{input_path.stem}.mp3"
            if not self.muxer.extract_audio(input_path, audio_path):
                raise RuntimeError("抽取音訊失敗")
            self.muxer.check_extracted_audio(input_path, audio_path)
            asr_result = await self.audio.transcribe(audio_path)
        segments = asr_result["segments"]
        logger.info(f"  偵測語言: {asr_result['language']}, 片段數: {len(segments)}")
        if not segments:
            raise RuntimeError("ASR 沒有辨識出任何片段")
        cache.save_json("asr", inputs, segments)
        return segments

    async def _translate(self, segments: List[dict], cache: ResumeCache) -> List[dict]:
        inputs = {**self.translator.fingerprint(self.target_lang),
                  "segments": segments, "batch_size": settings.translate_batch_size}
        bilingual = cache.load_json("translation", inputs)
        if bilingual:
            logger.info("  沿用上次的翻譯結果")
            return bilingual
        bilingual = await self.translator.translate_segments(
            segments, self.target_lang, batch_size=settings.translate_batch_size
        )
        cache.save_json("translation", inputs, bilingual)
        return bilingual

    async def _synthesize(self, text: str, speed: float, cache: Optional[ResumeCache]) -> np.ndarray:
        inputs = {"api": self.audio.base_url, "model": self.audio.tts_model,
                  "voice": self.audio.tts_voice, "text": text, "speed": speed}
        cached = cache.load_bytes("tts", inputs, ".wav") if cache else None
        wav = cached if cached is not None else await self.audio.synthesize(text, speed=speed)
        data, sr = sf.read(io.BytesIO(wav))
        if cache and cached is None:
            cache.save_bytes("tts", inputs, wav, ".wav")  # 確認讀得出來才保存
        return resample(to_mono_float(data), sr, DUB_SAMPLE_RATE)

    async def _synthesize_dub(self, segments: List[dict], output_path: Path,
                              video_duration: Optional[float] = None,
                              cache: Optional[ResumeCache] = None) -> dict:
        """
        逐段合成，依字幕起始時間排到時間軸上。

        語音放不進「實際開始時間到下一段開始」時，以較快語速重新合成，不讓延遲一路累積。
        回傳 {"resynthesized": 重新合成段數, "max_drift": 最大延遲秒數, "final_drift": 最後一段延遲秒數}
        """
        spoken = [(seg, text) for seg in segments if (text := (seg.get("target_text") or "").strip())]
        clips = []
        cursor = 0.0  # 前一段語音實際結束的時間
        drift = max_drift = 0.0
        resynthesized = 0
        ineffective = 0

        for i, (seg, text) in enumerate(spoken):
            actual_start = max(seg["start"], cursor)
            # 最後一段可以講到影片結束；不知道片長就用字幕結束時間
            deadline = spoken[i + 1][0]["start"] if i + 1 < len(spoken) else max(seg["end"], video_duration or 0.0)
            available = deadline - actual_start

            audio = await self._synthesize(text, 1.0, cache)
            length = len(audio) / DUB_SAMPLE_RATE
            speed = self._catch_up_speed(length, available)
            if speed > 1.0 and ineffective < MAX_INEFFECTIVE_SPEEDUPS:
                faster = await self._synthesize(text, speed, cache)
                resynthesized += 1
                if len(faster) < len(audio):
                    audio = faster
                    length = len(audio) / DUB_SAMPLE_RATE
                    ineffective = 0
                else:
                    # 有些 TTS 模型會忽略 speed，別再每段多花一次額度；
                    # 同一句每次合成的長度也會略有不同，所以連續幾次才算
                    ineffective += 1
                    if ineffective == MAX_INEFFECTIVE_SPEEDUPS:
                        logger.warning("  TTS 沒有依 speed 加快語速，後面的段落不再重新合成")

            drift = actual_start - seg["start"]
            max_drift = max(max_drift, drift)
            cursor = actual_start + length
            clips.append((seg["start"], audio))

        sf.write(str(output_path), place_on_timeline(clips, DUB_SAMPLE_RATE), DUB_SAMPLE_RATE)

        stats = {"resynthesized": resynthesized, "max_drift": round(max_drift, 3), "final_drift": round(drift, 3)}
        logger.info(f"  配音 {len(spoken)} 段，加速重新合成 {resynthesized} 段，"
                    f"最大延遲 {max_drift:.2f} 秒，最後一段延遲 {drift:.2f} 秒")
        if max_drift > DRIFT_WARNING_SECONDS:
            logger.warning(f"  配音最多比字幕慢 {max_drift:.2f} 秒；可調高 TTS_MAX_SPEED，或確認 TTS 模型支援 speed")
        return stats

    @staticmethod
    def _catch_up_speed(length: float, available: float) -> float:
        """語音長度超過可用時間的門檻時，回傳要改用的語速；不必加快就回傳 1.0"""
        if length <= available * settings.tts_fit_threshold:
            return 1.0
        if available <= 0:
            return settings.tts_max_speed
        # 無條件進位到小數第二位，避免四捨五入後又差一點放不進去
        return min(settings.tts_max_speed, math.ceil(length / available * 100) / 100)

    async def _upload(self, task_id: int, input_key: str, video_name: str, final_video: Path) -> dict:
        results = {}
        for platform, uploader in self.uploaders.items():
            previous = find_successful_upload(input_key, self.target_lang, platform)
            if previous:
                logger.info(f"  {platform}: 已上傳過，略過（{previous.url}）")
                results[platform] = {"skipped": True, "url": previous.url}
                continue

            title = f"{video_name} ({self.target_lang})"
            extra = {}
            if platform == "youtube":
                extra = {"language": self.target_lang, "default_audio_language": self.target_lang}
            elif platform == "bilibili":
                extra = self.bilibili_rights
            try:
                result = await uploader.upload(
                    final_video, title=title,
                    description=f"Auto-dubbed via Video Dub Pipeline\nTarget: {self.target_lang}",
                    **extra,
                )
            except Exception as e:
                result = {"error": str(e) or type(e).__name__}  # 空字串會被當成上傳成功

            if result.get("error"):
                logger.error(f"  {platform} 上傳失敗: {result['error']}")
                add_upload_record(task_id, platform, title=title, status="failed",
                                  error=str(result["error"]), raw=result)
            else:
                logger.info(f"  {platform}: {result.get('url', 'success')}")
                add_upload_record(task_id, platform,
                                  platform_video_id=result.get("video_id") or result.get("bvid"),
                                  url=result.get("url"), title=title, status="success", raw=result)
            results[platform] = result
        return results


def collect_videos(input_path: Path) -> List[Path]:
    if input_path.is_dir():
        return sorted(p for p in input_path.iterdir() if p.suffix.lower() in VIDEO_EXTS)
    return [input_path]


def log_summary(results: List[tuple]) -> bool:
    """列出每支影片的結果；全部成功（含上傳）才回傳 True"""
    all_ok = True
    logger.info(f"處理結果（共 {len(results)} 支）:")
    for video, result in results:
        upload_errors = [f"{platform} 上傳失敗: {upload['error']}"
                         for platform, upload in result.get("uploads", {}).items() if upload.get("error")]
        if not result["success"]:
            logger.error(f"  失敗  {video.name}: {result['error']}")
        elif upload_errors:
            logger.error(f"  已配音，未上傳  {video.name}: {'；'.join(upload_errors)}")
        else:
            output = result.get("review_file") or result.get("output_video") or result.get("dub_audio")
            logger.info(f"  完成  {video.name} → {output}")
        all_ok = all_ok and result["success"] and not upload_errors
    return all_ok


def volume(value: str) -> float:
    number = float(value)
    if not 0 <= number <= 1:
        raise argparse.ArgumentTypeError("要在 0 到 1 之間")
    return number


async def main() -> int:
    """回傳結束碼：0 全部成功，1 有影片失敗或沒有可處理的檔案"""
    parser = argparse.ArgumentParser(description="Video Dub Pipeline")
    parser.add_argument("--input", "-i", required=True, help="輸入影片路徑或目錄")
    parser.add_argument("--output", "-o", default=settings.output_dir, help="輸出目錄")
    parser.add_argument("--lang", "-l", default=settings.default_target_lang, help="目標語言")
    parser.add_argument("--upload", "-u", default="", help="上傳平台 (youtube,bilibili)")
    parser.add_argument("--hard-subs", action="store_true", default=settings.ffmpeg_hard_subtitles,
                        help="燒錄硬字幕")
    parser.add_argument("--model", default=None, help="翻譯模型（預設 CHAT_MODEL）")
    parser.add_argument("--bilibili-copyright", choices=["original", "repost"], default=None,
                        help="Bilibili 版權類型：original=自製，repost=轉載（預設 BILIBILI_COPYRIGHT）")
    parser.add_argument("--bilibili-source", default=None,
                        help="Bilibili 轉載來源，例如原影片網址（預設 BILIBILI_SOURCE）")
    parser.add_argument("--background-volume", type=volume, default=None,
                        help="原片聲音墊在配音底下的音量 0～1，0=不要（預設 BACKGROUND_VOLUME）")
    parser.add_argument("--keep-original-audio", action=argparse.BooleanOptionalAction, default=None,
                        help="原片聲音另存成第二條音軌（預設 KEEP_ORIGINAL_AUDIO）")
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument("--review", action="store_true", help="翻譯完先停，產生 .review.srt 校稿檔")
    stage.add_argument("--use-review", action="store_true", help="用改好的 .review.srt 配音")
    args = parser.parse_args()

    setup_logging()
    init_db()

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    pipeline = VideoDubPipeline(
        target_lang=args.lang, hard_subtitles=args.hard_subs,
        upload_platforms=[p.strip() for p in args.upload.split(",") if p.strip()], model=args.model,
        bilibili_copyright=args.bilibili_copyright, bilibili_source=args.bilibili_source,
        background_volume=args.background_volume, keep_original_audio=args.keep_original_audio,
    )
    results = []
    try:
        videos = collect_videos(Path(args.input))
        if not videos:
            logger.error(f"{args.input} 裡沒有可處理的影片（支援 {'、'.join(sorted(VIDEO_EXTS))}）")
            return 1
        for video in videos:
            results.append((video, await pipeline.process_video(
                video, output_dir, review=args.review, use_review=args.use_review)))
    finally:
        await pipeline.close()
    return 0 if log_summary(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
