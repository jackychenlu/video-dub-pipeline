# Bilibili 上傳設定教學

> ⚠️ **免責聲明**：Bilibili **未對個人開發者公開上傳 API**（官方開放平台需企業認證）。本專案的 Bilibili 上傳功能
> 以**使用者自備的網頁端 Cookie** 呼叫網頁端介面，這可能違反 Bilibili 服務條款，帳號可能被限制功能或封禁。
> 是否使用本功能、以及由此產生的一切後果，**由使用者自行評估與承擔**；本專案不鼓勵任何違反平台條款的行為，
> 也不提供繞過平台限制的支援。Cookie 等同登入憑證，請勿分享或提交進版本控制。

---

## 方式一：Cookie + CSRF（本專案採用）

### 1. 取得 Cookie

1. 瀏覽器登入 [B站](https://www.bilibili.com)
2. 開啟開發者工具（F12）→ **Network** / **網路** 標籤
3. 重新整理頁面，任選一個請求（如 `nav`）
4. 在 **Headers** / **標頭** 找到 `Cookie` 欄位
5. 複製完整 Cookie 字串，格式如：
   ```
   SESSDATA=xxx; bili_jct=xxx; DedeUserID=xxx; sid=xxx; ...
   ```

### 2. 關鍵欄位說明

| 欄位 | 用途 | 時效 |
|------|------|------|
| `SESSDATA` | 登入狀態核心 | ~1 年 |
| `bili_jct` | CSRF Token（防偽鑰） | 隨 SESSDATA |
| `DedeUserID` | 用戶數字 ID | 長期 |
| `sid` | Session ID | 短期 |

### 3. 寫入 config/.env

```bash
BILIBILI_COOKIE=SESSDATA=xxx; bili_jct=xxx; DedeUserID=xxx
BILIBILI_CSRF=你的_bili_jct_值
```

> 程式會自動從 Cookie 解析 `bili_jct`，也可手動指定 `BILIBILI_CSRF` 覆蓋。

---

## 自製或轉載

投稿時要標明影片是自製還是轉載，**預設是自製**。請依影片來源選擇：

| 情況 | 設定 | 來源 |
|------|------|------|
| 影片是你自己拍攝、製作的 | `original`（自製） | 不用填 |
| 翻譯、配音或搬運他人的影片 | `repost`（轉載） | 必填，例如原影片網址 |

加上翻譯、字幕或配音，不會讓他人的影片變成自製。標為轉載也不代表已取得授權，上傳前仍要先確認你有權使用。
實際認定以 Bilibili 的投稿規範為準。

長期設定寫在 `config/.env`（目錄監控也會套用）：

```bash
BILIBILI_COPYRIGHT=repost
BILIBILI_SOURCE=https://example.com/original-video
```

或在單次執行時用指令列指定，會蓋過 `config/.env`：

```bash
python -m src.pipeline --input talk.mp4 --upload bilibili \
  --bilibili-copyright repost --bilibili-source "https://example.com/original-video"
```

選了轉載但沒填來源時，會在開始處理前就停下。同一次執行的所有影片共用同一個來源，來源不同的影片請分開執行。

---

## 方式二：官方開放平台（需企業認證）

適用於：MCN 機構、企業號、大量上傳需求

1. 進入 [B站開放平台](https://open.bilibili.com/)
2. 企業認證 → 簽約 → 獲得 `app_key`、`app_secret`
3. 使用 OAuth 2.0 流程獲取 `access_token`
4. 呼叫 `/x/web-interface/upload` 等官方端點

> **個人開發者通常無法通過企業認證**；是否改用方式一，請自行評估上述條款風險。

---

## 常見問題

| 問題 | 解決 |
|------|------|
| `code: -101` / `未登入` | Cookie 過期，重新獲取 `SESSDATA` |
| `code: -400` / `請求參數錯誤` | 檢查 `bili_jct` 是否正確、標題是否超過 80 字 |
| `code: 62002` / `稿件標題重複` | 修改標題或加上時間戳 |
| `code: 62004` / `包含敏感詞` | 內容審核不通過，需人工申訴 |
| 上傳卡在 99% | 分片上傳完成但未調用 `complete`，檢查網路/重試 |
| 封面上傳失敗 | 圖片需 < 2MB、比例 16:9、格式 JPG/PNG |

---

## 維護建議

1. **定期更新 Cookie**：建議每月手動刷新一次
2. **監控上傳狀態**：資料庫 `upload_records` 記錄成功/失敗
3. **錯誤重試**：程式內建 3 次重試，失敗會記錄錯誤訊息
4. **遵守平台規範**：上傳頻率與內容請遵守 Bilibili 服務條款與社群規範

---

## 替代方案（若 Cookie 方式失效）

| 方案 | 優點 | 缺點 |
|------|------|------|
| **第三方發布平台** (蝉妈、新榜等) | 合規、多平台同發 | 需付費、API 受限 |
| **人工輔助上傳** | 完全合規、可微調標題/標籤/分區 | 人力成本 |

---

## 測試指令

```bash
# 單獨測試上傳
python -m src.upload.bilibili_uploader \
  --video videos/output/test.zh-TW.mp4 \
  --title "測試標題" \
  --description "測試描述" \
  --tags "測試,教學" \
  --cover videos/cover.jpg
```