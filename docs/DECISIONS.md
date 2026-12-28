# 架構決策紀錄 (Architecture Decision Records)

本文檔記錄 `line-vault` 核心技術架構與關鍵演進決策。

---

## ADR-001: 零外部框架依賴與原生桌面應用視窗

- **狀態**：已採用 (Accepted)
- **背景**：一般桌面 Web 應用常依賴 FastAPI、Flask 或 Electron，造成體積龐大、冷啟動緩慢與環境依賴繁雜。
- **決策**：
  - 後端採用 Python 標準庫 `http.server.ThreadingHTTPServer`，提供多執行緒並行 REST API 服務。
  - 前端採用純 Vanilla JavaScript 與原生 CSS Dark Mode，零建置步驟（Zero Build Step）。
  - 桌面視窗透過微軟 Edge 或 Google Chrome 內建之 `--app=http://127.0.0.1:<port>` 獨立視窗模式啟動，兼具原生桌面無邊框體驗與極速載入特性。
- **後果**：系統無需安裝 Node.js 或複雜 Web 框架，雙擊即可瞬間啟動，執行緒安全由資料庫鎖保護。

---

## ADR-002: 符合 LINE Encryption Overview v2.2 規格之 E2EE 媒體還原

- **狀態**：已採用 (Accepted)
- **背景**：LINE 電腦版接收的照片、影片與檔案具有端對端加密（E2EE）保護，直接提取快取檔案無法閱讀。
- **決策**：
  - 嚴格依照 LINE 官方加密規格實作：
    1. 使用 HKDF-SHA256（`salt=None`，`info=b"FileEncryption"`）從 32 位元組 Key Material 衍生 76 位元組密鑰。
    2. 分割為 `enc_key`（32B）、`mac_key`（32B）與 `iv`（12B + 4B 零填充）。
    3. 驗證密文後方 32 位元組 HMAC-SHA256 標籤之完整性。
    4. 使用 AES-256-CTR 解密還原二進位資料。
    5. 透過 Magic Bytes 自動探測還原原始副檔名（`.png`, `.jpg`, `.mp4`, `.pdf`, `.zip` 等）。
- **後果**：能夠在本地將已快取之加密檔案百分之百還原為未過期原檔，永久存檔。

---

## ADR-003: SQLite3 WAL 模式、FTS5 全文檢索與 CJK LIKE 容錯

- **狀態**：已採用 (Accepted)
- **背景**：歷史訊息量龐大，標準關聯式查詢在模糊搜尋時效能不彰。
- **決策**：
  - 資料庫開啟 `PRAGMA journal_mode = WAL;`，允許讀寫並行且防範崩潰損毀。
  - 建立 `messages_fts` 虛擬資料表，支援即時全文檢索。
  - 若特定環境之 SQLite 未啟用 FTS5，系統自動無縫降級至複合 `LIKE` 模式，確保功能不中斷。
- **後果**：毫秒級搜尋數十萬則歷史對話，並具備優異容錯彈性。

---

## ADR-004: 與 `line-desktop-mcp` (`line-reader.py`) 的安全子行程橋接

- **狀態**：已由 ADR-013 取代 (Superseded by ADR-013)
- **背景**：Windows LINE 桌面版將對話與金鑰保存在加密的 `.edb` / WAL 資料庫中。`line-desktop-mcp` 已具備受限唯讀記憶體探針與解碼能力。
- **決策**：
  - 在 `MediaArchiver` 實作 `sync_from_mcp_reader` 方法，透過標準 `subprocess.run`（無 `shell=True`）呼叫 `line-reader.py`。
  - 取得最近對話清單、訊息紀錄與媒體 `keyMaterial`、`declaredBytes`。
  - 在檔案過期前，自動自快取資料庫尋找匹配檔案，解密並歸檔至金庫。
- **後果**：免除重複開發底層記憶體探針的維護成本，直接複用成熟安全的本機唯讀架構。

---

## ADR-005: 100% 純 GUI 桌面導向（捨棄 CLI 介面）

- **狀態**：已採用 (Accepted)
- **背景**：使用者明確反饋「不想用 CLI 介面，改純 GUI 介面」。
- **決策**：
  - 移除終端機命令列子命令（如 `line-vault stats`、`line-vault search`、`line-vault scan` 等）。
  - 將所有設定、掃描、MCP 同步、範例載入與 AI 分析操作整合至前端 GUI（頂部設定彈窗與對話面板）。
  - 雙擊 `start_line_vault.bat` 使用 `pythonw` 啟動，完全隱藏命令提示字元黑視窗。
