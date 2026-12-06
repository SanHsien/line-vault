[**English**](README.en.md) · [繁體中文](README.md)

# LINE Vault

[![CI](https://github.com/SanHsien/line-vault/actions/workflows/ci.yml/badge.svg)](https://github.com/SanHsien/line-vault/actions/workflows/ci.yml)
[![Platform: Windows 11 / 10 Only](https://img.shields.io/badge/Platform-Windows%2011%20%2F%2010%20Only-0078D4?logo=windows&logoColor=white)](README.en.md)
[![Latest release](https://img.shields.io/github/v/release/SanHsien/line-vault)](https://github.com/SanHsien/line-vault/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-Support-FF5E5B?logo=ko-fi&logoColor=white)](https://ko-fi.com/SanHsien)

![LINE Vault demo](docs/screenshots/demo.gif)

> **Windows 11 / 10 Native Pure GUI LINE Local Chat & Anti-Expiration Media Vault**  
> Features LINE E2EE media decryption, automatic `.eimg` local cache decryption & in-window OBS original media archiving, built-in tear-free encrypted DB snapshot reader & desktop window automation, FTS5 full-text search, a 3-tab compact insight panel (click-to-jump highlight & auto-collapsed completed todos), and per-message AI analysis powered by **OpenRouter OAuth PKCE & local OAuth AI CLIs (Claude / Codex / Gemini)**.

---

## 🗺️ Documentation Map

- [Traditional Chinese Documentation (繁體中文)](README.md)
- [Product Roadmap (docs/ROADMAP.en.md)](docs/ROADMAP.en.md)
- [Agent Governance Guidelines (AGENTS.md)](AGENTS.md)
- [Development & Maintenance Guide (docs/DEVELOPMENT.md)](docs/DEVELOPMENT.md)
- [Architecture Decision Records (docs/DECISIONS.md)](docs/DECISIONS.md)
- [Contributing Guide (CONTRIBUTING.md)](CONTRIBUTING.md)
- [Security Policy (SECURITY.md)](SECURITY.md)
- [Repository Review Report (REVIEW.md)](REVIEW.md)

---

## 🎯 Problems & The Pure GUI Solution

LINE Desktop users frequently face critical frustrations:
1. **"File expired and cannot be viewed"**: Photos, videos, and documents sent through LINE expire on the servers after a short period.
2. **Scattered search & history**: Difficult to perform unified, fast keyword and date range searches across multiple chats.
3. **Missed action items**: Project deliverables, quotes, and deadlines get buried in daily group chatter.

**LINE Vault is designed specifically for desktop users who prefer a 100% Pure GUI desktop experience**. Simply double-click to launch a standalone dark-mode native window where all monitoring, media archiving, FTS5 search, E2EE decryption, and AI insights are controlled entirely via mouse clicks.

```
+-------------------------------------------------------------------------+
|                  LINE Vault Pure GUI Desktop Workflow                   |
+-------------------------------------------------------------------------+
|                                                                         |
|  [ Double-click start_line_vault.bat ]                                  |
|        |                                                                |
|        v                                                                |
|  [ Dedicated Native Window (Microsoft Edge / Chrome App Mode) ]         |
|        |                                                                |
|        +-------------------+--------------------+                       |
|        |                   |                    |                       |
|        v                   v                    v                       |
|  [ Chat Monitor Panel ] [ Chat & Media Vault ] [ AI Action Insights ]   |
|  - 1-click anti-expire  - FTS5 ms-level search - Deadlines & quotes     |
|  - Group & 1-on-1 tabs  - Photo/Video/Doc tabs - 1-click reply copy     |
|        |                   |                    |                       |
|        +-------------------+--------------------+                       |
|                            |                                            |
|                            v                                            |
|       [ ⚙️ Settings & Sync Modal (In-App GUI) ]                         |
|       - 🔐 Built-in tear-free encrypted database snapshot & build check |
|       - 🔄 1-click scan of local LINE cache (%LOCALAPPDATA%\LINE\Data)  |
|       - ⏱️ Background periodic sync & auto-archiving                   |
|                                                                         |
+-------------------------------------------------------------------------+
```

---

## ✨ Key Features

- **🖥️ 100% Pure GUI Desktop App**: Zero command-line knowledge required. Launches as an independent, frameless desktop application window with zero external web framework overhead.
- **🛡️ Permanent Anti-Expiration Backup**: Adheres to LINE Encryption Overview v2.2, verifying 32-byte HMAC-SHA256 tags and decrypting AES-256-CTR ciphertext to ensure media never expires.
- **🔐 Built-In Snapshot Reader & Native Desktop Automation**: Pure-Python + Win32 `ctypes` engine providing double-read `.edb` / `.edb-wal` stability snapshots, cumulative WAL checksum validation, `LINE.exe` build verification, 1-click chat window focus, and safe draft staging into LINE's composer (plus optional confirmed send with local `.edb` receipt verification and idempotency journal)—zero external scripts or bridges required.
- **⚡ Automatic `.eimg` Local Cache Decryption & Direct OBS Original Download**:
  - Pure-Python per-account discovery of LINE Desktop's 16-byte AES-128-ECB `.eimg` cache key (protected locally via Windows DPAPI, never stored in plaintext) transparently decrypts thousands of cached `.eimg` thumbnails into crisp JPEG/PNG previews and atomically self-heals previously archived thumbnails.
  - Built-in direct OBS media downloader (enabled by default; toggleable anytime in Settings): reuses the active in-memory session of the running local `LINE.exe` (no password/QR re-login; tokens stay in RAM only and are never written to disk) to automatically batch-fetch or 1-click download full-resolution photos, MP4 videos, voice messages, and files within LINE's 30-day retention window (including Letter Sealing E2EE decryption).
  - **⚠️ Technical & Risk Disclaimer**: Reading local `LINE.exe` process memory to decrypt `.edb`/`.eimg` artifacts and retrieving expiring media from `obs.line-apps.com` is unofficial access and may carry Terms-of-Service, account-restriction, or local-environment security risks. By installing or running this software (including default-on automatic batch retrieval), **the user assumes all risks and full responsibility**; the author provides the software "as is" with no liability for account actions, data loss, or misuse.
- **🔍 Local FTS5 Full-Text Search**: Sub-millisecond composite queries across chat rooms, keywords, media types, and date ranges with live highlighting.
- **🤖 Bilingual AI Conversation Analysis**:
  - **Summary**: Automatically condenses discussion topics and participants (in Traditional Chinese `zh-TW` or English `en`).
  - **Action Items**: Extracts deadlines (e.g. "before Friday"), finance quotes, and task requests.
  - **File Health Check**: Live indicators for archived, pending cache, or missing media.
  - **1-Click Smart Replies**: 3 tailored response drafts matching the latest context with instant clipboard copying.
- **⭐ Message Bookmarks & Action Check-Off**:
  - **Star Bookmarking**: Click ⭐ on any message to pin to the dedicated Bookmarks tab.
  - **Action Check-Off Loop**: Interactive checkboxes (✅) strike through completed tasks and adjust dashboard KPIs.
- **📥 1-Click Report Export & .txt Chat Import**:
  - **Report Export**: Download structured Markdown or full JSON conversation & AI reports with a single click.
  - **GUI Chat Import**: Directly upload and parse official LINE desktop/mobile exported `.txt` chat files.
- **🔒 Local-First by Default, Opt-In Auditable Egress**: Core database decryption, FTS5 search, offline Whisper zh-TW subtitles, and rule-based AI insights run locally with zero background telemetry. Data leaves the machine only when the user explicitly enables opt-in cloud mirroring (Google Drive/Sheets), on-demand Gemini vision extraction (with PII redaction and per-file confirmation), or a non-loopback LLM endpoint.
- **🎙️ Offline Voice Transcription & Optional AI Extensions**:
  - **Offline Whisper Speech-to-Text**: Click any voice message to generate Traditional Chinese subtitles locally (model weights are excluded from git and SHA-256 verified on first download).
  - **Gemini Vision Function Calling (Opt-In)**: Hidden until a local Gemini API key is configured; redacts sensitive fields and requires confirmation before extracting receipt/contract fields.
  - **Custom LLM Endpoint (Opt-In)**: Supports local Ollama or OpenAI-compatible endpoints, showing explicit data-egress confirmation whenever a non-`127.0.0.1` host is chosen.
  - **Redacted Cloud Mirror (Opt-In)**: Off by default; explicitly enabling it in the GUI redacts IDs, phone numbers, card numbers, and tokens before uploading to Google Drive, Google Sheets, or an HTTPS webhook.

---

## 📦 Release & Versioning Policy

- **Direct Push to Main**: All development and maintenance changes are committed directly to `main` without feature branches.
- **Single Latest Release/Tag**: Releases follow Semantic Versioning (the single source is `__version__` in `line_vault/__init__.py`), maintaining only a single latest release/tag on GitHub to ensure a clean repository lifecycle.

---

## 🚀 Quick Start

### 1. Requirements
- **OS**: Windows 11 Native (or Windows 10)
- **Python**: Python 3.10 or newer

### 2. Installation

```powershell
cd C:\GitHub\line-vault
pip install -r requirements.txt
```

### 3. Launching the Pure GUI

Simply **double-click `start_line_vault.bat`** in Windows File Explorer.

LINE Vault opens directly in a dedicated desktop window without keeping a command prompt open.

---

## ⚙️ Settings & Sync in the GUI

Click the **「⚙️ 金庫與同步設定」 (Settings & Sync)** button in the top right header to manage all operations visually:

1. **🔐 Built-In LINE Encrypted Database Sync**:
   - Zero external script configuration required; automatically detects `%LOCALAPPDATA%\LINE` with tear-free snapshot capture and client build verification.
   - Optionally filter by target chat room name.
   - Click to synchronize messages, decrypt keys, and save media into the vault (also runs incremental delta sync automatically on startup).
2. **🔄 Scan Local LINE Cache**:
   - 1-click discovery and archiving of cached attachments in `%LOCALAPPDATA%\LINE\Data`.
3. **⏱️ Background Auto-Poll**:
   - Check the toggle to automatically poll and archive new messages every 5 minutes.
4. **✨ Seed Demo Data**:
   - Load realistic demo conversations with decrypted images, videos, PDF contracts, and ZIP archives.

---

## 🛠️ Development & Windows Verification Gates

Development and verification on Windows 11 follow strict canonical gates (see [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)):

```powershell
# 1. Bootstrap maintenance environment
pwsh -NoProfile -File tools\bootstrap_dev.ps1

# 2. Run Windows developer checks (linting, contracts, relative links)
pwsh -NoProfile -File tools\dev_check.ps1

# 3. Run full product automated test suite
pwsh -NoProfile -File tools\test_product.ps1
```

---

## 📄 License

This project is licensed under the [MIT License](LICENSE).
