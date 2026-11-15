#!/usr/bin/env python3
"""
Configuration - 統一設定載入（config/.env 與環境變數）
"""

from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """環境變數設定"""

    model_config = SettingsConfigDict(
        env_file="config/.env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    # nexora-core：翻譯、ASR、TTS 都走這裡（OpenAI 相容 API）
    nexora_base_url: str = Field(default="http://127.0.0.1:32080", alias="NEXORA_BASE_URL")
    nexora_api_key: Optional[str] = Field(default=None, alias="NEXORA_API_KEY")
    nexora_model: str = Field(default="smart", alias="NEXORA_MODEL")
    nexora_asr_model: str = Field(default="whisper-large-v3", alias="NEXORA_ASR_MODEL")
    nexora_tts_model: str = Field(default="tts", alias="NEXORA_TTS_MODEL")
    nexora_tts_voice: str = Field(default="default", alias="NEXORA_TTS_VOICE")

    # 本機狀態（任務進度、上傳紀錄）
    database_url: str = Field(default="sqlite:///data/video_dub.db", alias="DATABASE_URL")
    glossary_path: str = Field(default="config/glossary.yaml", alias="GLOSSARY_PATH")

    # YouTube
    youtube_client_id: Optional[str] = Field(default=None, alias="YOUTUBE_CLIENT_ID")
    youtube_client_secret: Optional[str] = Field(default=None, alias="YOUTUBE_CLIENT_SECRET")
    youtube_redirect_uri: str = Field(default="http://localhost:8080/oauth2callback", alias="YOUTUBE_REDIRECT_URI")
    youtube_token_path: str = Field(default="./tokens/youtube_token.json", alias="YOUTUBE_TOKEN_PATH")

    # Bilibili
    bilibili_cookie: Optional[str] = Field(default=None, alias="BILIBILI_COOKIE")
    bilibili_csrf: Optional[str] = Field(default=None, alias="BILIBILI_CSRF")

    # 處理參數
    default_target_lang: str = Field(default="zh-TW", alias="DEFAULT_TARGET_LANG")
    ffmpeg_hard_subtitles: bool = Field(default=False, alias="FFMPEG_HARD_SUBTITLES")
    ffmpeg_video_codec: str = Field(default="libx264", alias="FFMPEG_VIDEO_CODEC")
    translate_batch_size: int = Field(default=60, alias="TRANSLATE_BATCH_SIZE")

    # 目錄
    input_dir: str = Field(default="./videos/input", alias="INPUT_DIR")
    output_dir: str = Field(default="./videos/output", alias="OUTPUT_DIR")


settings = Settings()

DATABASE_URL = settings.database_url
GLOSSARY_PATH = Path(settings.glossary_path)
