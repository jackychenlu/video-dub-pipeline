#!/usr/bin/env python3
"""
API 呼叫的重試與退避（ASR、翻譯、TTS 共用）
"""

import asyncio
import logging
import random
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Awaitable, Callable, Optional, TypeVar

import aiohttp

logger = logging.getLogger(__name__)

T = TypeVar("T")
_sleep = asyncio.sleep  # 測試時替換，不真的等


class ApiStatusError(RuntimeError):
    """API 回應非 200；status 與 retry_after（秒）供重試判斷"""

    def __init__(self, message: str, status: Optional[int] = None, retry_after: Optional[float] = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


@dataclass(frozen=True)
class RetryPolicy:
    max_retries: int = 3      # 第一次失敗後最多再試幾次；0 = 不重試
    max_wait: float = 60.0    # 每次重試前最多等幾秒
    base_delay: float = 1.0   # 第一次重試前的等待秒數，之後每次加倍


def parse_retry_after(value: Optional[str]) -> Optional[float]:
    """Retry-After 標頭轉成秒數；支援秒數與 HTTP 日期，看不懂就回傳 None"""
    if not value:
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def is_retryable(error: Exception) -> bool:
    """只重試暫時性錯誤：408、429、5xx、連線錯誤、逾時"""
    if isinstance(error, ApiStatusError):
        return error.status is not None and (error.status in (408, 429) or error.status >= 500)
    if isinstance(error, aiohttp.ClientSSLError):
        return False  # 憑證問題重試也不會好
    return isinstance(error, (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError, asyncio.TimeoutError))


async def call_with_retry(step: str, request: Callable[[], Awaitable[T]], policy: RetryPolicy) -> T:
    """執行 request；遇到暫時性錯誤就退避重試，用完次數後丟出最後一次的錯誤"""
    attempt = 0
    while True:
        try:
            return await request()
        except Exception as e:
            if not is_retryable(e) or attempt >= policy.max_retries:
                raise
            reason = f"HTTP {e.status}" if isinstance(e, ApiStatusError) else (str(e) or type(e).__name__)
            retry_after = getattr(e, "retry_after", None)
            if retry_after is None:
                delay = min(policy.base_delay * 2 ** attempt, policy.max_wait) * random.uniform(0.5, 1.0)
            elif retry_after <= policy.max_wait:
                delay = retry_after
            else:
                # 提早重試只會再被擋，不如直接失敗
                logger.warning(f"{step} 失敗（{reason}），伺服器要求等 {retry_after:.0f} 秒，"
                               f"超過上限 {policy.max_wait:.0f} 秒，不重試")
                raise
        attempt += 1
        logger.warning(f"{step} 失敗（{reason}），{delay:.1f} 秒後第 {attempt}/{policy.max_retries} 次重試")
        await _sleep(delay)
