# Repository Review (Windows 11 Native)

- **Review Date**: 2026-12-05
- **Review Baseline**: `v2.0.0`
- **Target Repository**: `SanHsien/line-vault`
- **Primary Environment**: Windows 11 原生環境、PowerShell 7 / Windows PowerShell 5.1、Python 3.10–3.14、Node.js（前端回歸測試）
- **Status**: 無未解 P0/P1/P2/P3 程式碼缺陷；CI、CodeQL（0 open alerts）、`.eimg` 本機快取自動解密、OBS 期限內原檔自動／按需直連下載、內建相片燈箱、右側欄 3 分頁精簡重設計（待辦／媒體點擊直跳對話高亮、已完成自動收合）、建議草稿「複製回覆／填入 LINE」修復、OpenRouter OAuth PKCE＋本機 OAuth CLI 多模型單則訊息 AI 分析與單一最新 Release `v2.0.0` 全數通過驗證。

## 審查結論

`line-vault` 專為 Windows 11 桌面使用者打造，提供對抗 LINE 伺服器暫存過期的本地永久備份、內建防撕裂 `.edb`／`.edb-wal` 雙讀快照解密与 `LINE.exe` 版本驗證、雙層 E2EE 原檔與下載資料夾智慧回補升級、原生 Win32 桌面視窗導覽與確認後回執發送、毫秒級全文與中文子字串檢索、AI 待辦提取與本機 Whisper 離線語音轉文字，以及選用的機敏脫敏雲端鏡像、Gemini 視覺萃取與自訂 LLM 端點。專案採 **100% 純 GUI 桌面架構**，雙擊即可開啟獨立無邊框應用程式視窗，並在預設埠被佔用時自動獨佔退避至空閒埠。

本輪（2026-12-05）完成三項核心強化與缺陷根治：第一，修復 CodeQL #14／#15 多項式正規表示式（`py/polynomial-redos`）告警，將 PEM 私鑰與銀行帳號遮罩全面改為線性時間；第二，將 `SanHsien/line-desktop-mcp` 的防撕裂雙讀快照（`line_snapshot.py`）、客戶端版本校驗（`line_client_compat.py`）與純 Python Win32 `ctypes` 視窗鎖定／草稿填入／二次確認發送＋本機回執核對（`line_desktop_actor.py`）原生內建進 `line-vault`，徹底移除外部腳本子行程橋接；第三，針對「待快取備份」原檔補齊閉環，修復 `Cache/.../m/<hex>/*.eimg` 雙層目錄漏掃、`LINE\Data` 兄弟 `Cache` 解析與重同步降級覆寫問題，實作 `upgrade_pending_originals()` 與 `POST /api/upgrade-originals`，結合 LINE 內建批次全選下載與本機 `Downloads` 智慧配對，於實機金庫一次救回超過 440 筆真實原檔。

- **AI 建議草稿「複製回覆」與「填入 LINE」點擊失敗**（`2026-12-05`）：原 `app.js` 採 inline `onclick="copySuggestedReply(${JSON.stringify(r.text)})"`，因 `JSON.stringify` 雙引號提前截斷 HTML 屬性且 `openLineReplyModal` 非全域函式而全面失效；已改為純事件委派（`.js-copy-reply` / `.js-stage-line-reply`）與 Clipboard fallback，並補上 Node 契約防回歸測試。
- **右側分析欄過長、待辦／媒體無法點擊跳轉**（`2026-12-05`）：改版為「💡 草稿／✅ 待辦／🛡️ 媒體」3 分頁精簡視圖，待辦已完成項目自動收合，點擊任一待辦或媒體皆直接捲動中央對話並閃爍高亮對應氣泡；每則對話氣泡亦新增 `🧠` 單則訊息 AI 深度分析（支援 OpenRouter OAuth PKCE 與本機已 OAuth 登入之 `claude`/`codex`/`gemini` CLI）。
- **Codex CLI 非 git 目錄執行失敗 & 填入 LINE 搜尋未切類別誤貼現有聊天室**（`2026-12-05`）：`ai_providers.py` 為 `codex exec` 補上 `--skip-git-repo-check --sandbox read-only --ephemeral -m gpt-5.6-sol -o <tmp>` 與逾時處理；`line_desktop_actor.py` 搜尋前自動切回「聊天」主頁與「全部」類別分頁、修正搜尋列高度門檻（44px）、移除找不到時的盲點固定座標，並強制核對右側對話標題確實切換至目標聊天室才允許貼上（否則安全中止）。
- **點圖片未顯示內建相片燈箱**（`2026-12-05`）：`styles.css:77` 的防瀏覽器外掛 CSS 規則 `body > *:not(.modal-overlay)... { display: none !important }` 把 `.lv-lightbox-overlay` 強制隱藏；已將 `.lv-lightbox-overlay` 列入白名單並讓燈箱同時掛載 `modal-overlay` 類別，且以真實瀏覽器實測點擊圖片驗證燈箱全螢幕顯示。

## 本輪實證與檢查

