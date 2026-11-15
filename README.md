# video-dub-pipeline

影片配音上架自動化：把外語影片轉成帶雙語字幕、中文配音的版本，並上傳 YouTube／Bilibili。

ASR、翻譯、TTS 全部呼叫 [nexora-core](https://github.com/nexora-teddy/nexora-core)（OpenAI 相容 API），本機不跑模型、不用 GPU、不用 Docker。

## 流程

```
videos/input/*.mp4
  │ ffmpeg 抽音訊（16kHz 單聲道 mp3）
  ▼
nexora-core /v1/audio/transcriptions   ── 逐段時間軸
  ▼
nexora-core /v1/chat/completions       ── 套用 config/glossary.yaml 術語表，依編號對回片段
  ▼
雙語字幕 .srt／.ass
  ▼
nexora-core /v1/audio/speech           ── 逐段合成，依字幕起始時間排到時間軸
  ▼
ffmpeg 合成（軟字幕或燒錄硬字幕）→ videos/output/
  ▼
YouTube（OAuth）／Bilibili（Cookie＋CSRF）── 成功紀錄存 SQLite，同影片同語言不重複上傳
```

> 語音轉文字走 nexora-core 的 `asr` 別名（Groq Whisper）。文字轉語音的 `tts` 別名在 nexora-core 沒有預設路由（沒有免費又支援中文的供應商），
> 要先在 nexora-core 管理後台加 SPEECH 路由，並把 `NEXORA_TTS_VOICE` 設成該供應商的音色；沒設時 TTS 步驟回 503 讓任務失敗。

## 需求

- Python 3.14
- ffmpeg（在 PATH；預設 `libx264` 編碼，有 NVIDIA 顯卡可設 `FFMPEG_VIDEO_CODEC=h264_nvenc` 加速）
- nexora-core 運行中（預設 `http://127.0.0.1:32080`）與一把 API key

## 安裝

```bash
start.bat        # Windows
./start.sh       # Git Bash／Linux
```

腳本會建 `.venv`、安裝依賴、從 `config/.env.example` 建立 `config/.env`。接著在 `config/.env` 填：

| 變數 | 說明 |
|------|------|
| `NEXORA_API_KEY` | nexora-core 管理後台 `/admin/` 建立的 key |
| `NEXORA_MODEL` | 翻譯用模型，預設 `smart` |
| `NEXORA_ASR_MODEL`、`NEXORA_TTS_MODEL`、`NEXORA_TTS_VOICE` | 語音模型（預設 nexora-core 的 `asr`、`tts` 別名）與音色 |
| `YOUTUBE_*` | 見 [docs/YOUTUBE_API_SETUP.md](docs/YOUTUBE_API_SETUP.md) |
| `BILIBILI_COOKIE`、`BILIBILI_CSRF` | 見 [docs/BILIBILI_API_SETUP.md](docs/BILIBILI_API_SETUP.md) |

## 使用

```bash
# 處理目錄內所有影片（或指定單一檔案）
.venv/Scripts/python -m src.pipeline --input videos/input --lang zh-TW --upload youtube,bilibili

# 監控目錄，新影片寫入完成後自動處理
.venv/Scripts/python scripts/watch_folder.py --upload youtube,bilibili

# 單步測試
.venv/Scripts/python -m src.translation.nexora_translator "Hello world"
.venv/Scripts/python -m src.nexora.audio_client asr sample.mp3
.venv/Scripts/python -m src.nexora.audio_client tts "測試語音合成" --out test.wav
```

輸出在 `videos/output/`：`<名稱>.zh-TW.mp4`、`.srt`、`.ass`、`<名稱>.dub.wav`。任務進度與上傳紀錄在 `data/video_dub.db`。

## 術語表

編輯 `config/glossary.yaml`，`priority` 越大越優先，提示詞取前 100 筆；`enabled: false` 暫停套用。

```yaml
- source: "RAG"
  target: "RAG"
  lang_pair: en-zh
  context: "檢索增強生成"
  priority: 100
```

## 專案結構

```
config/            .env.example、glossary.yaml
prompts/           translation.txt（翻譯提示詞）
src/pipeline.py    主管線
src/nexora/        nexora-core 語音客戶端（ASR、TTS）
src/translation/   nexora-core 翻譯
src/video/         ffmpeg 抽音訊、合成
src/upload/        YouTube、Bilibili 上傳
src/db/            SQLite：任務、上傳紀錄
scripts/watch_folder.py 目錄監控
tests/             單元測試（假 HTTP 伺服器，不需要 nexora-core）
```

## 測試

```bash
.venv/Scripts/python -m pytest
```

## 授權

MIT License
