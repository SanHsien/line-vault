# 路線圖

> 本 repo 後續工作的單一真相源。做完一項，就在同一個 commit 刪掉那一列；新工作只加在這裡。
> 現況段的數字是 2026-12-05 依 `main` 查的快照，開工前先重查 GitHub。英文鏡像見 [`ROADMAP.en.md`](ROADMAP.en.md)，兩份同一個 commit 改。

## 現況

Windows 11 / 10 原生純 GUI 的 LINE 本地對話與防過期媒體金庫（E2EE 媒體還原、內建防撕裂 `.edb`／`.edb-wal` 雙讀快照解密與 `LINE.exe` 版本驗證、縮圖優先呈現＋30 天期限內點選自動開啟 LINE 該則圖片／影片／聲音／檔案並於背景自動收回原檔、雙層快取與下載資料夾智慧回補、原生高 DPI Win32 視窗喚醒與草稿填入／二次確認回執發送、FTS5 全文檢索、規則式／自訂 LLM AI 分析、Whisper 離線語音轉繁中字幕，以及選用且具備機敏脫敏與確認流程的雲端鏡像與 Gemini 視覺萃取），公開 repo，維護者自己創作，不是 fork；功能範圍見 `README.md` 核心特性，架構決策見 [`DECISIONS.md`](DECISIONS.md)，Windows 11 實機驗收紀錄見 [`ACCEPTANCE_2026-12-04.md`](ACCEPTANCE_2026-12-04.md)。原路線圖的 Phase 1–6、已條件解鎖的 4 項選用 AI／離線語音／雲端鏡像，以及 `SanHsien/line-desktop-mcp` 方案 A＋B 純內建移植皆已完成並從本檔移除（歷史在 `git log`）。2026-12-05 查：open issue 0、open PR 0、Dependabot 告警 0、code scanning open 0 筆（已修復 CodeQL #14／#15／#16）；`main` 上 `CI` 與 `CodeQL` 皆 success；最新 Release 是 v2.1.0（前一版 v2.0.0 尚未清除）；`main` 分支保護必要檢查是 `analyze` 與 `test (3.12)`。本機 `tools/test_product.ps1` 通過 `pytest` 164 項與 `node --test tests/test_center_requests.cjs` 15 項、`tools/tests` 契約測試通過 6 項（Python 3.14，2026-12-05）。打包產物體積對照（`tools/build_release.ps1`）：引入本機 `pywhispercpp` 離線語音推理前（`v1.5.0`）`LINE-Vault-win64.exe` 為 `14,892,385` bytes（`14.20 MiB`），納入後（`v1.6.0`）為 `32,285,608` bytes（`30.79 MiB`）。近期已完成：更新下載白名單與大小上限（ADR-008）、本機 REST API Origin／Host 守衛與常數 allow-list CORS（ADR-010）、Windows 埠位獨佔綁定與固定候選埠退避（`905a36a`、`de7b1b7`）、重複貼圖主鍵衝突修復與既有金庫 fallback 關聯（`949fb1f`）、儀表板實體媒體容量去重（`7f7929a`）、媒體子資料夾分層與可重跑遷移（`v1.5.0`）、選用脫敏雲端鏡像／Gemini 視覺萃取／離線 Whisper 繁中字幕／自訂 LLM 端點（ADR-011、ADR-012，`v1.6.0`）、啟動即時增量同步與輪詢效能優化（`v1.6.1`–`v1.6.2`），以及內建防撕裂資料庫快照、高 DPI 原生桌面視窗互動與縮圖點選直開 LINE 原檔＋背景自動收回升級閉環（ADR-013，`v1.8.0`）。（`gh issue list`／`gh pr list`／`gh api repos/SanHsien/line-vault/dependabot/alerts?state=open`／`gh api repos/SanHsien/line-vault/code-scanning/alerts?state=open`／`gh run list -R SanHsien/line-vault -b main`／`gh release list -R SanHsien/line-vault`）

## 近期：可以直接動手
| 項目 | 為什麼 | 驗收方式 | 建議執行者 | 證據 |
| --- | --- | --- | --- | --- |
| （目前沒有） | 已授權解鎖之中期項目（雲端脫敏鏡像、Gemini 視覺萃取、Whisper 離線語音轉文字、自訂 LLM 端點）皆已完成並隨 `v1.6.0` 發佈；剩餘僅未觸發之背景排程項 | — | — | — |