- **後果**：大幅降低使用者操作門檻，符合一般桌面使用者的直覺習慣。

---

## ADR-006: CodeQL `py/path-injection` 路徑正規化白名單與 PyInstaller 單一執行檔封裝

- **狀態**：已採用 (Accepted)
- **背景**：GitHub CodeQL 針對 `POST /api/scan-line` 與 `POST /api/sync-mcp` 提出 `py/path-injection` 警告；同時 Windows 使用者需要免安裝 Python 環境即可執行的 `.exe` 單一執行檔。
- **決策**：
  - 所有由 HTTP JSON Body 傳入之自訂路徑皆須經過 `os.path.normpath(os.path.realpath(...))` 正規化，並以 `if not fullpath.startswith(base_root):` 強制驗證位於授權根目錄內，預設路徑則直接由伺服器端環境變數組裝，徹底消除外部不可信路徑注入。
  - `create_server()` 支援 `getattr(sys, "_MEIPASS", None)` 資源定位，並透過 `tools/build_release.ps1` 呼叫 PyInstaller 產出無黑窗獨立執行檔 `LINE-Vault-win64.exe` 與 `LINE-Vault-v1.0.0-win64.zip`。
  - 版本採語意化版本（SemVer `v1.0.0`），直接推送 `main` 並開啟 GitHub 分支保護（禁止刪除分支、要求 `analyze` 與 `test (3.12)` 狀態檢查），Release 與 Tag 僅保留最新一版。

---

## ADR-007: 瀏覽器設定檔隔離（阻絕第三方擴充套件廣告注入）與前端 JS 語法機械驗證防線

- **狀態**：已採用 (Accepted)
- **背景（實機教訓）**：
  1. 初版 `cli.py` 呼叫 `msedge.exe --app=http://127.0.0.1:8765` 時未指定獨立 `--user-data-dir` 與 `--disable-extensions`，導致 Chromium 直接沿用使用者預設瀏覽器設定檔並載入第三方閱讀外掛（「AI 速讀」），在視窗左下角注入外掛推廣白框。
  2. 初版 `app.js` 在 `renderInsight()` 結尾多出一個 `}`，導致 `DOMContentLoaded` 區塊提前閉合並觸發瀏覽器 `SyntaxError`，造成左側清單卡在「載入中...」且所有 UI 按鈕點擊無效；而當時 `pytest` 僅以字串比對檢查 `/app.js`，未驗證 JS 括號結構與執行期 DOM 渲染。
  3. 頂部 `.app-header` 未設定 `flex-wrap: wrap`，在非最大化視窗（1280px）下最右側按鈕遭裁切。
- **決策**：
  1. `cli.py` 啟動桌面視窗時強制指定隔離設定檔 `--user-data-dir=<vault_dir>/.gui_profile` 並加上 `--disable-extensions`、`--disable-component-extensions-with-background-pages`、`--disable-features=Translate,EdgeSidebar,msEdgeSidebarV2`，搭配 CSS 與 `MutationObserver` 雙重屏蔽非原生容器節點，徹底杜絕任何第三方擴充套件注入。
  2. `.app-header` 改為 `flex-wrap: wrap` 自適應排版與橫向膠囊 KPI 卡片，並內建「❓ 使用說明」視窗與中央「🚀 3 步快速開始與測試指南」互動面板。
  3. 在 `tests/test_line_vault.py` 新增 `test_frontend_js_syntax_and_dom_ids_integrity` 機械防線，逐行檢查 `app.js` 括號／字串／模板語法平衡、防止根區塊提前閉合，並強制驗證所有 `document.getElementById` 與 `index.html` 100% 對齊。
  4. **重要教訓（2026-10-31）**：
     - `tools/build_release.ps1` 在重新編譯 `dist/LINE-Vault-win64.exe` 時若執行 `Stop-Process` 釋放檔案鎖定，卻未在編譯完成後自動重啟背景服務（`--no-window`），會導致使用者已開啟在桌面上的 `http://127.0.0.1:8765` 視窗失去後端連線，點擊任何按鈕（載入範例、重新分析全部、匯入文字、同步資料庫、掃描快取）皆因 `ERR_CONNECTION_REFUSED` 顯示失敗。已在 `build_release.ps1` 結尾強制自動重啟背景服務。
     - PyInstaller 封裝後的 `sys.executable` 指向 `LINE-Vault-win64.exe` 本身而非 `python.exe`，因此本機 LINE 讀取引擎必須直接以原生 Python 模組（`line_vault/line_reader.py` 的 `BuiltinLineReader`）在行程內（In-process）執行，絕不可在預設路徑下透過 `subprocess.run([sys.executable, ...])` 呼叫外部 `.py` 腳本。

