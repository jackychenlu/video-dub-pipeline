# YouTube Data API v3 設定教學

## 1. 建立 Google Cloud 專案

1. 進入 [Google Cloud Console](https://console.cloud.google.com/)
2. 點選專案下拉選單 → **新增專案**
3. 輸入專案名稱（如 `video-dub-pipeline`） → **建立**

## 2. 啟用 YouTube Data API v3

1. 左側選單 → **API 和服務** → **程式庫**
2. 搜尋 `YouTube Data API v3`
3. 點進去 → **啟用**

## 3. 設定 OAuth 同意畫面

1. 左側選單 → **API 和服務** → **OAuth 同意畫面**
2. 選擇 **外部** 使用者類型 → **建立**
3. 填寫必要資訊：
   - 應用程式名稱：`Video Dub Pipeline`
   - 使用者支援電子郵件：你的信箱
   - 開發人員聯絡資訊：你的信箱
4. **範圍** → **新增或移除範圍** → 勾選：
   - `.../auth/youtube.upload`
   - `.../auth/youtube`（可選，完整權限）
   - `.../auth/youtubepartner`（可選，合作夥伴功能）
5. **測試使用者** → 新增你的 Google 帳號（發布前必須）
6. 完成 → **發布應用程式**（或保持測試模式，每 7 天需重新授權）

## 4. 建立 OAuth 2.0 用戶端憑證

1. 左側選單 → **API 和服務** → **憑證**
2. **建立憑證** → **OAuth 用戶端 ID**
3. 應用程式類型：**桌面應用程式**
4. 名稱：`Video Dub Pipeline Desktop`
5. **建立** → 會顯示 **用戶端 ID** 與 **用戶端密碼**

## 5. 設定重新導向 URI

1. 編輯剛建立的 OAuth 用戶端
2. **已授權的重新導向 URI** → **新增 URI**：
   ```
   http://localhost:8080/oauth2callback
   ```
3. **儲存**

## 6. 寫入 config/.env

```bash
# 複製範本
copy config\.env.example config\.env

# 編輯 config\.env 填入：
YOUTUBE_CLIENT_ID=你的用戶端ID.apps.googleusercontent.com
YOUTUBE_CLIENT_SECRET=你的用戶端密碼
YOUTUBE_REDIRECT_URI=http://localhost:8080/oauth2callback
YOUTUBE_TOKEN_PATH=./tokens/youtube_token.json
```

## 7. 首次執行授權

```bash
python -m src.upload.youtube_uploader --video test.mp4 --title "Test"
```

- 瀏覽器會自動開啟 Google 登入頁面
- 選擇你的帳號 → 允許權限
- 完成後 token 會儲存在 `./tokens/youtube_token.json`
- 後續執行會自動重新整理 token，無需重複授權

## 常見問題

| 問題 | 解決 |
|------|------|
| `redirect_uri_mismatch` | 確認 Cloud Console 的重新導向 URI 完全一致（含 http/https、埠號） |
| `access_denied` | 確認 OAuth 同意畫面已發布，或你的帳號在測試使用者名單中 |
| `quotaExceeded` | YouTube API 每日配額 10,000 單位，上傳 1 支 ≈ 1,600 單位 |
| Token 過期 | 程式會自動用 refresh_token 換新 access_token |

## 額度申請

若需更高每日上傳量：
1. Cloud Console → **API 和服務** → **配額**
2. 搜尋 `Queries per day` → **申請更高配額**
3. 填寫用途說明（通常需人工審核，數週）