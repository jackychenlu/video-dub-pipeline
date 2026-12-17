#!/bin/bash
# Video Dub Pipeline - 環境準備（Git Bash／Linux）
set -e
cd "$(dirname "${BASH_SOURCE[0]}")"

command -v ffmpeg >/dev/null || { echo "找不到 ffmpeg，請先安裝並加入 PATH"; exit 1; }

if [ ! -d .venv ]; then
    echo "建立 Python 3.14 虛擬環境..."
    if command -v py >/dev/null; then py -3.14 -m venv .venv; else python3.14 -m venv .venv; fi
fi
PY=.venv/bin/python
[ -x "$PY" ] || PY=.venv/Scripts/python
"$PY" -m pip install -q -r requirements.txt

if [ ! -f config/.env ]; then
    cp config/.env.example config/.env
    echo "已建立 config/.env，請填入 API_KEY 與上傳憑證"
fi

mkdir -p videos/input videos/output logs tokens

echo ""
echo "完成。請在 config/.env 填入 API_BASE_URL / API_KEY（OpenAI 相容 API）與上傳憑證。"
echo "  單次處理: $PY -m src.pipeline --input videos/input --upload youtube,bilibili"
echo "  目錄監控: $PY scripts/watch_folder.py --upload youtube,bilibili"