## 中期：等條件成立再做
| 項目 | 觸發條件 | 驗收方式 | 建議執行者 | 證據 |
| --- | --- | --- | --- | --- |
| 分段量測正式金庫的同步耗時（來源掃描、資料庫寫入、聊天室分析、媒體掃描、畫面繪製），再決定優化哪一段 | 正式安裝版更新到含分頁載入的版本之後 | 五段各有毫秒數；首次建立、無變更再同步、少量新增、中途中斷四種情境都不漏、不重複 | 維護者執行、agent 分析 | `docs/DECISIONS.md` ADR-014 |
| 以 Windows 工作排程器在 LINE Vault 沒開著時也巡檢歸檔 | 實際出現「應用程式沒開、媒體過期而未歸檔」；先過 Windows 三問（偵測器與被監控物是否同生共死、既有機制是否已提供） | 工作排程器項目由 GUI 一鍵建立與移除；沒開 GUI 時增量歸檔成功；移除後無殘留；現有 `VaultAutoUpdater` 只在程序執行時巡檢，新機制不得與它重複同步同一批檔案 | Claude Opus | `line_vault/server.py`（`VaultAutoUpdater`）；原路線圖「未來願景」自動排程備份 |

## 刻意不做
| 不做什麼 | 理由 | 什麼情況下重新考慮 |
| --- | --- | --- |
| 提供命令列子命令（`stats`、`search`、`scan` 等） | 使用者明確要求純 GUI，所有功能須能在圖形介面完成（`docs/DECISIONS.md` ADR-005、`AGENTS.md:12`） | 維護者改變產品定位 |
| 非官方 LINE 帳號密碼或 QR 假客戶端登入，以及從 LINE 雲端強拉已過期媒體 | 極易觸發帳號封鎖與踢掉手機端；改採掃描本機快取加 E2EE 還原（`mission-reports/2026-10-31-line-vault.md:58`） | LINE 提供官方、允許個人帳號的匯出或讀取介面 |
| 未經使用者逐次確認就背景自動發送 LINE 訊息 | 預設僅將草稿填入 LINE 輸入框（`mode="stage"`）；唯有使用者於對話框明確勾選確認時才送出並驗證本機 `.edb` 回執與冪等鍵（ADR-013） | 不重新考慮未確認背景自動發送 |
| 要求使用者自己去聊天室翻找媒體來補齊快取，或讓前端露出破圖 | 改採「先乾淨顯示縮圖／卡片，30 天期限內點選自動開啟 LINE 該則媒體並於背景收回原檔」＋LINE 批次下載智慧配對，逾期項目直接檢視永久縮圖不破圖（`AGENTS.md:45-50`） | LINE 取消桌面視窗介面且快取目錄結構改變到無法關聯 |
| 引入 FastAPI、Flask、Electron 等外部 Web／桌面框架 | 零依賴、雙擊即啟動是產品賣點，也縮小攻擊面（`docs/DECISIONS.md` ADR-001） | 標準庫 `http.server` 無法滿足需求且有具體量測 |
| 保留多個舊 Release／Tag | 維護者的單一最新 Release／Tag 政策（`AGENTS.md:13`）；最新版是 v2.1.0，前一版 v2.0.0 已於 2026-12-25 刪除 | 維護者改變發布政策 |

## 維護方式
自有 repo，直接在 `main` 上工作，不開分支與 PR。依賴由 Dependabot（pip、github-actions 每週）與每週一的 `Dependency freshness` 追蹤；合併前 `pwsh -NoProfile -File tools\dev_check.ps1`（compileall、ruff、契約測試、文件連結）與 `pwsh -NoProfile -File tools\test_product.ps1`（產品測試）全綠，CI 在 Windows 上跑 Python 3.10–3.14。中英文件（`README`、本檔）同一個 commit 改。修 `REVIEW.md` 列的問題時回註修復 commit 與日期。查現況：`gh issue list -R SanHsien/line-vault`、`gh api "repos/SanHsien/line-vault/code-scanning/alerts?state=open"`、`gh run list -R SanHsien/line-vault -b main -L 8`。
