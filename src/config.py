#!/usr/bin/env python3
"""
Configuration - 統一設定載入（config/.env 與環境變數）
"""

from pathlib import Path
from typing import Literal, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# config/.env.example 裡上傳憑證的範例值；沒改過就等於沒設定
PLACEHOLDER_CREDENTIALS = {
    "your_client_id.apps.googleusercontent.com", "your_client_secret",
    "SESSDATA=xxx; bili_jct=xxx; DedeUserID=xxx", "your_bili_jct_value",
}


class Settings(BaseSettings):
    """環境變數設定"""

    model_config = SettingsConfigDict(
        env_file="config/.env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    # OpenAI 相容 API：翻譯、ASR、TTS 都走同一個端點
    api_base_url: str = Field(default="https://api.openai.com", alias="API_BASE_URL")
    api_key: Optional[str] = Field(default=None, alias="API_KEY")
    chat_model: str = Field(default="gpt-4o-mini", alias="CHAT_MODEL")
    asr_model: str = Field(default="whisper-1", alias="ASR_MODEL")
    tts_model: str = Field(default="tts-1", alias="TTS_MODEL")
    tts_voice: str = Field(default="alloy", alias="TTS_VOICE")
    api_max_retries: int = Field(default=3, ge=0, alias="API_MAX_RETRIES")
    api_retry_max_wait: float = Field(default=60.0, ge=0, alias="API_RETRY_MAX_WAIT")

    # 本機狀態（任務進度、上傳紀錄）
    database_url: str = Field(default="sqlite:///data/video_dub.db", alias="DATABASE_URL")
    cache_dir: str = Field(default="data/cache", alias="CACHE_DIR")
    glossary_path: str = Field(default="config/glossary.yaml", alias="GLOSSARY_PATH")

    # YouTube
    youtube_client_id: Optional[str] = Field(default=None, alias="YOUTUBE_CLIENT_ID")
    youtube_client_secret: Optional[str] = Field(default=None, alias="YOUTUBE_CLIENT_SECRET")
    youtube_redirect_uri: str = Field(default="http://localhost:8080/oauth2callback", alias="YOUTUBE_REDIRECT_URI")
    youtube_token_path: str = Field(default="./tokens/youtube_token.json", alias="YOUTUBE_TOKEN_PATH")

    # Bilibili
    bilibili_cookie: Optional[str] = Field(default=None, alias="BILIBILI_COOKIE")
    bilibili_csrf: Optional[str] = Field(default=None, alias="BILIBILI_CSRF")
    bilibili_copyright: Literal["original", "repost"] = Field(default="original", alias="BILIBILI_COPYRIGHT")
    bilibili_source: str = Field(default="", alias="BILIBILI_SOURCE")

    @field_validator("youtube_client_id", "youtube_client_secret", "bilibili_cookie", "bilibili_csrf")
    @classmethod
    def _ignore_placeholder(cls, value: Optional[str]) -> Optional[str]:
        return None if value in PLACEHOLDER_CREDENTIALS else value

    # 處理參數
    default_target_lang: str = Field(default="zh-TW", alias="DEFAULT_TARGET_LANG")
    ffmpeg_hard_subtitles: bool = Field(default=False, alias="FFMPEG_HARD_SUBTITLES")
    ffmpeg_video_codec: str = Field(default="libx264", alias="FFMPEG_VIDEO_CODEC")
    translate_batch_size: int = Field(default=60, alias="TRANSLATE_BATCH_SIZE")
    tts_fit_threshold: float = Field(default=1.1, ge=1.0, alias="TTS_FIT_THRESHOLD")
    tts_max_speed: float = Field(default=1.5, ge=1.0, le=4.0, alias="TTS_MAX_SPEED")

    background_volume: float = Field(default=0.0, ge=0.0, le=1.0, alias="BACKGROUND_VOLUME")
    keep_original_audio: bool = Field(default=False, alias="KEEP_ORIGINAL_AUDIO")

    # 目錄
    input_dir: str = Field(default="./videos/input", alias="INPUT_DIR")
    output_dir: str = Field(default="./videos/output", alias="OUTPUT_DIR")


settings = Settings()

DATABASE_URL = settings.database_url
GLOSSARY_PATH = Path(settings.glossary_path)
