#!/usr/bin/env python3
"""
FFmpeg Muxer - 影片合成：原影片 + 配音音軌 + 字幕
支援軟字幕/硬字幕、多音軌、硬體加速
"""

import logging
import shutil
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class InputFileError(RuntimeError):
    """輸入檔無法處理（損壞、不完整或沒有聲音）"""


class FFmpegMuxer:
    """FFmpeg 影片合成器"""

    def __init__(
        self,
        hard_subtitles: bool = False,
        use_hwaccel: bool = True,  # 只在 video_codec 是 *_nvenc 時生效
        video_codec: str = "libx264",  # 有 NVIDIA 顯卡可改 h264_nvenc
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
        subtitle_lang: str = "zh-TW",
        background_volume: float = 0.0,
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
            background_volume: 原片聲音墊在配音底下的音量（0 到 1），0 為不加入

        Returns:
            成功與否
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)

        # 建構指令
        cmd = self._build_cmd(
            video_path, audio_path, subtitle_path, output_path,
            keep_original_audio, subtitle_lang, background_volume,
            self._mix_duration(video_path, audio_path) if background_volume > 0 else None,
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
        subtitle_lang: str,
        background_volume: float = 0.0,
        mix_duration: Optional[float] = None,
    ) -> list:
        """建構 FFmpeg 指令：輸入 0=影片、1=配音、2=字幕（僅軟字幕）"""
        cmd = ["ffmpeg", "-y"]  # 覆寫輸出

        # 硬體解碼：只在用 NVENC 編碼時開；不指定 -hwaccel_output_format，
        # 解碼後的影格回到系統記憶體，subtitles 等 CPU 濾鏡才吃得到
        if self.use_hwaccel and "nvenc" in self.video_codec:
            cmd += ["-hwaccel", "cuda"]

        cmd += ["-i", str(video_path), "-i", str(audio_path)]

        filter_args = []
        if background_volume > 0:
            filter_args += ["-filter_complex", self._background_filter(background_volume, mix_duration)]
            map_args = ["-map", "0:v", "-map", "[mixed]"]
        else:
            map_args = ["-map", "0:v", "-map", "1:a"]

        if self.hard_subtitles:
            # 硬字幕：燒錄進畫面；-vf 作用在對應出去的 0:v
            filter_args += ["-vf", f"subtitles=filename='{self.escape_filter_path(subtitle_path)}'"]
        else:
            # 軟字幕：第三個輸入當字幕軌
            cmd += ["-i", str(subtitle_path)]
            map_args += ["-map", "2:s"]

        # 原音軌處理
        if keep_original_audio:
            map_args += ["-map", "0:a:0"]
            # 設定音軌元資料；播放器與上傳平台預設用配音
            cmd += ["-metadata:s:a:0", "title=Dubbed",
                    "-metadata:s:a:1", "title=Original",
                    "-disposition:a:0", "default", "-disposition:a:1", "0"]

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

        cmd += filter_args
        cmd += map_args
        cmd += [str(output_path)]

        return cmd

    def _mix_duration(self, video_path: Path, audio_path: Path) -> Optional[float]:
        """混音長度取影片與配音較長的一個，兩邊都不會被截掉"""
        durations = [d for d in (self.get_duration(video_path), self.get_duration(audio_path)) if d]
        return max(durations) if durations else None

    @staticmethod
    def _background_filter(volume: float, duration: Optional[float]) -> str:
        """原片聲音（輸入 0）先降到指定音量，有配音（輸入 1）的時候再自動壓低，然後疊在一起"""
        # 側鏈壓縮會在其中一邊結束時停下來，所以兩邊都補靜音到同樣長度
        pad = f",apad=whole_dur={duration:.3f}" if duration else ""
        layout = "aformat=sample_rates=48000:channel_layouts=stereo"
        return (
            f"[0:a:0]aresample=async=1:first_pts=0,{layout},volume={volume:.3f}{pad}[bg];"
            # 單聲道直接複製到左右聲道；交給 ffmpeg 自動轉換會小 3 dB
            f"[1:a]aformat=sample_rates=48000:channel_layouts=mono,pan=stereo|c0=c0|c1=c0{pad},asplit=2[dub][key];"
            "[bg][key]sidechaincompress=threshold=0.02:ratio=3:attack=20:release=400[ducked];"
            "[dub][ducked]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95:level=false[mixed]"
        )

    @staticmethod
    def escape_filter_path(path: Path) -> str:
        """subtitles 濾鏡的路徑轉義：先把反斜線換成 /，再轉義 : 與 '"""
        return str(path).replace("\\", "/").replace(":", r"\:").replace("'", r"\'")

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

    def check_input(self, video_path: Path) -> dict:
        """處理前檢查輸入檔，不能處理就丟 InputFileError；可以處理則回傳 ffprobe 資訊"""
        if not video_path.is_file():
            raise InputFileError(f"找不到輸入檔: {video_path}")
        if shutil.which("ffprobe") is None:
            raise RuntimeError("找不到 ffprobe，請確認 ffmpeg 已安裝並在 PATH")

        info = self.get_video_info(video_path)
        streams = info.get("streams") or []
        if not streams:
            raise InputFileError("輸入檔損壞或不完整，無法讀取")

        if not any(s.get("codec_type") == "audio" for s in streams):
            raise InputFileError("輸入檔沒有聲音，無法辨識語音")
        return info

    @staticmethod
    def has_video(info: dict) -> bool:
        """ffprobe 資訊裡有沒有影像；音樂檔的內嵌封面也會列成影像串流，不算影片"""
        return any(
            s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
            for s in info.get("streams") or []
        )

    def check_extracted_audio(self, video_path: Path, audio_path: Path):
        """
        抽出的音訊明顯短於影片標示的長度，代表檔案後半段缺損，丟 InputFileError。

        moov 在檔頭的 mp4 就算只下載一半，check_input 也讀得到完整的串流資訊，要到這裡才看得出來。
        """
        streams = self.get_video_info(video_path).get("streams") or []
        durations = [float(s["duration"]) for s in streams if s.get("codec_type") == "audio" and s.get("duration")]
        actual = self.get_duration(audio_path)
        if not durations or actual is None:
            return  # 有些容器（例如 mkv）沒有標示各串流的長度，無從比較
        expected = min(durations)  # 多音軌時由 ffmpeg 選軌，跟最短的比才不會誤擋
        if actual < expected * 0.9:
            raise InputFileError(
                f"輸入檔損壞或不完整：聲音應有 {expected:.0f} 秒，只讀得到 {actual:.0f} 秒")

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

    def get_duration(self, video_path: Path) -> Optional[float]:
        """影片長度（秒）；讀不到回傳 None"""
        try:
            return float(self.get_video_info(video_path)["format"]["duration"])
        except (KeyError, TypeError, ValueError):
            return None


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