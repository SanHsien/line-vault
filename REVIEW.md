# Repository Review (Windows 11 Native)

- **Review Date**: 2026-12-04
- **Review Baseline**: `v1.6.2`
- **Target Repository**: `SanHsien/line-vault`
- **Primary Environment**: Windows 11 原生環境、PowerShell 7 / Windows PowerShell 5.1、Python 3.10–3.14、Node.js（前端回歸測試）
- **Status**: 無未解 P0/P1/P2/P3 程式碼缺陷；CI、CodeQL、依賴新鮮度與單一最新 Release `v1.6.2` 全數綠燈。

## 審查結論

`line-vault` 專為 Windows 11 桌面使用者打造，提供對抗 LINE 伺服器暫存過期的本地永久備份、內建 `.edb` 唯讀解密與貼圖／快取自動歸檔、毫秒級全文與中文子字串檢索、AI 待辦提取與本機 Whisper 離線語音轉文字，以及選用的機敏脫敏雲端鏡像、Gemini 視覺萃取與自訂 LLM 端點。專案採 **100% 純 GUI 桌面架構**，雙擊即可開啟獨立無邊框應用程式視窗，並在預設埠被佔用時自動獨佔退避至空閒埠。

本輪（2026-12-04）依維護者授權解除 100% 本機承諾限制後完成四大擴充與完整防呆審查：建立 `line_vault/redactor.py` 統一遮罩身分證／電話／Email／卡號／銀行帳號／密鑰、`db.py` `get_public_settings()` 遮罩所有 API 金鑰並新增轉寫與萃取快取表、Google Drive／Sheets／HTTPS Webhook 選用鏡像（預設關閉 + SSRF 阻擋）、Gemini Function Calling 兩階段脫敏確認與無金鑰時 UI 隱藏、本機 `pywhispercpp` 離線語音轉繁中字幕（官方 GGML 模型 SHA-256 強驗與繁簡正規化），以及自訂 LLM 端點對非本機主機外送警告與失敗／畸形回應處理，同時升級 `cryptography>=51.0.1` 並記錄執行檔體積對照（`14,892,385` -> `32,285,608` bytes）。

## 本輪實證與檢查

```text
git rev-parse HEAD -> 3c8c93a (v1.6.2)
gh repo set-default --view -> SanHsien/line-vault
python tools\check_dependency_freshness.py -> All declared dependencies are fresh
pwsh -NoProfile -File tools\dev_check.ps1 -> WINDOWS DEV CHECK GREEN (6 contract tests, 12 docs links OK)
pwsh -NoProfile -File tools\test_product.ps1 -> PRODUCT TESTS GREEN (141 pytest + 10 Node regression tests)
gh api repos/SanHsien/line-vault/code-scanning/alerts?state=open -> 0 open alerts
```

- 全代碼庫無 `os.system`、`shell=True`、`eval(`、`exec(` 或寬泛 `except Exception`／`BaseException`。
- 本機 API 具備 Origin／Host 白名單守衛、常數 allow-list CORS 與自我更新下載 URL／大小嚴格白名單驗證。
- 所有相對 Markdown 連結皆可解析，無斷鏈；嚴格阻絕個人資料、`.edb` 快照檔或金鑰落入版本控制。

## 已處理項目 (Remediated Findings)

