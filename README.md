[English](README.en.md) · **繁體中文**

# LINE Vault (LINE 金庫)

[![CI](https://github.com/SanHsien/line-vault/actions/workflows/ci.yml/badge.svg)](https://github.com/SanHsien/line-vault/actions/workflows/ci.yml)
[![Platform: Windows 11 / 10 Only](https://img.shields.io/badge/Platform-Windows%2011%20%2F%2010%20Only-0078D4?logo=windows&logoColor=white)](README.md)
[![Latest release](https://img.shields.io/github/v/release/SanHsien/line-vault)](https://github.com/SanHsien/line-vault/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-Support-FF5E5B?logo=ko-fi&logoColor=white)](https://ko-fi.com/SanHsien)

![LINE Vault 操作示範](docs/screenshots/demo.gif)

> **Windows 11 / 10 原生純圖形化（Pure GUI）LINE 本地對話與防過期媒體管理中心**  
> 支援 E2EE 端對端加密媒體解析、`.eimg` 本機快取自動解密與 OBS 期限內原檔自動補齊、內建防撕裂加密資料庫快照解密與桌面視窗互動、FTS5 全文檢索、右側 3 分頁行動儀表板（待辦點擊直跳對話高亮／已完成自動收合），以及支援 **OpenRouter OAuth PKCE 與本機 OAuth AI CLI（Claude / Codex / Gemini）** 的單則訊息深度 AI 分析。

---

## 🗺️ 文件導航 (Documentation Map)

- [English Documentation](README.en.md)
- [產品發展藍圖 (docs/ROADMAP.md)](docs/ROADMAP.md)
- [Agent 協作指引 (AGENTS.md)](AGENTS.md)
- [開發與維護指南 (docs/DEVELOPMENT.md)](docs/DEVELOPMENT.md)
- [架構決策紀錄 (docs/DECISIONS.md)](docs/DECISIONS.md)
- [貢獻指南 (CONTRIBUTING.md)](CONTRIBUTING.md)
- [安全政策 (SECURITY.md)](SECURITY.md)
- [架構審查報告 (REVIEW.md)](REVIEW.md)

---

## 🎯 痛點與純 GUI 解決方案

LINE 電腦版使用者最常面臨的致命痛點：
1. **「檔案過期無法讀取」**：伺服器上的照片、影片與文件有嚴格保存期限，超期即永久失效。
2. **搜尋與回顧雜亂**：跨群組、跨聊天室難以進行精準關鍵字與日期篩選。
3. **重要工作待辦遺漏**：專案群組中客戶交代的需求、截止日或報價散落各處。

**LINE Vault 專為不願接觸終端機的桌面使用者打造，採 100% 純 GUI（圖形化介面）設計**。雙擊啟動即可開啟深色模式原生視窗，所有對話監控、檔案保存、FTS5 全文搜尋、E2EE 媒體解密與 AI 建議均透過點擊完成。

```
+-------------------------------------------------------------------------+
|                    LINE Vault 純 GUI 桌面運作流程                       |
+-------------------------------------------------------------------------+
|                                                                         |
|  [ 雙擊 start_line_vault.bat ]                                          |
|        |                                                                |
|        v                                                                |
|  [ 獨立原生桌面視窗 (Microsoft Edge / Chrome App Mode) ]                |
|        |                                                                |
|        +-------------------+--------------------+                       |
|        |                   |                    |                       |
|        v                   v                    v                       |
|  [ 聊天室監控面板 ]   [ 對話與媒體金庫 ]   [ AI 智慧行動建議 ]          |
|  - 一鍵切換防過期備份 - FTS5 毫秒全文檢索  - 自動提取截止日與報價       |
|  - 多群組與個人分類   - 相片牆/影片/檔案櫃 - 3 款情境回覆草稿一鍵複製   |
|        |                   |                    |                       |
|        +-------------------+--------------------+                       |
|                            |                                            |
|                            v                                            |
|       [ ⚙️ 金庫與同步設定 (Settings & Sync Modal) ]                     |
|       - 🔐 內建防撕裂加密資料庫快照解密與版本校驗                       |
|       - 🔄 一鍵掃描本機 LINE 快取資料夾 (%LOCALAPPDATA%\LINE\Data)      |
|       - ⏱️ 背景自動巡檢與防過期永久留存                                |
|                                                                         |
+-------------------------------------------------------------------------+
```

---

## ✨ 核心特性

- **🖥️ 100% 純 GUI 桌面體驗**：無需任何指令列操作！雙擊即開獨立無邊框應用程式視窗，無外部 Web 框架負擔。
- **🛡️ 防過期永久備份**：依據 LINE Encryption Overview v2.2 規範，驗證 32 位元組 HMAC-SHA256 標籤並還原 AES-256-CTR 密文，確保相片、影片與重要合約永不過期。
- **🔐 內建防撕裂資料庫快照與桌面互動引擎**：純 Python 與原生 Win32 `ctypes` 內建 `.edb` / `.edb-wal` 雙讀穩定性快照、WAL 累積校驗碼檢查、本機 `LINE.exe` 版本驗證，以及一鍵喚醒目標聊天室、將草稿填入 LINE 輸入框（預設安全不自動按 Enter，亦可勾選確認送出並核對本機 `.edb` 回執與冪等防重送），全程免安裝任何外部腳本或工具。
- **⚡ `.eimg` 本機快取自動解密＋OBS 期限內原檔自動／按需直連下載**：
  - 純 Python 自動探測每位 LINE 登入帳號專屬的 16-byte AES-128-ECB `.eimg` 快取金鑰（以 Windows DPAPI 綁定本機帳號加密快取，絕不存明文），直接將本機已暫存的上萬張 `.eimg` 縮圖無損解密為清晰 JPEG/PNG（舊縮圖瀏覽即原地自癒）。
  - 內建直連下載器（預設開啟，可於設定隨時關閉）：透過本機執行中 `LINE.exe` 既有工作階段（不需帳密或重新登入，Token 僅存記憶體不寫入磁碟），自動批次或單擊下載 30 天保存期限內的相片、MP4 影片、語音與檔案原檔（含 Letter Sealing E2EE 解密），直接永久存入金庫。
  - **⚠️ 技術與風險免責聲明**：本工具以唯讀方式讀取本機執行中 `LINE.exe` 記憶體以解密本機資料庫／`.eimg` 快取並向 `obs.line-apps.com` 拉取未過期媒體，屬非官方存取行為，可能涉及 LINE 使用條款、帳號風控或系統遭第三方惡意利用等風險。使用者安裝、啟用或使用本軟體（含自動批次下載功能）即表示充分理解並**自行承擔全部風險與責任**，開發者不對任何帳號限制、資料遺失或衍生損害負責。
- **🔍 本地 FTS5 毫秒檢索**：複合條件查詢（聊天室、關鍵字、媒體類型、起訖日期），支援即時高亮標記。
- **🤖 智慧對話分析與雙語支援**：
  - **對話重點摘要**：自動歸納參與者發言主題與脈絡（支援繁中 `zh-TW` 與英文 `en`）。
  - **行動清單提取**：自動辨識期限（如「週五前」、「明天」）、金流（「報價」、「發票」）與待辦。
  - **檔案巡檢狀態**：即時標示已永久存檔、縮圖暫存中或亟需快取之檔案。
  - **一鍵建議回覆**：針對最後對話情境提供 3 組不同語氣的智慧回覆草稿，點擊即可複製。
- **⭐ 訊息收藏與待辦事項核銷**：
  - **訊息星號收藏**：訊息隨點即星號收藏（⭐），並於專屬「收藏訊息」分頁集中檢視。
  - **待辦核銷閉環**：待辦事項清單附 Checkbox（✅），點擊核銷自動劃記刪除線並扣除待辦計數。
- **📥 一鍵報告匯出與文字紀錄匯入**：
  - **完整報告匯出**：一鍵將聊天室對話與 AI 分析摘要匯出為 Markdown 或完整 JSON 檔案。
  - **GUI 匯入 LINE 文字備份**：直接上傳並解析 LINE 桌面版或手機版匯出之 `.txt` 檔案，自動轉為金庫紀錄並即時分析。
- **🔒 預設本機離線、選用外送可稽核**：核心資料庫解密、FTS5 檢索、Whisper 離線語音轉繁中字幕與規則式 AI 分析皆在本機完成，無背景遙測。僅在使用者明確開啟選用雲端鏡像（Google Drive／Sheets）、Gemini 視覺收據／合約萃取（逐次脫敏與人工確認）或非本機 LLM 端點時，才會在脫敏後送出選定資料。
- **🎙️ 離線語音轉文字與進階選用 AI**：
  - **本機 Whisper 離線語音字幕**：點擊語音訊息即可於本機離線產生繁體中文字幕（模型不進倉庫，首次使用下載並強制驗證 SHA-256）。
  - **Gemini 視覺 Function Calling（選用）**：設定本機 Gemini API 金鑰後顯示萃取按鈕（未設金鑰不出現），經機敏欄位脫敏預覽與確認後萃取收據／合約欄位。
  - **自訂 LLM 端點（選用）**：支援本機 Ollama 或 OpenAI 相容端點，選用非 `127.0.0.1` 外部端點時顯示外送提示與確認機制。
  - **雲端脫敏鏡像（選用）**：預設關閉，於 GUI 明確啟用後先遮罩身分證、電話、卡號與密鑰，再鏡像至 Google Drive／Sheets 或 HTTPS Webhook。

---

## 📦 發布與版本管理策略 (Release Policy)

- **單一主幹直接提交**：維護改動直接提交至 `main` 主分支，不建立冗餘功能分支。
- **保持單一最新標籤**：版本採用語意化版本（唯一來源是 `line_vault/__init__.py` 的 `__version__`），發布時使用單一最新 Release / Tag，新版發布時自動覆蓋或清理舊標籤，保持倉庫極簡潔淨。

---

## 🚀 快速開始

### 1. 系統需求
- **作業系統**：Windows 11 原生環境（或 Windows 10）
- **Python 版本**：Python 3.10 或更新版本

### 2. 安裝方式

```powershell
# 切換至專案根目錄
cd C:\GitHub\line-vault

# 初始化並安裝依賴
pip install -r requirements.txt
```

### 3. 一鍵啟動純 GUI 桌面應用

直接在檔案總管中**雙擊執行 `start_line_vault.bat`**。

系統將自動在獨立視窗中開啟 LINE Vault 桌面應用程式，無需開啟黑底終端機視窗。

---

## ⚙️ 圖形化設定與同步操作

在 LINE Vault 視窗右上角點選 **「⚙️ 金庫與同步設定」**，即可在單一視窗內完成所有維護與資料導入作業：

1. **🔐 內建同步 LINE 加密資料庫**：
   - 免設定任何外部腳本路徑，自動偵測本機 `%LOCALAPPDATA%\LINE` 並執行防撕裂雙讀快照與版本校驗。
   - 可選擇性指定目標聊天室名稱。
   - 點擊同步按鈕，系統將自動解密訊息與媒體金鑰，並自快取還原原檔永久歸檔至金庫；開啟程式時亦自動增量同步新增訊息。
2. **🔄 掃描本機 LINE 快取資料夾**：
   - 一鍵掃描 `%LOCALAPPDATA%\LINE\Data` 快取檔案並進行防過期永久留存。
3. **⏱️ 背景自動巡檢**：
   - 勾選開啟後，系統每 5 分鐘自動巡檢同步最新訊息與檔案附件。
4. **✨ 載入範例資料**：
   - 一鍵建立多個真實工作與家庭聊天室範例（包含已解密的相片、示範影片、合約 PDF 與部署包 ZIP），供即時體驗完整功能。

---

## 🛠️ 開發與自動化驗收

本專案遵循嚴謹的 Windows 原生開發門禁（詳細請見 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)）：

```powershell
# 1. 快速建立維護環境
pwsh -NoProfile -File tools\bootstrap_dev.ps1

# 2. 執行 Windows 本地開發門禁（靜態檢查、合約測試、相對連結）
pwsh -NoProfile -File tools\dev_check.ps1

# 3. 執行全量產品自動化測試
pwsh -NoProfile -File tools\test_product.ps1
```

---

## 📄 授權條款

本專案採用 [MIT License](LICENSE) 開源授權。

---

[![Support me on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/SanHsien) [![台灣贊助（綠界 ECPay）](https://img.shields.io/badge/%E5%8F%B0%E7%81%A3%E8%B4%8A%E5%8A%A9-%E7%B6%A0%E7%95%8C%20ECPay-2EA44F?style=for-the-badge)](https://p.ecpay.com.tw/C93537C)