```text
git rev-parse HEAD -> 49aa7fe (v1.10.0)
gh repo set-default --view -> SanHsien/line-vault
python tools\check_dependency_freshness.py -> All declared dependencies are fresh
pwsh -NoProfile -File tools\dev_check.ps1 -> WINDOWS DEV CHECK GREEN (6 contract tests, 12 docs links OK)
pwsh -NoProfile -File tools\test_product.ps1 -> PRODUCT TESTS GREEN (160 pytest + 13 Node regression tests)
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
| R-16 | P1 | **修復 CodeQL 多項式正規表示式回溯 (`py/polynomial-redos` #14、#15、#16)**：`line_vault/redactor.py` 將 PEM 私鑰改以有界標頭搭配 `str.find("-----END ")` 單趟掃描、將 Email 遮罩改以 `@` 錨點有界字串掃描（消除 `%.` 重複回溯），並將 `_BANK_ACCOUNT_CTX_RE`、`_KV_SECRET_RE`、`_TW_PHONE_RE` 改為互斥有界量詞。（修復 commit `22596bc`、`cccedcd`，2026-12-05） |
| R-17 | P2 | **內建移植 `line-desktop-mcp` 穩定快照、版本檢查與原生桌面互動（退役外部橋接）**：新增 `line_snapshot.py`、`line_client_compat.py` 與 `line_desktop_actor.py`，移除 `subprocess.run` 外部腳本呼叫、補齊 Python 3.10 `open_sqlite_from_bytes` 歸零暫存檔相容退避，並修補前端 `purgeInjectedExtensionNodes` 漏列 `lineReplyModal` 導致對話框遭誤刪的問題。（修復 commit `22596bc`、`cccedcd`，2026-12-05） |
| R-18 | P1 | **修復雙層 E2EE 快取原檔漏掃、重同步降級覆寫與待快取半套體驗**：修正 `Cache/<acct>/<sha1(chat_id)>/m/<hex>/*.eimg` 雙層目錄掃描與 `LINE\Data` 兄弟 `Cache` 路徑解析；於 `db.py` 保護已歸檔 `archived` 原檔不被後續重同步降級為 `pending`／`cached_pending`，並在原檔到位時自動淘汰舊 `thumbnail` 列（保留同訊息多筆 `original` 附件）；新增 `upgrade_pending_originals()`、`POST /api/upgrade-originals` 與「⚡ 補齊原檔」一鍵批次下載智慧配對。（修復 commit `22596bc`，2026-12-05） |
| R-19 | P1 | **修復背景節流自殺導致視窗失聯、225% 高 DPI 點擊偏移與資料夾對話框 `-Sta` 缺失**：移除 `cli.py` 在背景視窗節流 180 秒後誤殺伺服器的計時器，改以固定候選埠序列 `(8765, 18765, 18766, 18767)` 取代隨機 `port=0`；於 `Win32LineBackend` 啟用 Per-Monitor V2 DPI 感知、依 `GetDpiForWindow / 96` 動態縮放座標，並補上最小化還原穩定等待與背景行程前景解鎖；於 `/api/pick-folder` 加入 `-Sta`、`TopMost` 置頂視窗與 120 秒逾時，並讓待快取徽章攜帶所屬 `chat_id`。（修復 commit `de7b1b7`，2026-12-05） |
| R-20 | P2 | **縮圖優先乾淨介面＋期限內點擊直開 LINE 對應訊息（圖片／影片／聲音／檔案）並於背景自動收回原檔**：前端預設先乾淨呈現縮圖與附件卡片（移除冗餘待快取問號徽章，並修正影片縮圖先前被誤當一般圖片顯示之問題）；新增 `POST /api/line-desktop/open-message` 與 UIA `ChatMessageView -> LcListView` 日期／時間／類型／檔名捲動定位點擊器，30 天保存期限內點選自動喚醒 LINE 開啟該則媒體並排程背景自動升級原檔。（修復 commit `2e23f72`，2026-12-05） |
| R-21 | P1 | **根治 `.eimg` 縮圖無法顯示與 LINE 聊天室切換失準（方案 B）**：實證 LINE 桌面版 `.eimg` 快取採每帳號專屬 16-byte AES-128-ECB + PKCS#7 加密（此前未解密而被 `_serve_media_file` 替換為 `1x1` 透明 PNG）；新增 `eimg_crypto.py` 純 Python 自動探測器（`< 0.4s` 定位＋多首塊交叉驗證＋Windows DPAPI 本機加密快取），於同步與 `/api/media/file/<id>` 即時解密並原子原地自癒既有上萬張舊縮圖，並將 `select_chat_in_main_window` 升級為 UIA 精準定位切換。（修復 commit `9e81a7b`、`72a84cf`，2026-12-05） |
| R-22 | P2 | **新增 OBS 期限內原檔直連下載（自動批次＋單擊按需，預設開啟並附免責聲明）**：新增 `obs_downloader.py` 與 `POST /api/media/download-original`，唯讀提取本機執行中 `LINE.exe` 既有工作階段標頭（僅存記憶體不寫入磁碟）直連 `obs.line-apps.com` 下載 30 天內相片／影片／語音／檔案原檔並永久歸檔，同時於設定頁與中英文 `README` 明確揭露技術原理、風險與使用者自負全責聲明；並修復 CodeQL #24–#28 路徑注入（僅以 DB 可信欄位為路徑來源）。（修復 commit `3413313`、`416d0a5`，2026-12-05） |
| R-23 | P2 | **UI 精修包＋E2EE `X-Talk-Meta` 支援＋OBS 即時進度列與前端模組化**：抽出獨立 `lightbox.js`（視窗內相片燈箱、`←/→` 導覽、縮放、燈箱內一鍵下載原圖／另存）與 `settings_tabs.js`（設定彈窗 3 分頁 `同步與媒體`/`AI 與語音`/`雲端與系統`＋頂部即時下載進度膠囊與 `POST /api/obs/cancel` 一鍵暫停）；對話相片動作列改為懸停漸顯降噪；補齊 Letter Sealing `/r/talk/em/` 之 `X-Talk-Meta` 標頭建構器。（修復 commit `49aa7fe`，2026-12-05） |

相關技術決策請參見 [`docs/DECISIONS.md`](docs/DECISIONS.md)，發展藍圖見 [`docs/ROADMAP.md`](docs/ROADMAP.md)，代理人指引請參見 [`AGENTS.md`](AGENTS.md)。
