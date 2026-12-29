<div align="center">

<h1>video-dub-pipeline 🎙️</h1>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.14-3776ab?style=for-the-badge" alt="python: 3.14">
  <img src="https://img.shields.io/badge/%E8%AA%9E%E9%9F%B3%E5%92%8C%E7%BF%BB%E8%AD%AF-%E4%BB%BB%E4%BD%95%20OpenAI%20%E7%9B%B8%E5%AE%B9%20API-1c2620?style=for-the-badge" alt="語音和翻譯: 任何 OpenAI 相容 API">
  <img src="https://img.shields.io/badge/GPU-%E4%B8%8D%E7%94%A8-2c7a4b?style=for-the-badge" alt="GPU: 不用">
  <img src="https://img.shields.io/badge/%E6%8E%88%E6%AC%8A-MIT-30363d?style=for-the-badge" alt="授權: MIT">
</p>

把外語影片變成<b>雙語字幕、中文配音</b>的版本，<br>
並上傳 YouTube／Bilibili。

<br>

![成品的畫面：影片下方燒錄了英文和中文兩行字幕](docs/images/subtitles.png)

<i>這張圖的影片、台詞和 API 回應都是示範用的，API 是本機的假伺服器，沒有用到真的語音模型。</i>

</div>

語音辨識、翻譯、語音合成全部呼叫 OpenAI 相容 API（`/v1/audio/transcriptions`、`/v1/chat/completions`、`/v1/audio/speech`），本機不跑模型、不用 GPU、不用 Docker。任何提供上述端點的服務（OpenAI 或其他相容供應商、自架閘道）都可以，在 `config/.env` 設定 base URL、model 與 api key 即可。

## 功能特色 🎯

- [x] **雙語字幕**：`.srt`、`.ass`，軟字幕或直接燒在畫面上
- [x] **中文配音**，太長的段落會自動加快語速，不會截斷
- [x] **配音前可以先校稿**，改好再合成
- [x] **保留原片聲音**：墊在配音底下，或另存一條音軌
- [x] **失敗可以續跑**，已完成的步驟不再呼叫 API
- [x] **監控資料夾**，放進新影片就自動處理
- [x] **只有聲音的檔案**（例如 Podcast）也能處理
- [x] **上傳 YouTube、Bilibili**，同影片同語言不重複上傳
- [x] **術語表**，專有名詞翻得一致

## 運作方式 🧭

```mermaid
flowchart TD
    A["videos/input/*.mp4"] -->|"ffmpeg 抽音訊"| B["語音辨識<br>逐段時間軸"]
    B --> C["翻譯<br>套用術語表"]
    C --> S["雙語字幕<br>.srt、.ass"]
    C -.->|"--review"| R["校稿檔<br>你改好再繼續"]
    R -.->|"--use-review"| S
    R -.->|"--use-review"| D
    C --> D["語音合成<br>照字幕時間排好"]
    S --> M["ffmpeg 合成<br>videos/output/"]
    D --> M
    M --> Y["YouTube<br>OAuth"]
    M --> L["Bilibili<br>Cookie"]
    Y --> Q["SQLite<br>上傳紀錄，不重複"]
    L --> Q
```

> 供應商需同時支援 chat、transcriptions 與 speech 三種端點，且 TTS 音色要支援目標語言；某個端點沒開通或模型不存在時，該步驟會直接失敗。模型名稱依供應商而定，改 `config/.env` 對應變數即可。

## 環境需求 📦

| 需要 | 用途 |
| :-- | :-- |
| Python 3.14 | 執行 |
| ffmpeg（在 PATH） | 抽音訊與合成。預設 `libx264` 編碼，有 NVIDIA 顯卡可設 `FFMPEG_VIDEO_CODEC=h264_nvenc` 加速 |
| OpenAI 相容 API 端點與一把 API key | 語音辨識、翻譯、語音合成 |
| YouTube 或 Bilibili 的憑證 | 只有要上傳時才需要 |

## 安裝 🚀

```bash
git clone https://github.com/jackychenlu/video-dub-pipeline.git
cd video-dub-pipeline
start.bat        # Windows
./start.sh       # Git Bash／Linux
```

腳本會建 `.venv`、安裝依賴、從 `config/.env.example` 建立 `config/.env`。接著在 `config/.env` 填：

