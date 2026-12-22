# 待辦需求

待辦需求記在這裡，每項含目的／分析／開發／測試／參考資料。
做完的項目從本檔移除，歷程看 git。

---

## API 呼叫加上重試與退避

### 目的

ASR、翻譯、TTS 呼叫遇到暫時性錯誤（429、5xx、連線中斷）時整支影片直接失敗。TTS 是逐段呼叫，一支影片可能打上百次，任何一次失敗就丟掉前面所有 ASR 與翻譯的成果。

### 分析

- `src/audio/audio_client.py` 的 `transcribe`／`synthesize`：狀態碼不是 200 就丟 `AudioApiError`，沒有重試；只有整體逾時（600 秒）
- `src/translation/translator.py`：`_translate_batch` 只在「譯文缺段」時重試 2 次，HTTP 錯誤沒有重試
- API 服務可能在 429 回 `Retry-After`，有就照它等待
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

- `src/audio/audio_client.py`、`src/translation/translator.py`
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
- `src/audio/audio_client.py` `synthesize`