---

## ADR-008: 自動更新下載端點（`/api/download-update`）只收本專案 release 資產（CodeQL `py/full-ssrf`）

- **狀態**：已採用 (Accepted)
- **背景**：CodeQL 告警 #12（`py/full-ssrf`，`server.py` 的 `urlopen`）指出請求 URL 完全取決於使用者提供的值。原寫法只用 `startswith("https://github.com/")` 或 `startswith("https://objects.githubusercontent.com/")` 判斷，之後 `urlopen` 會無條件跟隨 redirect、整份回應讀進記憶體。這代表：任何 `github.com` 路徑（包含別人的 repo 的 release）都能被抓下來存成「更新檔」；GitHub 回的 redirect 目標沒有限制；沒有大小上限；含控制字元的 URL 會丟出未被捕獲的 `http.client.InvalidURL`。內網與 loopback 位址、`file:`、非 https、DNS rebinding 在原寫法下**不可**直接達成（主機被前綴固定在 `github.com`），風險在於 redirect 與「抓到非本專案的檔案」（以上依程式碼推論，未實測利用），所以判定為真的告警而不是誤報。
- **決策**：
  1. `resolve_update_download_url()` 以 `urllib.parse.urlsplit` 解析，只接受 `https://github.com/SanHsien/line-vault/releases/latest/download/<asset>` 與 `.../releases/download/<tag>/<asset>`：主機必須恰為 `github.com`，不得帶使用者資訊、埠、query、fragment、空白、控制字元或反斜線；`<tag>`、`<asset>` 只允許 `[A-Za-z0-9._-]`，且 `<asset>` 副檔名限 `.exe`／`.zip`。通過後的 URL 由專案常數與兩個已驗證片段重新組出，不回傳原字串。未提供 URL 時沿用「最新 Release 的固定檔名」。不合格的 URL 回 400，不再靜默改用預設值。
  2. `UpdateRedirectHandler` 只允許 redirect 到 `github.com`、`objects.githubusercontent.com`、`release-assets.githubusercontent.com` 的 https 預設埠，其餘（含 `http:`、`file:`、loopback、內網、他站）一律以 `HTTPError` 中止，最多 5 次。
  3. `fetch_update_asset()` 會在送出請求前再驗證一次 URL，以 1 MiB 分塊讀取，超過 `MAX_UPDATE_DOWNLOAD_BYTES`（512 MiB）或 `Content-Length` 超限即中止。
  4. 端點捕獲 `URLError`、`http.client.HTTPException`、`TimeoutError`、`OSError`、`ValueError`，以結構化 500 回應。
- **後果**：前端不需改動（`app.js` 送的是 `/api/check-update` 回傳的 `download_exe_url`，恰為本專案 release 資產）。`tests/test_update_download_security.py` 以性質測試釘住：各種偽造主機、他人 repo、非 release 路徑、私有位址與控制字元都被拒；真實本機 302 不會被跟隨到 loopback 服務；超大回應被拒。
- **後續驗證**：2026-11-08 `gh api repos/SanHsien/line-vault/code-scanning/alerts/12` 回 `state: fixed`（`fixed_at` 2026-11-02T03:06:26Z），CodeQL 重新掃描後已關閉告警；該端點能被任何網頁觸發的缺口由 ADR-010 處理。

---

## ADR-009: 專案指令檔只留 `AGENTS.md`

- **狀態**：已採用 (Accepted)
- **背景**：`CLAUDE.md`、`GEMINI.md` 只是指向 `AGENTS.md` 的入口，核心提醒（純 GUI、直推 `main`、單一 Release、媒體不破圖、完成前跑 `dev_check` 與 `test_product`）`AGENTS.md` 都有。
- **決策**：刪除這兩個檔，`tools/check_links.py`、`tools/tests/test_repo_contracts.py` 的清單同步移除。維護者授權決定。
- **後果**：代理的指令只有一處要維護；沒有遺失內容。

---

## ADR-010: 本機 REST API 只服務本機自己的 Origin 與 Host