| 變數 | 說明 |
|------|------|
| `API_BASE_URL` | OpenAI 相容 API 的根位址（不含 `/v1`），預設 `https://api.openai.com` |
| `API_KEY` | 該服務的 API key |
| `CHAT_MODEL` | 翻譯用模型，預設 `gpt-4o-mini` |
| `ASR_MODEL`、`TTS_MODEL`、`TTS_VOICE` | 語音轉文字／文字轉語音模型與音色，預設 `whisper-1`、`tts-1`、`alloy` |
| `API_MAX_RETRIES`、`API_RETRY_MAX_WAIT` | API 暫時失敗（408、429、5xx、連線中斷、逾時）時的重試次數與每次最長等待秒數，預設 3 次、60 秒 |
| `YOUTUBE_*` | 見 [docs/YOUTUBE_API_SETUP.md](docs/YOUTUBE_API_SETUP.md) |
| `BILIBILI_COOKIE`、`BILIBILI_CSRF` | 見 [docs/BILIBILI_API_SETUP.md](docs/BILIBILI_API_SETUP.md) |
| `BILIBILI_COPYRIGHT`、`BILIBILI_SOURCE` | 投稿標為自製（`original`，預設）或轉載（`repost`，須填來源），見 [如何選擇](docs/BILIBILI_API_SETUP.md#自製或轉載) |

## 使用 🎮

下面是 Windows 的路徑。在 Linux 上，請把 `.venv/Scripts/python` 換成 `.venv/bin/python`。

```bash
# 處理目錄內所有影片（或指定單一檔案）
.venv/Scripts/python -m src.pipeline --input videos/input --lang zh-TW --upload youtube,bilibili

# 保留原片的音樂與環境音，墊在配音底下（0～1）
.venv/Scripts/python -m src.pipeline --input videos/input --background-volume 0.3

# 監控目錄，新影片寫入完成後自動處理
.venv/Scripts/python scripts/watch_folder.py --upload youtube,bilibili

# 單步測試
.venv/Scripts/python -m src.translation.translator "Hello world"
.venv/Scripts/python -m src.audio.audio_client asr sample.mp3
.venv/Scripts/python -m src.audio.audio_client tts "測試語音合成" --out test.wav
```

開始前會先檢查輸入檔：損壞或不完整、或沒有聲音的檔案會直接標為失敗，不會呼叫 API。

只有聲音的檔案（例如 Podcast 的 mp3、m4a）也可以處理，但只輸出配音 `.dub.wav` 與字幕 `.srt`、`.ass`，不合成影片，也不上傳。
這類檔案請用 `--input` 直接指定；指定目錄或目錄監控時，只會挑影片副檔名的檔案。

多支影片處理完會列出每支的結果；有任何一支失敗、上傳失敗，或目錄裡沒有影片時，結束碼為 1。

輸出在 `videos/output/`：`<名稱>.zh-TW.mp4`、`.srt`、`.ass`、`<名稱>.dub.wav`。任務進度與上傳紀錄在 `data/video_dub.db`。

## 配音前先校稿 ✍️

機器翻譯難免有錯。先停在翻譯，改好再配音：

```bash
# 1. 只做到翻譯，產生 videos/output/<名稱>.zh-TW.review.srt
.venv/Scripts/python -m src.pipeline --input videos/input/demo.mp4 --review

# 2. 用文字或字幕編輯器改校稿檔，再用它配音；不會再呼叫 ASR 與翻譯 API
.venv/Scripts/python -m src.pipeline --input videos/input/demo.mp4 --use-review --upload youtube
```

```
12
00:00:41,200 --> 00:00:44,000
# Let's ship it on Friday.
我們星期五上線。
```

- `# ` 開頭的是原文，只用來對照和做雙語字幕，不會念出來；刪掉就變成單語字幕。
- 譯文、時間都可以改，刪掉整段就不配音。
- 已有校稿檔時，`--review` 不會覆蓋它。要重新產生請先刪除。

## 保留原片聲音 🎵

預設的成品只有配音。需要原片的音樂與環境音時：

| 做法 | 命令列 | `config/.env` |
|---|---|---|
| 墊在配音底下，有人聲時自動壓低 | `--background-volume 0.3` | `BACKGROUND_VOLUME=0.3` |
| 另存成第二條音軌，播放器可以切換 | `--keep-original-audio` | `KEEP_ORIGINAL_AUDIO=true` |

墊底用的是整條原音軌，所以也聽得到小聲的原講者。只有聲音的檔案不套用這兩項。

## 失敗後續跑 🔁

處理到一半失敗時，用同樣的指令再跑一次即可：已完成的 ASR、翻譯與各段 TTS 會沿用 `data/cache/`（`CACHE_DIR`）裡的結果，
不再呼叫 API；字幕檔與影片合成在本機重做。輸入檔內容、目標語言、模型、音色、API 位址、術語表或提示詞改變時，
受影響的步驟會重新執行。

整支影片成功後會刪除它的暫存，所以對已完成的影片再跑一次仍是全部重做；有平台上傳失敗時則會保留，方便補上傳。
想放棄上次的結果重頭來過，或要清掉不會再跑的影片，刪除 `data/cache/` 即可。

## 配音與畫面對齊 ⏱️

譯文念起來常比原文長。某段配音超過可用時間（到下一段開始為止）的 `TTS_FIT_THRESHOLD` 倍（預設 1.1）時，
會以較快語速重新合成，上限為 `TTS_MAX_SPEED`（預設 1.5，設 1.0 可關閉），每個加速的段落會多一次 TTS 呼叫。
到上限仍放不下時不會截斷語音，延遲由後面的空檔吸收；處理完會在 log 記錄加速段數與延遲秒數。
TTS 模型需支援 `speed` 參數，不支援時會記警告並照原語速輸出。

## 術語表 📖

編輯 `config/glossary.yaml`，`priority` 越大越優先，提示詞取前 100 筆；`enabled: false` 暫停套用。

```yaml
- source: "RAG"
  target: "RAG"
  lang_pair: en-zh
  context: "檢索增強生成"
  priority: 100
```

## 專案結構 📁

```
config/            .env.example、glossary.yaml
prompts/           translation.txt（翻譯提示詞）
src/pipeline.py    主管線
src/audio/         語音客戶端（ASR、TTS）
src/translation/   翻譯客戶端
src/review.py      校稿檔讀寫
src/video/         ffmpeg 抽音訊、合成
src/upload/        YouTube、Bilibili 上傳
src/db/            SQLite：任務、上傳紀錄
scripts/watch_folder.py 目錄監控
tests/             單元測試（假 HTTP 伺服器，不需要真的 API 服務）
```

## 注意事項 ⚠️

- **Bilibili 上傳**：Bilibili 沒有對個人開發者公開的上傳 API，本專案以使用者自備的網頁端 Cookie 呼叫網頁端介面。
  這可能違反 Bilibili 服務條款，帳號可能被限制或封禁；是否使用、以及一切後果，由使用者自行評估與承擔，
  本專案不鼓勵任何違反平台條款的行為。詳見 [docs/BILIBILI_API_SETUP.md](docs/BILIBILI_API_SETUP.md)。
- **版權**：請只處理與上傳你有權使用的影片內容；翻譯、配音與上傳他人作品前，請先確認授權。
- **憑證**：API key、OAuth token 與 Cookie 只放在 `config/.env` 與 `tokens/`（皆已 gitignore），不要提交進版本控制。

## 常見問題 🤔

### ❓ 某個步驟一開始就失敗

看訊息是哪個端點。供應商要同時支援三種端點，模型名稱也要和它的一致。

### ❓ 配音念得太快

譯文比原文長時會加快語速。把 `TTS_MAX_SPEED` 設成 `1.0` 可以關閉，不過配音可能會落後畫面。

### ❓ 重跑時又全部重做

整支影片成功後暫存就會刪除，再跑一次是全部重做。只有失敗或上傳失敗時才會續跑。

### ❓ 原片的講者聲音還在

那是整條原音軌墊底的結果。把 `BACKGROUND_VOLUME` 調低，或設成 `0`。

## 開發 🛠️

```bash
.venv/Scripts/python -m pytest
```

測試用假的 HTTP 伺服器，不需要真的 API 服務。參與開發請看 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 授權 📝

MIT License，見 [LICENSE](LICENSE)。

## English summary

video-dub-pipeline turns foreign-language videos into versions with bilingual
subtitles and Chinese voice-over, then uploads to YouTube/Bilibili. ASR,
translation and TTS all call an OpenAI-compatible API (configured via
`API_BASE_URL`/`API_KEY` in `config/.env`); no local models or GPU needed.
ffmpeg muxes the result and SQLite prevents duplicate uploads. MIT licensed.
