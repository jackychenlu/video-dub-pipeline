@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ========================================
echo   Video Dub Pipeline - 環境準備 (Windows)
echo ========================================

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [X] 找不到 ffmpeg，請先安裝並加入 PATH
    exit /b 1
)

if not exist .venv (
    echo 建立 Python 3.14 虛擬環境...
    py -3.14 -m venv .venv || exit /b 1
)
.venv\Scripts\python -m pip install -q -r requirements.txt || exit /b 1

if not exist config\.env (
    copy config\.env.example config\.env >nul
    echo 已建立 config\.env，請填入 API_KEY 與上傳憑證
)

if not exist videos\input mkdir videos\input
if not exist videos\output mkdir videos\output
if not exist logs mkdir logs
if not exist tokens mkdir tokens

echo.
echo 完成。請在 config\.env 填入 API_BASE_URL / API_KEY（OpenAI 相容 API）與上傳憑證。
echo   單次處理: .venv\Scripts\python -m src.pipeline --input videos\input --upload youtube,bilibili
echo   目錄監控: .venv\Scripts\python scripts\watch_folder.py --upload youtube,bilibili
