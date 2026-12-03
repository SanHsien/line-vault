# Repository Review (Windows 11 Native)

- **Review Date**: 2026-10-31
- **Review Baseline**: `LV-02` Architecture Upgrade
- **Target Repository**: `SanHsien/line-vault`
- **Primary Environment**: Windows 11 原生環境、PowerShell 7 / Windows PowerShell 5.1、Python 3.10–3.14
- **Status**: 純圖形化桌面應用架構與維護門禁全面上線。

## 審查結論

`line-vault` 專為 Windows 11 桌面使用者打造，提供對抗 LINE 伺服器暫存過期的本地永久備份、毫秒級全文檢索與 AI 待辦提取能力。依據使用者反饋，本專案已全面捨棄指令列子命令模式，轉為 **100% 純 GUI 桌面架構**，雙擊即可開啟原生獨立無邊框應用程式視窗。

本專案同時建立了完整的 SanHsien 維護架構：雙語入口文件（繁體中文與英文鏡像）、Windows 11 原生 PowerShell 開發門禁、產品測試套件、純 Windows CI、依賴新鮮度追蹤與相對連結檢查。

## 本輪實證與檢查

```text
git rev-parse HEAD
gh repo set-default --view -> SanHsien/line-vault
pwsh -NoProfile -File tools\dev_check.ps1 -> WINDOWS DEV CHECK GREEN
pwsh -NoProfile -File tools\test_product.ps1 -> PRODUCT TESTS GREEN
```

- 全代碼庫無 `os.system`、`shell=True`、`eval(`、`exec(` 或 `except Exception: pass`。
- 所有相對 Markdown 連結皆可解析，無斷鏈。
- 嚴格阻絕個人資料、`.edb` 快照檔或金鑰落入版本控制。

## 已處理項目 (Remediated Findings)

| ID | 嚴重度 | 說明與處置方案 |
|---|---|---|
| R-01 | P1 | **純 GUI 架構轉換**：依使用者要求移除所有終端機指令（`stats`, `search`, `scan`, `seed` 等），改由 `line_vault/cli.py` 自動啟動獨立應用程式視窗，所有操作均可在 GUI 完成。 |
| R-02 | P2 | **`line-desktop-mcp` 讀取引擎橋接**：實作 `sync_from_mcp_reader`，可直接利用本機記憶體讀取模組取得最新對話與金鑰，全自動在過期前歸檔原檔。 |
| R-03 | P2 | **例外處理強化**：消除代碼庫中所有 `except Exception: pass`，針對 SQLite、檔案 I/O、Subprocess 均使用具體型別捕獲與結構化回傳。 |
| R-04 | P2 | **Windows 原生門禁建置**：導入 `tools\bootstrap_dev.ps1`、`tools\dev_check.ps1` 與 `tools\test_product.ps1`，規範統一驗收標準。 |
| R-05 | P2 | **依賴版本落地**：依 PyPI 最新現行版將 `cryptography`、`pytest`、`ruff` 底限提升，確保依賴新鮮度檢查綠燈。 |
| R-06 | P3 | **相對文件連結校驗**：導入 `tools/check_links.py` 並納入自動化門禁，防止任何文件斷鏈。 |
| R-07 | P1 | **修復 CodeQL Alert #1 (`py/path-injection`)**：於 `line_vault/server.py` 實作 `_resolve_safe_scan_dir` 與 `_resolve_safe_reader_script`，使用 `os.path.normpath(os.path.realpath(...))` 搭配 `startswith(base_root)` 嚴格限制掃描路徑範圍，並附路徑穿越攔截測試。 |
| R-08 | P2 | **Windows 獨立執行檔編譯與單一 Release 政策**：透過 `tools/build_release.ps1` 與 PyInstaller 編譯 `LINE-Vault-win64.exe`（支援 `sys._MEIPASS` 內嵌靜態資源），維持單一最新 Release / Tag 與 `main` 分支保護。 |
| R-09 | P2 | **右側 AI 分析面板過期請求競態與錯誤 DOM 轉義**：於 `line_vault/static/app.js` 的 `loadChatInsight` 補上 `insightRequestId` sequence guard（避免過期 404 觸發 `POST /api/analyze` 與覆蓋新聊天室），並改由 `renderInsightLoadError` 以 `textContent` 安全輸出錯誤；補齊 `tests/test_center_requests.cjs` 回歸測試。（修復 commit `32617bf`，2026-12-03） |
| R-10 | P2 | **本機驗收腳本與 CI 對齊**：於 `tools/test_product.ps1` 接入 `node --test tests/test_center_requests.cjs`，避免本機門禁漏測前端回歸。（修復 commit `32617bf`，2026-12-03） |
| R-11 | P1 | **重複貼圖訊息無法顯示圖案**：`archiver.py` 原以 `m_stk_<STKID>` 作為全域主鍵導致同貼圖僅首則訊息有 `media_files` 關聯；改為依 `message_id` 獨立註冊並於 `db.py` `search_messages` 補建 `idx_media_role_file` 索引與 `file_name` fallback 關聯，既有資料庫無須重新同步即可全數顯示。（修復 commit `949fb1f`，2026-12-03） |
| R-12 | P3 | **儀表板媒體總容量去重與依賴底限對齊**：`db.py` `get_dashboard_stats()` 改依 `vault_rel_path` 去重計算 `total_media_bytes` 避免共用實體貼圖重複累計容量，並更新 `cryptography>=51.0.0`、`ruff>=0.17.6` 維持依賴新鮮度全綠。（修復 commit `7f7929a`，2026-12-04） |

相關技術決策請參見 [`docs/DECISIONS.md`](docs/DECISIONS.md)，發展藍圖見 [`docs/ROADMAP.md`](docs/ROADMAP.md)，代理人指引請參見 [`AGENTS.md`](AGENTS.md)。
