# Security Policy

## 回報漏洞

發現安全問題請不要開公開 issue，改用 GitHub 的
[Private vulnerability reporting](https://github.com/jackychenlu/video-dub-pipeline/security/advisories/new)
私下回報，並附上重現步驟與影響範圍。維護者會盡快確認與修復。

## 支援範圍

僅最新 main 分支版本接受安全修復。

## 使用者注意事項

- `config/.env` 含 API key 與 Bilibili Cookie，已列入 .gitignore；Cookie 等同登入憑證，不要分享或提交。\n- YouTube OAuth token 以 JSON 存於 `tokens/`（權限 600），不要提交。\n- 使用 Bilibili Cookie 上傳可能違反其服務條款，風險自負。
