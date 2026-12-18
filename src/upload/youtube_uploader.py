#!/usr/bin/env python3
"""
YouTube Uploader - YouTube Data API v3 上傳模組
支援 OAuth 2.0、斷點續傳、自動重試
"""

import asyncio
import os
import json
import logging
from pathlib import Path
from typing import Optional, Dict, Any
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)

# YouTube API 範圍
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


class YouTubeUploader:
    """YouTube 上傳器"""

    def __init__(
        self,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        redirect_uri: str = "http://localhost:8080/oauth2callback",
        token_path: str = "./tokens/youtube_token.json"
    ):
        self.client_id = client_id or os.getenv("YOUTUBE_CLIENT_ID")
        self.client_secret = client_secret or os.getenv("YOUTUBE_CLIENT_SECRET")
        self.redirect_uri = redirect_uri or os.getenv("YOUTUBE_REDIRECT_URI")
        self.token_path = Path(token_path or os.getenv("YOUTUBE_TOKEN_PATH", "./tokens/youtube_token.json"))
        self.token_path.parent.mkdir(parents=True, exist_ok=True)

        self._service = None

    def _get_credentials(self):
        """取得/重新整理 OAuth 憑證"""
        creds = None

        # 讀取現有 token
        if self.token_path.exists():
            try:
                with open(self.token_path, encoding="utf-8") as f:
                    creds = Credentials.from_authorized_user_info(json.load(f), SCOPES)
            except (ValueError, KeyError):
                logger.warning("token 檔格式不符（舊版 pickle？），將重新授權")
                creds = None

        # 憑證無效或過期 → 重新授權
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                logger.info("重新整理 YouTube OAuth token...")
                creds.refresh(Request())
            else:
                logger.info("啟動 OAuth 授權流程...")
                if not self.client_id or not self.client_secret:
                    raise ValueError("缺少 YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET")

                flow = InstalledAppFlow.from_client_config(
                    {
                        "installed": {
                            "client_id": self.client_id,
                            "client_secret": self.client_secret,
                            "redirect_uris": [self.redirect_uri],
                            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                            "token_uri": "https://oauth2.googleapis.com/token"
                        }
                    },
                    SCOPES
                )
                creds = flow.run_local_server(port=8080, open_browser=True)

            # 儲存 token
            with open(self.token_path, "w", encoding="utf-8") as f:
                f.write(creds.to_json())
            try:
                os.chmod(self.token_path, 0o600)
            except OSError:
                pass

        return creds

    def _get_service(self):
        """取得 YouTube API 服務物件"""
        if self._service is None:
            creds = self._get_credentials()
            self._service = build("youtube", "v3", credentials=creds)
        return self._service

    async def upload(
        self,
        video_path: Path,
        title: str,
        description: str = "",
        tags: list = None,
        category_id: str = "28",  # Science & Technology
        privacy_status: str = "private",  # private, unlisted, public
        language: str = "zh-TW",
        default_audio_language: str = "zh-TW",
        made_for_kids: bool = False,
        notify_subscribers: bool = False
    ) -> Dict[str, Any]:
        """
        上傳影片

        Returns:
            {"video_id": "...", "url": "https://youtu.be/...", "status": "uploaded"}
        """
        service = self._get_service()

        # 檔案大小檢查
        file_size = video_path.stat().st_size
        if file_size > 256 * 1024 * 1024 * 1024:  # 256GB
            raise ValueError("檔案過大")

        # 準備上傳內文
        body = {
            "snippet": {
                "title": title[:100],  # 標題上限 100 字元
                "description": description[:5000],
                "tags": tags or [],
                "categoryId": category_id,
                "defaultLanguage": language,
                "defaultAudioLanguage": default_audio_language
            },
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": made_for_kids,
                "publishAt": None  # 定時發布可設定 ISO 8601 時間
            }
        }

        # 媒體上傳（斷點續傳）
        media = MediaFileUpload(
            str(video_path),
            mimetype="video/mp4",
            resumable=True,
            chunksize=1024 * 1024 * 8  # 8MB 分片
        )

        request = service.videos().insert(
            part=",".join(body.keys()),
            body=body,
            media_body=media,
            notifySubscribers=notify_subscribers
        )

        logger.info(f"開始上傳: {video_path.name} ({file_size / 1024 / 1024:.1f} MB)")

        response = None
        error = None
        retry_count = 0
        max_retries = 3

        while response is None:
            try:
                # googleapiclient 是同步 I/O，丟到執行緒避免卡住事件迴圈
                status, response = await asyncio.to_thread(request.next_chunk)
                if status:
                    progress = int(status.progress() * 100)
                    logger.info(f"  上傳進度: {progress}%")
            except HttpError as e:
                error = e
                if e.resp.status in (500, 502, 503, 504) and retry_count < max_retries:
                    retry_count += 1
                    logger.warning(f"  伺服器錯誤 ({e.resp.status})，重試 {retry_count}/{max_retries}...")
                    continue
                raise
            except Exception as e:
                error = e
                if retry_count < max_retries:
                    retry_count += 1
                    logger.warning(f"  上傳錯誤: {e}，重試 {retry_count}/{max_retries}...")
                    continue
                raise

        if "id" in response:
            video_id = response["id"]
            url = f"https://youtu.be/{video_id}"
            logger.info(f"上傳成功: {url}")
            return {
                "video_id": video_id,
                "url": url,
                "status": "uploaded",
                "title": title
            }
        else:
            raise RuntimeError(f"上傳失敗，無 video_id: {response}")

    async def set_thumbnail(self, video_id: str, image_path: Path) -> bool:
        """設定縮圖"""
        service = self._get_service()
        try:
            service.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(image_path), mimetype="image/jpeg")
            ).execute()
            logger.info(f"縮圖設定完成: {video_id}")
            return True
        except HttpError as e:
            logger.error(f"設定縮圖失敗: {e}")
            return False

    async def update_video(
        self,
        video_id: str,
        title: Optional[str] = None,
        description: Optional[str] = None,
        tags: Optional[list] = None,
        privacy_status: Optional[str] = None
    ) -> Dict[str, Any]:
        """更新影片資訊"""
        service = self._get_service()

        # 先取得現有資料
        video = service.videos().list(part="snippet,status", id=video_id).execute()
        if not video["items"]:
            raise ValueError(f"找不到影片: {video_id}")

        snippet = video["items"][0]["snippet"]
        status = video["items"][0]["status"]

        if title is not None:
            snippet["title"] = title[:100]
        if description is not None:
            snippet["description"] = description[:5000]
        if tags is not None:
            snippet["tags"] = tags
        if privacy_status is not None:
            status["privacyStatus"] = privacy_status

        result = service.videos().update(
            part="snippet,status",
            body={"id": video_id, "snippet": snippet, "status": status}
        ).execute()

        return result

    async def get_video_status(self, video_id: str) -> Dict[str, Any]:
        """查詢影片狀態"""
        service = self._get_service()
        result = service.videos().list(
            part="status,snippet,statistics",
            id=video_id
        ).execute()

        if not result["items"]:
            return {"error": "not_found"}

        item = result["items"][0]
        return {
            "video_id": video_id,
            "title": item["snippet"]["title"],
            "privacy_status": item["status"]["privacyStatus"],
            "upload_status": item["status"]["uploadStatus"],
            "view_count": item["statistics"].get("viewCount", 0),
            "like_count": item["statistics"].get("likeCount", 0),
            "comment_count": item["statistics"].get("commentCount", 0)
        }


# 便利函數
async def upload_video(
    video_path: Path,
    title: str,
    **kwargs
) -> Dict[str, Any]:
    uploader = YouTubeUploader()
    return await uploader.upload(video_path, title, **kwargs)


if __name__ == "__main__":
    import argparse
    import asyncio

    parser = argparse.ArgumentParser(description="YouTube 上傳測試")
    parser.add_argument("video", help="影片檔案")
    parser.add_argument("--title", required=True, help="標題")
    parser.add_argument("--description", default="", help="描述")
    parser.add_argument("--privacy", default="private", choices=["private", "unlisted", "public"])
    args = parser.parse_args()

    async def run():
        result = await upload_video(
            Path(args.video),
            args.title,
            description=args.description,
            privacy_status=args.privacy
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))

    asyncio.run(run())