#!/usr/bin/env python3
"""
Bilibili Uploader - B站上傳模組
支援 Cookie 認證、分片上傳、封面上傳
注意：需使用者自備 SESSDATA、bili_jct、DedeUserID。Bilibili 未對個人開發者公開上傳 API，
以 Cookie 呼叫網頁端介面可能違反其服務條款，帳號可能被限制或封禁；使用與否及後果由使用者自行承擔。
"""

import json
import logging
import asyncio
import hashlib
import aiohttp
import aiofiles
from pathlib import Path
from typing import Optional, Dict, Any, List

from src.config import settings

logger = logging.getLogger(__name__)

# 版權類型：設定與指令列用的名稱 → Bilibili 的代碼
COPYRIGHT_TYPES = {"original": 1, "repost": 2}  # 自製、轉載


def check_copyright(copyright: int, source: str):
    """Bilibili 規定轉載要填來源；不合規定就丟 ValueError"""
    if copyright not in COPYRIGHT_TYPES.values():
        raise ValueError(f"不支援的版權類型: {copyright}（1=自製，2=轉載）")
    if copyright == COPYRIGHT_TYPES["repost"] and not source.strip():
        raise ValueError("Bilibili 投稿選擇轉載時必須填寫來源（BILIBILI_SOURCE 或 --bilibili-source）")


