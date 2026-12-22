# 待辦需求

待辦需求記在這裡，每項含目的／分析／開發／測試／參考資料。
做完的項目從本檔移除，歷程看 git。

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