| ID | 嚴重度 | 說明與處置方案 |
|---|---|---|
| R-01 | P1 | **純 GUI 架構與守護生命週期加固**：移除所有終端機子命令，改由 `line_vault/cli.py` 啟動獨立視窗；移除誤判多行程瀏覽器退出的 `app_proc.poll()` 並將心跳逾時放寬至 180 秒，杜絕背景失焦閃退。（修復 commit `7b801a2`，2026-11-02） |
| R-02 | P2 | **內建讀取引擎與未快取媒體安全降級**：支援唯讀解密本機 LINE 資料庫與快取自動打撈；未落地媒體與損毀快取區塊安全降級為待快取卡片與透明 PNG，杜絕破圖與外部看圖軟體報錯。（修復 commit `0dc7d47`、`99ae95f`，2026-11-02） |
| R-03 | P2 | **例外處理與單一版本來源契約**：全面消除寬泛 `except Exception`，由 `tools/tests/test_repo_contracts.py` 強制檢查並確保 `__version__` 為唯一版本號來源。（修復 commit `9284e07`，2026-11-08） |
| R-04 | P2 | **Windows 原生門禁與連結校驗**：建置 `tools/bootstrap_dev.ps1`、`tools/dev_check.ps1`、`tools/test_product.ps1` 與 `tools/check_links.py`，統一本機與純 Windows CI 驗收標準。 |
| R-05 | P1 | **修復 CodeQL 路徑注入 (`py/path-injection`) 與 SSRF (`py/full-ssrf`)**：實作 `_resolve_safe_scan_dir`、`_resolve_safe_reader_script` 與 `resolve_update_download_url`／`UpdateRedirectHandler`，限制更新下載僅允許本專案 GitHub Release 資產且設大小上限。（修復 commit `34c62a3`，2026-11-02） |
| R-06 | P1 | **本機 API Origin／Host 守衛與 HTTP Response Splitting 防護 (`py/http-response-splitting` #13)**：拒絕跨來源與偽造 Host 請求，`Access-Control-Allow-Origin` 僅回送允許清單常數而不回射請求標頭。（修復 commit `9284e07`、`d2d59a0`，2026-11-08） |
| R-07 | P1 | **Windows 埠位獨佔綁定與衝突自動退避**：新增 `_ExclusiveThreadingHTTPServer`（`allow_reuse_address = False` + `SO_EXCLUSIVEADDRUSE`）並於啟動前探測預設埠，防止與其他佔用 `8765` 的本機服務共綁劫持視窗。（修復 commit `905a36a`，2026-11-29） |
| R-08 | P2 | **資料庫查詢與寫入效能最佳化**：消除訊息批次重播時的重複 SQLite／FTS5 寫入、修正漢字子字串搜尋被跨聊天室 FTS token 遮蔽問題，並補建 `idx_media_message` 附件索引。（修復 commit `7a116ad`、`5ace0d0`、`4b41b40`，2026-12-02 ～ 2026-12-03） |
| R-09 | P2 | **中央與右側 AI 分析面板過期請求競態與錯誤 DOM 轉義**：於 `line_vault/static/app.js` 補齊 `centerRequestId` 與 `insightRequestId` sequence guard（避免過期回應與 404 覆蓋新聊天室或觸發多餘分析），錯誤改由 `textContent` 安全渲染。（修復 commit `7fe98de`、`32617bf`，2026-12-03） |
| R-10 | P2 | **本機驗收腳本與 CI 對齊**：於 `tools/test_product.ps1` 接入 `node --test tests/test_center_requests.cjs`，確保本機與 CI 同步執行 8 項前端回歸測試。（修復 commit `32617bf`，2026-12-03） |
| R-11 | P1 | **重複貼圖訊息無法顯示圖案**：`archiver.py` 改依 `message_id` 獨立註冊貼圖 `media_id`（磁碟共用同一份 `.png`），並於 `db.py` `search_messages` 補建 `idx_media_role_file` 索引與 `file_name` fallback 關聯，既有金庫免重同步即全數顯示。（修復 commit `949fb1f`，2026-12-03） |
| R-12 | P3 | **儀表板媒體總容量去重與依賴底限對齊**：`db.py` `get_dashboard_stats()` 改依 `vault_rel_path` 去重計算 `total_media_bytes`，並更新 `cryptography>=51.0.0`、`ruff>=0.17.6` 維持依賴新鮮度全綠。（修復 commit `7f7929a`，2026-12-04） |
| R-13 | P2 | **循環匯入、API 金鑰遮罩與底線分隔身分證脫敏修補**：修正 `line_vault/__init__.py` 常數前置避免分析模組循環匯入；`db.get_public_settings()` 全面隱藏設定金鑰並改以 `has_*` 布林暴露；`redactor.py` `_TW_ID_RE` 改採非英數邊界比對（修正含底線檔名漏脫敏），`transcriber.py` 補全常用簡繁對應並於本機 Ollama 請求略過環境 Proxy。（修復 commit `93035e4`，2026-12-04） |
| R-14 | P2 | **開啟程式未啟動背景更新與缺乏增量同步水位線**：修正 `cli.py` `launch_gui()` 未帶入 `enable_auto_updater=True` 之缺口，於 `db.py`、`line_reader.py`、`server.py` 與前端加入啟動即時增量同步（依 `last_sync_timestamp_ms` 與既有 `line_%` 最高時間戳自動接軌，僅同步上次之後的新增訊息並自動刷新 GUI）。（修復 commit `f62bd06`，2026-12-04） |
| R-15 | P1 | **啟動增量同步耗時過長與前端橫幅卡死**：修復前端 `pollStartupSyncStatus` 超過 90 秒放棄輪詢且未收起 `#globalSyncBanner` 的缺陷；將 `auto_link_cached_media_to_chats` 限定於增量變動聊天室與近期 `mtime` 快取、增量真實 DB 同步略過全目錄盲掃、`scan_and_archive_line_cache` 有專屬 bucket 時不再全盤 `rglob`，並移除 `VaultAutoUpdater` 重複重算全部 266 個聊天室洞察的迴圈。（修復 commit `3c8c93a`，2026-12-04） |

相關技術決策請參見 [`docs/DECISIONS.md`](docs/DECISIONS.md)，發展藍圖見 [`docs/ROADMAP.md`](docs/ROADMAP.md)，代理人指引請參見 [`AGENTS.md`](AGENTS.md)。
