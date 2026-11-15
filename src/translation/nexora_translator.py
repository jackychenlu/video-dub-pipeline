#!/usr/bin/env python3
"""
Nexora Translator - 透過 nexora-core /v1/chat/completions 翻譯字幕
支援術語表（config/glossary.yaml）、雙語對照、依編號對回片段
"""

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp
import yaml

logger = logging.getLogger(__name__)

_LINE_RE = re.compile(r"^\s*\[(\d+)\]\s*(.*)$")

_DEFAULT_PROMPT = """你是專業字幕翻譯專家。請將以下逐句內容翻譯為 {target_lang}。
每行格式：`[編號] 原文|||譯文`，不得增減行數，只輸出翻譯結果。

術語表：
{glossary}

待翻譯內容：
{source_text}"""


class TranslationError(RuntimeError):
    """nexora-core 翻譯失敗"""


def load_glossary(path: Path, limit: int = 100) -> str:
    """讀術語表 YAML，依 priority 由高到低取前 limit 筆"""
    if not path.exists():
        return "（無術語表）"
    entries = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    terms = [t for t in entries if t.get("enabled", True)]
    terms.sort(key=lambda t: t.get("priority", 0), reverse=True)
    if not terms:
        return "（無術語表）"
    return "\n".join(
        f"- {t['source']} → {t['target']} [{t.get('lang_pair', 'en-zh')}]" for t in terms[:limit]
    )


def parse_translation(translated: str, segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把 `[i] 原文|||譯文` 依編號對回片段；缺漏的片段譯文留空"""
    by_index: Dict[int, str] = {}
    for line in translated.splitlines():
        m = _LINE_RE.match(line)
        if not m:
            continue
        body = m.group(2)
        target = body.split("|||", 1)[1] if "|||" in body else body
        by_index[int(m.group(1))] = target.strip()

    result = []
    for i, seg in enumerate(segments):
        new_seg = dict(seg)
        source = seg.get("text", "").strip()
        target = by_index.get(i, "")
        new_seg["target_text"] = target
        new_seg["bilingual_text"] = f"{source}\n{target}" if target else source
        result.append(new_seg)
    return result


class NexoraTranslator:
    """nexora-core 翻譯客戶端（OpenAI 相容 API）"""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:32080",
        model: str = "smart",
        api_key: Optional[str] = None,
        glossary_path: Path = Path("config/glossary.yaml"),
        prompt_path: Path = Path("prompts/translation.txt"),
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.glossary_path = Path(glossary_path)
        self._prompt_template = (
            prompt_path.read_text(encoding="utf-8") if prompt_path.exists() else _DEFAULT_PROMPT
        )
        self._session: Optional[aiohttp.ClientSession] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300))
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def translate(self, text: str, target_lang: str = "zh-TW", use_glossary: bool = True) -> str:
        glossary = load_glossary(self.glossary_path) if use_glossary else "（無術語表）"
        prompt = self._prompt_template.format(
            target_lang=target_lang, glossary=glossary, source_text=text
        )
        return await self._call_nexora(prompt)

    async def translate_segments(
        self, segments: List[Dict[str, Any]], target_lang: str = "zh-TW", batch_size: int = 60
    ) -> List[Dict[str, Any]]:
        """分批翻譯字幕片段，保留時間軸；某批缺譯文會重試一次，仍缺就報錯"""
        result: List[Dict[str, Any]] = []
        for offset in range(0, len(segments), batch_size):
            batch = segments[offset:offset + batch_size]
            result.extend(await self._translate_batch(batch, offset, target_lang))
        return result

    async def _translate_batch(
        self, batch: List[Dict[str, Any]], offset: int, target_lang: str, attempts: int = 2
    ) -> List[Dict[str, Any]]:
        # 編號從 0 起算，讓模型看到的編號跟 parse_translation 對回的位置一致
        source_text = "\n".join(f"[{i}] {seg.get('text', '').strip()}" for i, seg in enumerate(batch))
        missing: List[int] = []
        for attempt in range(1, attempts + 1):
            translated = await self.translate(source_text, target_lang)
            parsed = parse_translation(translated, batch)
            missing = [
                offset + i for i, (s, r) in enumerate(zip(batch, parsed))
                if s.get("text", "").strip() and not r["target_text"]
            ]
            if not missing:
                return parsed
            logger.warning(f"第 {attempt} 次翻譯缺 {len(missing)} 段譯文（片段 {missing[:5]}…）")
        raise TranslationError(f"片段 {offset}–{offset + len(batch) - 1} 重試後仍缺 {len(missing)} 段譯文")

    async def _call_nexora(self, prompt: str) -> str:
        session = await self._get_session()
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "你是專業字幕翻譯專家，只輸出翻譯結果。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.3,
            "max_tokens": 8192,
            "stream": False,
        }
        async with session.post(
            f"{self.base_url}/v1/chat/completions", headers=headers, json=payload
        ) as resp:
            if resp.status != 200:
                raise TranslationError(f"nexora-core 翻譯失敗 ({resp.status}): {await resp.text()}")
            data = await resp.json()
        content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        if not content.strip():
            raise TranslationError("nexora-core 回傳空內容")
        return content.strip()


if __name__ == "__main__":
    import argparse
    import asyncio

    from src.config import GLOSSARY_PATH, settings

    parser = argparse.ArgumentParser(description="nexora-core 翻譯測試")
    parser.add_argument("text", help="待翻譯文字")
    parser.add_argument("--lang", default="zh-TW", help="目標語言")
    args = parser.parse_args()

    async def run():
        translator = NexoraTranslator(
            settings.nexora_base_url, settings.nexora_model, settings.nexora_api_key, GLOSSARY_PATH
        )
        try:
            print(await translator.translate(f"[0] {args.text}", target_lang=args.lang))
        finally:
            await translator.close()

    asyncio.run(run())
