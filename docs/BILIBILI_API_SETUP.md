# Bilibili 上傳設定教學

> ⚠️ **注意**：B站**無官方公開上傳 API**（需企業認證）。本專案使用「模擬網頁端 Cookie」方式，**屬灰色地帶**，風險自負。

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

### 3. 寫入 .env

```bash
BILIBILI_COOKIE=SESSDATA=xxx; bili_jct=xxx; DedeUserID=xxx
BILIBILI_CSRF=你的_bili_jct_值
```

> 程式會自動從 Cookie 解析 `bili_jct`，也可手動指定 `BILIBILI_CSRF` 覆蓋。

---

## 方式二：官方開放平台（需企業認證）

適用於：MCN 機構、企業號、大量上傳需求

1. 進入 [B站開放平台](https://open.bilibili.com/)
2. 企業認證 → 簽約 → 獲得 `app_key`、`app_secret`
3. 使用 OAuth 2.0 流程獲取 `access_token`
4. 呼叫 `/x/web-interface/upload` 等官方端點

> **個人開發者幾乎無法通過企業認證**，建議用方式一。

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
4. **避免頻率過高**：建議單帳號每小時 ≤ 5 支，日間間隔 ≥ 10 分鐘

---

## 替代方案（若 Cookie 方式失效）

| 方案 | 優點 | 缺點 |
|------|------|------|
| **手機端 APP 自動化** (ADB + uiautomator2) | 模擬真人操作，較難偵測 | 需實體/虛擬手機，維護複雜 |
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