- **狀態**：已採用 (Accepted)
- **背景**：伺服器只綁 `127.0.0.1`，但每個回應都送 `Access-Control-Allow-Origin: *`，且全程式沒有 Origin 或 Host 驗證（依程式碼判斷，未實測利用）：使用者瀏覽任何網頁時，該網頁可對 `127.0.0.1:8765` 讀取聊天資料並呼叫 `POST /api/shutdown`、`DELETE /api/chats/<id>`、`POST /api/download-update`；DNS rebinding 同理。
- **決策**：`VaultRequestHandler._guard_request()` 在 `do_GET`／`do_POST`／`do_DELETE`／`do_OPTIONS` 一開始執行：`Host` 必須恰為 `127.0.0.1:<port>`、`localhost:<port>` 或 `[::1]:<port>`；若帶 `Origin`，必須是上述三者的 `http://` 形式。不符一律回 403，且不送任何 CORS 標頭。`_send_cors_headers()` 不再送 `*`，只在 Origin 是本機自己時原樣回送。沒有 Origin 的請求（網址列、curl、MCP 客戶端）不受影響；前端 `app.js` 的 fetch 寫法不需改。
- **後果**：`tests/test_local_api_guard.py` 以性質測試釘住：外站 Origin 的讀取、寫入、預檢都得 403 且無 `Access-Control-Allow-Origin`；錯誤 Host（含 `127.0.0.1.evil.example`、別的埠）得 403；本機自己的 Host 與 Origin 正常；任何路徑都不送 `*`。`SECURITY.md` 的本機防護原則補第 4 條。
- **未涵蓋 / 殘留**：同一台機器上其他程式本來就能直接連 loopback，這個守衛不防本機程序；`--host` 綁到非 loopback 位址的情境不在支援範圍。同日一併把 `server.py` 的 5 處 `except Exception` 收斂為明確型別（`EXPECTED_ANALYSIS_ERRORS`＝`ValueError`、`sqlite3.Error`、`OSError`，更新檢查則為 `OSError`、`ValueError`、`http.client.HTTPException`），契約測試 `tools/tests/test_repo_contracts.py` 現在擋 `except Exception`／`except BaseException`；程式缺陷（例如 `TypeError`）不再被包成一般 500，會直接浮現。

---

## ADR-011: 選用雲端鏡像、Gemini 視覺 Function Calling 與自訂 LLM 端點之資料外送邊界、脫敏與逐次確認機制

- **狀態**：已採用 (Accepted)
- **背景**：維護者於 2026-12-04 明確放寬「100% 本機、無外部上傳」承諾，核准啟用原路線圖中期項目的三項外部 AI／雲端擴充功能（Google Drive／Sheets 鏡像、Gemini 視覺萃取收據／合約、自訂 Ollama／OpenAI 相容 LLM 端點）。若直接將原始對話或檔案送往外部端點，仍存在身分證字號、金融卡號、電話、Token 外洩與靜默誤觸風險。
- **決策**：
  1. **預設零外送（Opt-In by Default）**：`cloud_mirror_enabled` 預設為 `False`，`llm_mode` 預設維持 `local_rules`，未設定 `gemini_api_key` 時 UI 完全不渲染 Gemini 萃取按鈕（`has_gemini_api_key` 為 `False`）而非顯示後點擊報錯。
  2. **本機金鑰安全儲存與遮罩**：`cloud_mirror_token`、`gemini_api_key`、`llm_api_key` 只存於本機 `<vault_dir>/settings.json`（受 `.gitignore` 排除），不進程式碼或日誌；`GET/POST /api/settings` 透過 `db.get_public_settings()` 永遠只回傳空字串與 `has_*` 布林狀態，更改至新的非 loopback 端點自動重置 `llm_egress_confirmed`。
  3. **統一前置與二次脫敏（`line_vault/redactor.py`）**：外送雲端鏡像、Gemini 提示／對話附註與非本機自訂 LLM 前，一律以 `redact_sensitive_text()` 遮罩台灣身分證字號（包含以底線串接之檔名）、手機／市話、Email、Luhn 信用卡號、銀行帳號及 Bearer／API 金鑰為 `[REDACTED_*]`。
  4. **SSRF 與明確人工確認**：Webhook 鏡像強制限定 public `https://` 並擋下 loopback 與私有網段；Gemini 萃取採「`extract-preview` 預覽 -> 前端逐檔案勾選確認 -> `confirmed: true` 呼叫 Function Calling」兩階段確認；非 `127.0.0.1`／`localhost`／`[::1]` 的自訂 LLM 端點在 GUI 顯示醒目外送提示，未勾選確認前於後端以 HTTP `403` 拒送（本機 loopback 端點則明確略過環境 Proxy 直連）。
