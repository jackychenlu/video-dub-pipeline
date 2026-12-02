# 待辦需求

本專案沒有 Trello 看板，待辦需求記在這裡，格式照 D 單章節（目的／分析／開發／測試／參考資料）。
做完的項目從本檔移除，歷程看 git。

---

## 處理前先檢查輸入檔

### 目的

壞檔或純音訊檔要等到抽音訊、甚至 ASR 和翻譯都跑完才失敗，浪費 nexora-core 額度與時間。要在處理一開始就擋下，並給出看得懂的錯誤訊息。

### 分析

- `logs/pipeline.log` 有多筆 `moov atom not found`（mp4 容器不完整，常見於沒下載完的檔）
- 純音訊輸入（例如 `.wav`）在最後一步 `FFmpegMuxer.mux` 才因為沒有影像串流而失敗，前面的 ASR、翻譯、TTS 都白做
- `src/video/ffmpeg_muxer.py` 已有 `get_video_info`（ffprobe JSON），但 `Pipeline.process_video` 沒呼叫
- 純音訊的處理方式（直接擋，或改輸出配音音訊與字幕、不做合成）需要使用者決定

### 開發

- [ ] `process_video` 開頭呼叫 `get_video_info`：ffprobe 失敗或回空 → 任務標 FAILED，訊息寫「輸入檔損壞或不完整」
- [ ] 沒有影像串流時，依使用者決定擋下或改走純音訊流程
- [ ] 沒有音訊串流時直接擋下

### 測試

- [ ] 單元測試：mock ffprobe 回傳 損壞／純音訊／無音訊／正常 四種情況，確認分支與任務狀態
- [ ] 手動：用一支截斷的 mp4 跑一次，確認 ASR 沒有被呼叫、log 訊息正確

### 參考資料

- `src/pipeline.py` `process_video`、`src/video/ffmpeg_muxer.py` `get_video_info`
- `logs/pipeline.log` 中的 `moov atom not found` 紀錄

---

## nexora-core 呼叫加上重試與退避

### 目的

ASR、翻譯、TTS 呼叫遇到暫時性錯誤（429、5xx、連線中斷）時整支影片直接失敗。TTS 是逐段呼叫，一支影片可能打上百次，任何一次失敗就丟掉前面所有 ASR 與翻譯的成果。

### 分析

- `src/nexora/audio_client.py` 的 `transcribe`／`synthesize`：狀態碼不是 200 就丟 `NexoraError`，沒有重試；只有整體逾時（600 秒）
- `src/translation/nexora_translator.py`：`_translate_batch` 只在「譯文缺段」時重試 2 次，HTTP 錯誤沒有重試
- nexora-core 會在 429 回 `Retry-After`，可以照它等待
- 400、401、413 這類請求本身的錯誤不該重試

### 開發

- [ ] 共用的重試輔助函式（或用 `tenacity`）：只對 429、5xx、連線錯誤、逾時重試，指數退避加抖動，有 `Retry-After` 就照它等
- [ ] 最大重試次數與最長等待時間放進 `src/config.py`，可由環境變數覆寫
- [ ] 套用到 ASR、翻譯、TTS 三種呼叫
- [ ] 每次重試寫一行 log（哪一步、第幾次、狀態碼）

### 測試

- [ ] 單元測試：mock 回應序列 503→503→200 成功；400 不重試；429 帶 `Retry-After` 時等待時間正確；超過次數後丟出原本的錯誤
- [ ] 既有 `tests/test_pipeline.py` 全綠

### 參考資料

- `src/nexora/audio_client.py`、`src/translation/nexora_translator.py`
- tenacity：https://github.com/jd/tenacity

---

## 配音與字幕的時間軸漂移

### 目的

TTS 合成的語音比原字幕時段長時，後面每一段都被往後推，越到影片後段配音越慢於畫面與字幕。

### 分析

- `src/pipeline.py` 的 `place_on_timeline`：前一段太長時「往後順延，不截斷」，延遲會一路累積，沒有上限
- `AudioClient.synthesize` 已經支援 `speed` 參數，但 `_synthesize_dub` 一律用預設的 1.0
- 可行做法：合成後比較音訊長度與該段可用時間（到下一段開始為止），超過門檻就用較快的 `speed` 重新合成；仍然太長就記警告

### 開發

- [ ] `_synthesize_dub` 計算每段可用時間；超過門檻（例如 110%）時以提高後的 `speed` 重合，上限可設定
- [ ] 統計並 log 重合段數、最後的累積漂移秒數
- [ ] 門檻與 `speed` 上限放進 `src/config.py`

### 測試

- [ ] 單元測試：用假的 synthesize（長度與 speed 成反比）驗證超長段落會以較快速度重合、累積漂移在容許範圍內
- [ ] 手動：挑一支對白密集的影片跑一次，比對片尾字幕與配音的對齊情況

### 參考資料

- `src/pipeline.py` `place_on_timeline`、`_synthesize_dub`
- `src/nexora/audio_client.py` `synthesize`
