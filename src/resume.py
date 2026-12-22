#!/usr/bin/env python3
"""
續跑用的暫存：保存 ASR、翻譯與各段 TTS 的結果，失敗後重新執行時不必重新呼叫 API

每支影片、每個目標語言一個目錄（以影片內容的 SHA-256 命名），檔名含所有會影響結果的輸入的雜湊。
輸入檔、目標語言、模型或其他設定改變時雜湊跟著改變，舊結果自然不會被用到。
"""

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)


def file_sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class ResumeCache:
    def __init__(self, root: Path, input_path: Path, target_lang: str):
        safe_lang = re.sub(r"[^A-Za-z0-9_-]", "_", target_lang)
        self.dir = Path(root) / f"{file_sha256(input_path)[:32]}-{safe_lang}"

    def _path(self, step: str, inputs: dict, suffix: str) -> Path:
        key = json.dumps(inputs, ensure_ascii=False, sort_keys=True)
        return self.dir / f"{step}-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:32]}{suffix}"

    def load_bytes(self, step: str, inputs: dict, suffix: str = ".bin") -> Optional[bytes]:
        try:
            return self._path(step, inputs, suffix).read_bytes()
        except FileNotFoundError:
            return None

    def save_bytes(self, step: str, inputs: dict, data: bytes, suffix: str = ".bin"):
        """先寫暫存檔再改名，寫到一半中斷也不會留下壞掉的結果"""
        self.dir.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.dir, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, self._path(step, inputs, suffix))
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def load_json(self, step: str, inputs: dict) -> Any:
        data = self.load_bytes(step, inputs, ".json")
        if data is None:
            return None
        try:
            return json.loads(data)
        except ValueError:
            logger.warning(f"  {step} 的暫存結果損壞，重新執行")
            return None

    def save_json(self, step: str, inputs: dict, value: Any):
        self.save_bytes(step, inputs, json.dumps(value, ensure_ascii=False).encode("utf-8"), ".json")

    def clear(self):
        shutil.rmtree(self.dir, ignore_errors=True)