- **後果**：維護既有的純本機預設體驗同時，讓使用者能在充分知情與最小風險下取用雲端備份與結構化 AI 萃取；`README.md`、`README.en.md` 與 `SECURITY.md` 同步更新為「預設本機離線、選用外送可稽核」。

---

## ADR-012: 本機 Whisper 離線語音轉文字與模型 SHA-256 驗證及執行檔體積取捨

- **狀態**：已採用 (Accepted)
- **背景**：使用者授權接受執行檔體積膨脹以解鎖本機離線語音轉繁體中文字幕（`ggml` 推論，不傳送音檔至雲端）。需兼顧 Python 3.10–3.14 Windows CI 相容性、零倉庫體積污染、模型下載完整性與無主控台視窗（`--noconsole`）穩定性。
- **決策**：
  1. 採用提供完整 Windows x64 `cp310`–`cp314` 預編譯 wheel 的 **`pywhispercpp>=1.5.1`**（於 `build_release.ps1` 加入 `--hidden-import pywhispercpp.model --collect-all pywhispercpp` 收納 `_pywhispercpp*.pyd`、`whisper-*.dll`、`ggml-*.dll` 與 `numpy`）。
  2. 模型檔（`tiny` / `base` / `small` GGML weights）**不進 git repo**；僅於使用者在設定頁主動下載或首次點擊語音訊息「🎙️ 離線轉繁中字幕」時下載至 `<vault_dir>/models/` `.part` 暫存檔，強制比對內建官方 HuggingFace `ggerganov/whisper.cpp` **SHA-256 雜湊**，不符即刻刪除並拒絕載入。
  3. 透過標準庫 `wave` + `numpy` 直接解碼／重採樣 PCM WAV 至 16 kHz mono `float32`（其餘壓縮音訊呼叫 `ffmpeg`），關閉 stderr 重導與進度輸出確保 PyInstaller `--noconsole` 模式安全，將繁簡正規化後的字幕存於 `audio_transcripts` SQLite 資料表供離線快取顯示。
- **後果**：獨立 Windows 執行檔 `LINE-Vault-win64.exe` 由 `v1.5.0` 的 **`14,892,385` bytes（`14.20 MiB`）** 增加至 `v1.6.0` 的 **`32,285,608` bytes（`30.79 MiB`）**（`+17,393,223` bytes），仍在單檔快速啟動合理範圍內，且語音轉譯全程於使用者本機離線執行。

---

## ADR-013: 將 `line-desktop-mcp` 穩定性快照、版本檢查與桌面視窗互動原生內建並退役外部橋接

