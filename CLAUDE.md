# video-dub-pipeline

影片配音上架自動化：抽音訊 → ASR → 翻譯 → 字幕 → TTS → ffmpeg 合成 → 上傳 YouTube／Bilibili。

## 架構原則

- **模型只走 nexora-core**（`NEXORA_BASE_URL`，預設 `http://127.0.0.1:32080`）：翻譯用 `/v1/chat/completions`，
  ASR 用 `/v1/audio/transcriptions`，TTS 用 `/v1/audio/speech`。不在本機跑 WhisperX、CosyVoice 等模型，也不加其他翻譯備援
- **不用 Docker、不開服務、沒有埠**：本機批次腳本，狀態存 SQLite（`data/video_dub.db`），術語表是 `config/glossary.yaml`
- 上傳前查 `upload_records`：同一支影片、同一語言、同一平台成功過就略過，避免重複上傳

## 開發

```bash
py -3.14 -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -m pytest
```

需要 ffmpeg 在 PATH。測試用假 HTTP 伺服器，不需要 nexora-core 在跑。憑證放 `config/.env`（不進 git），範本是 `config/.env.example`。

## 跨專案共用設定

本專案的埠、技術版本等整台開發機共用的設定，集中記在 shared-runner repo
（github.com/nexora-teddy/shared-runner，clone 在與本 repo 同層的 `shared-runner` 目錄），本檔不另存副本：
`workspace/CLAUDE.md` 是索引，本專案列在 `docs/ports.md`「不套用分段規則的」、Python 版本見 `docs/tech-stack.md`。
要新增服務埠、改用伺服器型資料庫或 Docker，先照 `docs/change-process.md` 開 PR 申請，合併後才動手。
