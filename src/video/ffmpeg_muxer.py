#!/usr/bin/env python3
"""
FFmpeg Muxer - 影片合成：原影片 + 配音音軌 + 字幕
支援軟字幕/硬字幕、多音軌、硬體加速
"""

import logging
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class FFmpegMuxer:
    """FFmpeg 影片合成器"""

    def __init__(
        self,
        hard_subtitles: bool = False,
        use_hwaccel: bool = True,
        video_codec: str = "h264_nvenc",  # 或 libx264
        audio_codec: str = "aac",
        crf: int = 23,
        preset: str = "medium"
    ):
        self.hard_subtitles = hard_subtitles
        self.use_hwaccel = use_hwaccel
        self.video_codec = video_codec
        self.audio_codec = audio_codec
        self.crf = crf
        self.preset = preset

    def mux(
        self,
        video_path: Path,
        audio_path: Path,
        subtitle_path: Path,
        output_path: Path,
        keep_original_audio: bool = False,
        subtitle_lang: str = "zh-TW"
    ) -> bool:
        """
        合成影片

        Args:
            video_path: 原始影片
            audio_path: 配音音軌 (WAV)
            subtitle_path: 字幕檔 (SRT/ASS)
            output_path: 輸出路徑
            keep_original_audio: 保留原音軌（雙音軌）
            subtitle_lang: 字幕語言代碼

        Returns:
            成功與否
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)

        # 建構指令
        cmd = self._build_cmd(
            video_path, audio_path, subtitle_path, output_path,
            keep_original_audio, subtitle_lang
        )

        logger.info(f"FFmpeg 指令: {' '.join(cmd)}")

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=3600  # 1小時超時
            )
            if result.returncode != 0:
                logger.error(f"FFmpeg 失敗: {result.stderr}")
                return False

            logger.info(f"合成完成: {output_path}")
            return True

        except subprocess.TimeoutExpired:
            logger.error("FFmpeg 超時")
            return False
        except Exception as e:
            logger.exception(f"FFmpeg 執行錯誤: {e}")
            return False

    def _build_cmd(
        self,
        video_path: Path,
        audio_path: Path,
        subtitle_path: Path,
        output_path: Path,
        keep_original_audio: bool,
        subtitle_lang: str
    ) -> list:
        """建構 FFmpeg 指令"""
        cmd = ["ffmpeg", "-y"]  # 覆寫輸出

        # 硬體加速
        if self.use_hwaccel:
            cmd += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]

        # 輸入：影片
        cmd += ["-i", str(video_path)]

        # 輸入：配音音軌
        cmd += ["-i", str(audio_path)]

        # 字幕濾鏡
        filter_complex = []
        map_args = []

        if self.hard_subtitles:
            # 硬字幕：燒錄進畫面
            # 需要將字幕路徑轉義（Windows 路徑特殊處理）
            sub_path = str(subtitle_path).replace(":", r"\:").replace("\\", "/")
            filter_complex.append(f"subtitles='{sub_path}'")
            map_args += ["-map", "0:v", "-map", "1:a"]
        else:
            # 軟字幕：獨立軌道
            map_args += ["-map", "0:v", "-map", "1:a", "-map", f"{2}:s"]
            # 需要第三個輸入作為字幕
            cmd.insert(3, "-i")  # 在第二個 -i 後插入
            cmd.insert(4, str(subtitle_path))

        # 原音軌處理
        if keep_original_audio:
            map_args += ["-map", "0:a"]
            # 設定音軌元資料
            cmd += ["-metadata:s:a:0", "title=Dubbed",
                    "-metadata:s:a:1", "title=Original"]

        # 字幕元資料
        if not self.hard_subtitles:
            cmd += [
                "-metadata:s:s:0", f"language={subtitle_lang}",
                "-metadata:s:s:0", f"title={subtitle_lang}"
            ]

        # 影片編碼
        if self.video_codec.startswith("h264_nvenc") or self.video_codec.startswith("hevc_nvenc"):
            # NVENC 參數
            cmd += [
                "-c:v", self.video_codec,
                "-rc", "vbr",
                "-cq", str(self.crf),
                "-preset", self.preset
            ]
        else:
            # CPU 編碼
            cmd += [
                "-c:v", self.video_codec,
                "-crf", str(self.crf),
                "-preset", self.preset
            ]

        # 音訊編碼
        cmd += ["-c:a", self.audio_codec, "-b:a", "192k"]

        # 字幕編碼（軟字幕）
        if not self.hard_subtitles:
            cmd += ["-c:s", "mov_text"]

        # 濾鏡
        if filter_complex:
            cmd += ["-filter_complex", ";".join(filter_complex)]

        # 映射
        cmd += map_args

        # 輸出
        cmd += [str(output_path)]

        return cmd

    def extract_audio(self, video_path: Path, output_path: Path, sample_rate: int = 16000) -> bool:
        """從影片提取單聲道音訊（供 ASR 使用）；.mp3 用 32kbps 壓縮，控制上傳大小"""
        if output_path.suffix.lower() == ".mp3":
            codec = ["-c:a", "libmp3lame", "-b:a", "32k"]
        else:
            codec = ["-c:a", "pcm_s16le"]
        cmd = [
            "ffmpeg", "-y",
            "-i", str(video_path),
            "-vn", "-ac", "1", "-ar", str(sample_rate),
            *codec,
            str(output_path)
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True)
            return True
        except subprocess.CalledProcessError as e:
            logger.error(f"提取音訊失敗: {e.stderr.decode()}")
            return False

    def get_video_info(self, video_path: Path) -> dict:
        """取得影片資訊（時長、解析度、編碼等）"""
        import json
        cmd = [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_format", "-show_streams",
            str(video_path)
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, check=True)
            return json.loads(result.stdout)
        except Exception as e:
            logger.error(f"取得影片資訊失敗: {e}")
            return {}


# 便利函數
def mux_video(
    video_path: Path,
    audio_path: Path,
    subtitle_path: Path,
    output_path: Path,
    hard_subtitles: bool = False,
    **kwargs
) -> bool:
    """單次合成便利函數"""
    muxer = FFmpegMuxer(hard_subtitles=hard_subtitles, **kwargs)
    return muxer.mux(video_path, audio_path, subtitle_path, output_path)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="FFmpeg 合成測試")
    parser.add_argument("--video", required=True, help="原始影片")
    parser.add_argument("--audio", required=True, help="配音音軌")
    parser.add_argument("--subtitle", required=True, help="字幕檔")
    parser.add_argument("--output", required=True, help="輸出檔案")
    parser.add_argument("--hard", action="store_true", help="硬字幕")
    args = parser.parse_args()

    ok = mux_video(
        Path(args.video), Path(args.audio), Path(args.subtitle), Path(args.output),
        hard_subtitles=args.hard
    )
    print("成功" if ok else "失敗")