- **狀態**：已採用 (Accepted)
- **背景**：使用者於 2026-12-05 指示解決 CodeQL #14／#15 多項式正規表示式告警，並依序落地「方案 A（防撕裂快照與版本校驗）」與「方案 B（開窗、填入回覆草稿與確認後發送）」，且明確規定**將 `SanHsien/line-desktop-mcp` 核心能力直接移植進 `line-vault` 內建，禁止使用外部行程呼叫或 MCP 橋接**。
- **決策**：
  1. **CodeQL `py/polynomial-redos` 線性化（`line_vault/redactor.py`）**：將 PEM 私鑰遮罩改為有界標頭正規表示式搭配 `str.find("-----END ")` 單趟掃描（消除重複未閉合標頭之二次回溯，修復 #14）；將銀行帳號標籤後之空白與冒號拆為有界互斥區段 `([ \t\u3000]{0,16}(?:[:：][ \t\u3000]{0,16})?)`（修復 #15），並一併消除 `_EMAIL_RE` 與 `_KV_SECRET_RE` 的重疊字邊界回溯。
  2. **方案 A 純 Python 內建（`line_vault/line_snapshot.py`、`line_vault/line_client_compat.py`、`line_vault/line_reader.py`）**：移植 `DB1 -> WAL1 -> WAL2 -> DB2` 雙讀穩定性快照、reparse point 攔截、SQLite WAL 累積校驗碼與 salt 世代驗證（自動截斷未提交尾部與舊世代殘留頁），以及 `LINE.exe` PE 版本與 SHA-256 白名單檢查；移除 `archiver.py` 與 `server.py` 對外部 `line-reader.py` 的 `subprocess.run` 橋接。
  3. **方案 B 純 Python + Win32 `ctypes` 內建（`line_vault/line_desktop_actor.py`）**：完全不依賴 Node.js、AutoHotkey 或外部驅動，以 `user32.dll`／`kernel32.dll` 實作跨行程操作鎖（`msvcrt.locking`）、精確視窗鎖定（優先綁定已開啟之同名獨立聊天視窗，同名聊天室未開獨立視窗時強制攔截 `LINE_DETACHED_WINDOW_REQUIRED`）、每次點擊與送鍵前重驗焦點／PID／矩形／`WindowFromPoint` 視窗歸屬、序號保護剪貼簿還原（`GetClipboardSequenceNumber`），以及預設僅填入草稿不按 Enter（`mode="stage"`）與勾選二次確認後送出並透過內建讀取器核對本機 `.edb` 回執（`RECORDED_LOCAL` + 冪等日誌防重送）。
  4. **`.eimg` 本機快取 AES-128-ECB 自動破譯、DPAPI 快取與既有縮圖原地自癒（`line_vault/eimg_crypto.py`、`line_vault/archiver.py`、`line_vault/line_reader.py`、`line_vault/server.py`、`line_vault/line_desktop_actor.py`）**：實證 LINE 桌面版 `%LOCALAPPDATA%\LINE\Cache\...\*.eimg` 採每帳號專屬 16-byte AES-128-ECB + PKCS#7 填充加密（金鑰常駐 `LINE.exe` Heap 記憶體）；新增純 Python 自動探測器（多組首塊交叉驗證零誤報、實測 `< 0.4s`）並以 Windows DPAPI（`CryptProtectData`）加密快取於本機 `.line_eimg_key.dpapi`，同步與讀取 `/api/media/file/<id>` 時自動解密並原子覆寫自癒既有舊縮圖；同時將 `select_chat_in_main_window` 升級為 UIA 精準定位 `MainChatPanel -> LcTextField` 與 `LcListView` 目標聊天室。
- **後果**：`LINE-Vault-win64.exe` 維持單一執行檔免安裝外部工具之優勢，同時兼具防過期長期歸檔、原檔批次補齊閉環、防撕裂資料庫讀取與安全的桌面互動能力。

---

## ADR-014: 對話紀錄先載入最新一頁，往上捲動再載入更早訊息

- **狀態**：已採用 (Accepted，2026-12-25)
- **背景**：切換聊天室會一次取回並繪製全部歷史。以 3 萬則合成訊息量測，單次查詢 577 ms、回應約 19 MB，瀏覽器還要建立 3 萬列。
- **決策**：
  1. `GET /api/messages?paged=1` 每頁 200 則、由新到舊，以「時間＋訊息編號」接續下一頁。同一毫秒的多則訊息、分頁途中新進的訊息、一則訊息有多個媒體檔時，都不會漏掉或重複。未帶 `paged` 的呼叫維持原行為，匯出、分析與鏡像不受影響。
  2. 搜尋、日期篩選與收藏仍涵蓋全部歷史，只是結果也分頁。
  3. 點「待辦／檔案」跳到舊訊息時，第一頁會直接延伸到該則訊息。
  4. 切換聊天室後才回來的舊回應一律丟棄。
- **量測**：同一批資料第一頁 31 ms、126 KB，更早一頁 4 ms；瀏覽器開啟聊天室 45 ms，往上載入時畫面不跳動。
- **限制**：以上是合成資料，未在使用者的正式金庫量測。跳到很久以前的訊息時，仍要載入從那則到最新的全部訊息。

## 2026-12-29：`pywhispercpp` 1.5.1 → 1.5.3

語音轉文字用的套件跟上新版，三處宣告一起改。實測：以 1.5.3 走本專案的 `_run_pywhispercpp_inference`，用 Windows 內建語音合成的「明天下午三點開會」與 large-v3-turbo 模型，轉出的文字完全相同，CPU 約 19 秒。沒有重新打包發行檔。

---

## 相關文件

- [全域協作與代理規則 (AGENTS.md)](../AGENTS.md)
- [產品發展藍圖 (docs/ROADMAP.md)](ROADMAP.md)
- [英文發展藍圖 (docs/ROADMAP.en.md)](ROADMAP.en.md)
- [本機開發與驗證指南 (docs/DEVELOPMENT.md)](DEVELOPMENT.md)
- [安全政策 (SECURITY.md)](../SECURITY.md)
- [架構審查報告 (REVIEW.md)](../REVIEW.md)
