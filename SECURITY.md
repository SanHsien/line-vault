# 安全政策 (Security Policy)

## 支援範圍

安全修正與更新以本 repository 的最新 `main` 分支為主。

## 私下通報安全漏洞

若發現針對 `line-vault` 的安全性問題、加密金鑰外洩風險或路徑周遊（Path Traversal）漏洞，請透過 GitHub Security Advisories 的 **Report a vulnerability** 入口進行私下通報：
<https://github.com/SanHsien/line-vault/security/advisories/new>。

若該入口暫不可用，請透過 GitHub 個人檔案聯絡維護者，切勿直接建立公開 Issue。

通報時請包含：
- 受影響版本與作業系統環境
- 漏洞成因與詳細可重現步驟（PoC）
- 潛在安全影響與建議修正方式

**注意**：通報內容中**切勿附帶任何真實 LINE 聊天內容、使用者個資、實際快取媒體檔案或真實金鑰**。

## 本機隱私與防護原則

1. **預設純本機離線執行，選用外送須明確授權與脫敏**：
   - 預設狀態下，LINE Vault 所有 E2EE 媒體解密、SQLite／FTS5 索引、Whisper 離線語音轉文字與規則式 AI 分析均在本機完成，無任何背景遙測或自動雲端上傳。
   - **選用雲端外送鏡像（Google Drive／Sheets／Webhook）**：預設關閉；僅在使用者於 GUI 明確啟用後才執行，且外送前強制執行機敏欄位脫敏（台灣身分證、手機／市話、Email、卡號、銀行帳號與 Token／私鑰），並只接受 public `https://`（封鎖私有網段／loopback SSRF）。
   - **選用外部 AI 分析與 Gemini 視覺萃取**：API 金鑰僅保存於本機 `<vault_dir>/settings.json`（不進 git 與日誌，`/api/settings` 僅回傳存在與否布林旗標）；未設定 Gemini 金鑰時 UI 隱藏萃取按鈕；每次送出檔案須經過脫敏預覽與使用者明確確認；自訂 LLM 若選用非 `127.0.0.1`／`localhost`／`[::1]` 端點，未確認外送授權前一律拒絕傳送。
2. **嚴格路徑周遊防禦**：伺服器提供靜態、媒體下載、Whisper 轉文字與 Gemini 單檔萃取時，皆使用 `relative_to` 與真實路徑解析校驗，阻擋任何目錄周遊攻擊。
3. **無明文 LINE 金鑰落地與模型 SHA-256 校驗**：LINE 媒體金鑰衍生與解密僅在記憶體中進行；Whisper GGML 語音模型不進版本控制，於首次下載與載入時強制驗證官方 SHA-256 雜湊，不符立即刪除拒用。
4. **只服務本機自己的網頁**：本機 REST API 檢查 `Host` 與 `Origin`，外站網頁與 DNS rebinding 一律 403，不送 `Access-Control-Allow-Origin: *`（`docs/DECISIONS.md` ADR-010）。