class BilibiliUploader:
    """Bilibili 上傳器"""

    # API 端點
    UPLOAD_PRE_URL = "https://member.bilibili.com/preupload"
    UPLOAD_CHUNK_URL = "https://upos-sz-upcdnws.bilivideo.com"
    UPLOAD_COMPLETE_URL = "https://member.bilibili.com/preupload/complete"
    VIDEO_SUBMIT_URL = "https://member.bilibili.com/x/vu/web/add"
    COVER_UPLOAD_URL = "https://member.bilibili.com/x/vu/web/cover/up"

    def __init__(
        self,
        cookie: Optional[str] = None,
        csrf: Optional[str] = None
    ):
        # 走 settings 才讀得到 config/.env；同名的環境變數仍優先
        self.cookie = cookie or settings.bilibili_cookie
        self.csrf = csrf or settings.bilibili_csrf

        if not self.cookie:
            raise ValueError("缺少 BILIBILI_COOKIE")

        # 解析 CSRF
        if not self.csrf:
            for part in self.cookie.split(";"):
                if "bili_jct" in part:
                    self.csrf = part.split("=")[1].strip()
                    break

        self.session: Optional[aiohttp.ClientSession] = None
        self._mid: Optional[int] = None  # 用戶 ID

    async def _get_session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Cookie": self.cookie,
                "Origin": "https://member.bilibili.com",
                "Referer": "https://member.bilibili.com/platform/upload/video/frame"
            }
            timeout = aiohttp.ClientTimeout(total=3600)
            self.session = aiohttp.ClientSession(headers=headers, timeout=timeout)
        return self.session

    async def close(self):
        if self.session and not self.session.closed:
            await self.session.close()

    def _get_headers(self, extra: dict = None) -> dict:
        h = {
            "X-CSRF-TOKEN": self.csrf,
            "X-CSRFTOKEN": self.csrf
        }
        if extra:
            h.update(extra)
        return h

    async def _get_mid(self) -> int:
        """取得用戶 MID"""
        if self._mid:
            return self._mid

        session = await self._get_session()
        async with session.get("https://api.bilibili.com/x/web-interface/nav", headers=self._get_headers()) as resp:
            data = await resp.json()
            if data["code"] == 0:
                self._mid = data["data"]["mid"]
                return self._mid
            raise RuntimeError(f"獲取用戶資訊失敗: {data}")

    async def upload(
        self,
        video_path: Path,
        title: str,
        description: str = "",
        tags: list = None,
        tid: int = 174,  # 科技分區
        cover_path: Optional[Path] = None,
        copyright: int = 1,  # 1=自製, 2=轉載
        source: str = "",
        dynamic: str = "",
        no_reprint: int = 1,
        open_subtitle: int = 0
    ) -> Dict[str, Any]:
        """
        上傳影片到 B站

        Returns:
            {"bvid": "...", "aid": ..., "url": "https://www.bilibili.com/video/...", "status": "uploaded"}
        """
        check_copyright(copyright, source)
        if copyright == COPYRIGHT_TYPES["repost"]:
            no_reprint = 0  # 「未經授權禁止轉載」只能由原作者聲明

        session = await self._get_session()
        mid = await self._get_mid()

        logger.info(f"開始上傳至 B站: {video_path.name}")

        # 1. 預上傳：獲取上傳憑證
        upload_info = await self._preupload(video_path)
        upos_uri = upload_info["upos_uri"]
        auth = upload_info["auth"]
        endpoint = upload_info["endpoint"]

        # 2. 分片上傳
        chunk_size = 4 * 1024 * 1024  # 4MB
        chunks = await self._upload_chunks(video_path, upos_uri, auth, endpoint, chunk_size)

        # 3. 完成上傳
        video_info = await self._complete_upload(upos_uri, auth, endpoint, chunks, video_path)

        # 4. 提交影片資訊
        result = await self._submit_video(
            video_info, title, description, tags, tid, cover_path,
            copyright, source, dynamic, no_reprint, open_subtitle
        )

        logger.info(f"B站上傳成功: {result['url']}")
        return result

    async def _preupload(self, video_path: Path) -> Dict[str, Any]:
        """預上傳：獲取上傳參數"""
        session = await self._get_session()

        file_size = video_path.stat().st_size
        # 計算 SHA256
        sha256 = hashlib.sha256()
        async with aiofiles.open(video_path, "rb") as f:
            while chunk := await f.read(8 * 1024 * 1024):
                sha256.update(chunk)
        file_sha256 = sha256.hexdigest()

        params = {
            "name": video_path.name,
            "size": file_size,
            "sha256": file_sha256,
            "profile": "ugcupos/bup",
            "mid": await self._get_mid()
        }

        async with session.post(
            self.UPLOAD_PRE_URL,
            params=params,
            headers=self._get_headers()
        ) as resp:
            data = await resp.json()
            if data["code"] != 0:
                raise RuntimeError(f"預上傳失敗: {data}")
            return data["data"]

    async def _upload_chunks(
        self,
        video_path: Path,
        upos_uri: str,
        auth: str,
        endpoint: str,
        chunk_size: int
    ) -> List[Dict[str, Any]]:
        """分片上傳"""
        session = await self._get_session()

        file_size = video_path.stat().st_size
        chunk_count = (file_size + chunk_size - 1) // chunk_size
        chunks = []

        upload_url = f"{endpoint}{upos_uri}"

        for i in range(chunk_count):
            start = i * chunk_size
            end = min(start + chunk_size, file_size)
            chunk_data = video_path.read_bytes()[start:end]

            # 計算分片 SHA256
            chunk_sha256 = hashlib.sha256(chunk_data).hexdigest()

            params = {
                "partNumber": i + 1,
                "uploadId": auth.split("uploadId=")[1].split("&")[0] if "uploadId=" in auth else "",
                "chunk": i,
                "chunks": chunk_count,
                "size": len(chunk_data),
                "sha256": chunk_sha256,
                "start": start,
                "end": end,
                "total": file_size
            }

            headers = self._get_headers({"Content-Type": "application/octet-stream"})

            # 重試機制
            for retry in range(3):
                async with session.put(
                    upload_url,
                    params=params,
                    data=chunk_data,
                    headers=headers
                ) as resp:
                    if resp.status == 200:
                        etag = resp.headers.get("ETag", "").strip('"')
                        chunks.append({
                            "partNumber": i + 1,
                            "eTag": etag,
                            "size": len(chunk_data)
                        })
                        logger.info(f"  分片 {i+1}/{chunk_count} 完成")
                        break
                    elif retry == 2:
                        raise RuntimeError(f"分片上傳失敗: {resp.status}")
                    await asyncio.sleep(2 ** retry)

        return chunks

    async def _complete_upload(
        self,
        upos_uri: str,
        auth: str,
        endpoint: str,
        chunks: List[Dict[str, Any]],
        video_path: Path
    ) -> Dict[str, Any]:
        """完成上傳，獲取視頻資訊"""
        session = await self._get_session()

        # 整理 parts
        parts = [{"partNumber": c["partNumber"], "eTag": c["eTag"]} for c in chunks]

        params = {
            "name": video_path.name,
            "size": video_path.stat().st_size,
            "upos_uri": upos_uri,
            "auth": auth,
            "endpoint": endpoint,
            "parts": json.dumps(parts),
            "biz_id": upos_uri.split("/")[-2] if "/" in upos_uri else ""
        }

        async with session.post(
            self.UPLOAD_COMPLETE_URL,
            params=params,
            headers=self._get_headers()
        ) as resp:
            data = await resp.json()
            if data["code"] != 0:
                raise RuntimeError(f"完成上傳失敗: {data}")
            return data["data"]

    async def _submit_video(
        self,
        video_info: Dict[str, Any],
        title: str,
        description: str,
        tags: list,
        tid: int,
        cover_path: Optional[Path],
        copyright: int,
        source: str,
        dynamic: str,
        no_reprint: int,
        open_subtitle: int
    ) -> Dict[str, Any]:
        """提交影片資訊"""
        session = await self._get_session()

        # 上傳封面
        cover_url = ""
        if cover_path and cover_path.exists():
            cover_url = await self._upload_cover(cover_path)

        data = {
            "copyright": copyright,
            "source": source,
            "cover": cover_url,
            "title": title[:80],
            "tid": tid,
            "tag": ",".join(tags) if tags else "",
            "desc": description,
            "desc_format_id": 0,
            "dynamic": dynamic,
            "no_reprint": no_reprint,
            "open_subtitle": open_subtitle,
            "subtitle": {"open": 0, "lan": ""},
            "videos": [{
                "filename": video_info.get("filename", ""),
                "title": title[:80],
                "desc": ""
            }],
            "csrf": self.csrf
        }

        async with session.post(
            self.VIDEO_SUBMIT_URL,
            data=data,
            headers=self._get_headers({"Content-Type": "application/x-www-form-urlencoded"})
        ) as resp:
            result = await resp.json()
            if result["code"] != 0:
                raise RuntimeError(f"提交失敗: {result}")
            bvid = result["data"]["bvid"]
            aid = result["data"]["aid"]
            return {
                "bvid": bvid,
                "aid": aid,
                "url": f"https://www.bilibili.com/video/{bvid}",
                "status": "uploaded",
                "title": title
            }

    async def _upload_cover(self, cover_path: Path) -> str:
        """上傳封面圖"""
        session = await self._get_session()

        async with aiofiles.open(cover_path, "rb") as f:
            cover_data = await f.read()

        form = aiohttp.FormData()
        form.add_field("cover", cover_data, filename=cover_path.name, content_type="image/jpeg")
        form.add_field("csrf", self.csrf)

        async with session.post(
            self.COVER_UPLOAD_URL,
            data=form,
            headers=self._get_headers()
        ) as resp:
            data = await resp.json()
            if data["code"] == 0:
                return data["data"]["url"]
            logger.warning(f"封面上傳失敗: {data}")
            return ""

    async def get_video_info(self, bvid: str) -> Dict[str, Any]:
        """查詢影片資訊"""
        session = await self._get_session()
        async with session.get(
            f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}",
            headers=self._get_headers()
        ) as resp:
            data = await resp.json()
            if data["code"] == 0:
                return data["data"]
            return {"error": data["message"]}


# 便利函數
async def upload_video(
    video_path: Path,
    title: str,
    **kwargs
) -> Dict[str, Any]:
    uploader = BilibiliUploader()
    try:
        return await uploader.upload(video_path, title, **kwargs)
    finally:
        await uploader.close()


if __name__ == "__main__":
    import argparse
    import asyncio

    parser = argparse.ArgumentParser(description="B站上傳測試")
    parser.add_argument("video", help="影片檔案")
    parser.add_argument("--title", required=True, help="標題")
    parser.add_argument("--description", default="", help="描述")
    parser.add_argument("--tags", default="", help="標籤（逗號分隔）")
    parser.add_argument("--cover", help="封面圖片")
    parser.add_argument("--copyright", choices=list(COPYRIGHT_TYPES), default="original",
                        help="original=自製，repost=轉載")
    parser.add_argument("--source", default="", help="轉載來源（選 repost 時必填）")
    args = parser.parse_args()

    async def run():
        result = await upload_video(
            Path(args.video),
            args.title,
            description=args.description,
            tags=args.tags.split(",") if args.tags else [],
            cover_path=Path(args.cover) if args.cover else None,
            copyright=COPYRIGHT_TYPES[args.copyright],
            source=args.source,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))

    asyncio.run(run())