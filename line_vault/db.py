"""Database abstraction layer for LINE Vault using SQLite3, WAL mode, and FTS5."""

import datetime
import json
import sqlite3
import sys
import threading
import unicodedata
from pathlib import Path

from line_vault.redactor import is_local_loopback_endpoint

SECRET_SETTING_KEYS = ("cloud_mirror_token", "gemini_api_key", "llm_api_key")
MASKED_SECRET_PLACEHOLDER = "********"


def _get_default_db_path() -> Path:
    """Return default vault db path: <app_dir>/line-vault/vault.db."""
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
    else:
        app_dir = Path.cwd().resolve()
    return app_dir / "line-vault" / "vault.db"


class VaultDB:
    """Manages chats, messages, media registry, FTS5 index, and AI insights."""

    def __init__(self, db_path: Path | str | None = None):
        if db_path is None or str(db_path) == "vault_data/vault.db":
            self.db_path = _get_default_db_path()
        else:
            self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            timeout=30.0,
        )
        self._conn.row_factory = sqlite3.Row
        self.has_fts5 = False
        self._settings_path = self.db_path.parent / "settings.json"
        self._init_schema()

    def _init_schema(self) -> None:
        """Create tables, indexes, and setup FTS5."""
        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode = WAL;")
            cur.execute("PRAGMA foreign_keys = ON;")

            # 1. Chats table
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS chats (
                    chat_id TEXT PRIMARY KEY,
                    chat_name TEXT NOT NULL,
                    chat_type TEXT DEFAULT 'group',
                    monitored INTEGER DEFAULT 0,
                    auto_backup_media INTEGER DEFAULT 1,
                    auto_analyze INTEGER DEFAULT 1,
                    last_message_at INTEGER DEFAULT 0,
                    unread_count INTEGER DEFAULT 0,
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_chats_monitored ON chats(monitored);")

            # 2. Messages table
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL,
                    sender_id TEXT DEFAULT '',
                    sender_name TEXT DEFAULT '',
                    timestamp_ms INTEGER NOT NULL,
                    content_type TEXT DEFAULT 'text',
                    text_content TEXT DEFAULT '',
                    media_status TEXT DEFAULT 'none',
                    file_name TEXT DEFAULT '',
                    raw_metadata TEXT DEFAULT '{}',
                    bookmarked INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(chat_id) REFERENCES chats(chat_id) ON DELETE CASCADE
                );
                """
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_messages_chat_ts ON messages(chat_id, timestamp_ms);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_messages_media ON messages(media_status);")
            # Migration check for existing databases
            try:
                cur.execute("ALTER TABLE messages ADD COLUMN bookmarked INTEGER DEFAULT 0;")
            except sqlite3.OperationalError:
                pass
            cur.execute("CREATE INDEX IF NOT EXISTS idx_messages_bookmarked ON messages(bookmarked);")

            # 3. Media files table
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS media_files (
                    media_id TEXT PRIMARY KEY,
                    message_id TEXT NOT NULL,
                    chat_id TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    file_name TEXT DEFAULT '',
                    mime_type TEXT DEFAULT 'application/octet-stream',
                    format_name TEXT DEFAULT '',
                    size_bytes INTEGER DEFAULT 0,
                    sha256 TEXT DEFAULT '',
                    vault_rel_path TEXT NOT NULL,
                    source_role TEXT DEFAULT 'original',
                    archived_at TEXT NOT NULL,
                    FOREIGN KEY(message_id) REFERENCES messages(message_id) ON DELETE CASCADE,
                    FOREIGN KEY(chat_id) REFERENCES chats(chat_id) ON DELETE CASCADE
                );
                """
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_media_chat ON media_files(chat_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_media_type ON media_files(media_type);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_media_message ON media_files(message_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_media_role_file ON media_files(source_role, file_name);")

            # 4. Insights table
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS insights (
                    insight_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id TEXT NOT NULL,
                    summary TEXT DEFAULT '',
                    action_items TEXT DEFAULT '[]',
                    suggested_replies TEXT DEFAULT '[]',
                    important_files TEXT DEFAULT '[]',
                    urgency TEXT DEFAULT 'normal',
                    engine_used TEXT DEFAULT 'local-smart-rules',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(chat_id) REFERENCES chats(chat_id) ON DELETE CASCADE
                );
                """
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_insights_chat ON insights(chat_id, insight_id DESC);")

            # 5. Offline Whisper Audio Transcripts table
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS audio_transcripts (
                    media_id TEXT PRIMARY KEY,
                    message_id TEXT DEFAULT '',
                    chat_id TEXT DEFAULT '',
                    model_name TEXT NOT NULL,
                    language TEXT DEFAULT 'zh',
                    transcript_text TEXT NOT NULL,
                    segments_json TEXT DEFAULT '[]',
                    created_at TEXT NOT NULL
                );
                """
            )

            # 6. Gemini Vision & Function Calling Extractions table
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS media_extractions (
                    media_id TEXT PRIMARY KEY,
                    message_id TEXT DEFAULT '',
                    chat_id TEXT DEFAULT '',
                    doc_type TEXT DEFAULT 'other',
                    extracted_json TEXT NOT NULL,
                    redaction_json TEXT DEFAULT '{}',
                    model_used TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

            # 7. FTS5 Virtual Table
            try:
                cur.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                        message_id UNINDEXED,
                        chat_id UNINDEXED,
                        text_content,
                        sender_name,
                        file_name
                    );
                    """
                )
                self.has_fts5 = True
            except sqlite3.OperationalError:
                self.has_fts5 = False

    def close(self) -> None:
        """Close database connection."""
        with self._lock:
            self._conn.close()

    def get_message_timestamp_ms(self, message_id: str) -> int | None:
        """Return timestamp_ms for a message_id, or None if absent."""
        if not message_id:
            return None
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT timestamp_ms FROM messages WHERE message_id = ?;", (message_id,))
            row = cur.fetchone()
            return int(row[0]) if row and row[0] is not None else None

    def get_latest_message_timestamp_ms(self, *, only_line_synced: bool = True) -> int:
        """Return the highest synced message timestamp_ms in the vault, or 0 if empty."""
        with self._lock:
            cur = self._conn.cursor()
            if only_line_synced:
                cur.execute(
                    "SELECT COALESCE(MAX(timestamp_ms), 0) FROM messages WHERE message_id LIKE 'line_%';"
                )
            else:
                cur.execute("SELECT COALESCE(MAX(timestamp_ms), 0) FROM messages;")
            row = cur.fetchone()
            return int(row[0] or 0) if row else 0

    def get_settings(self) -> dict:
        """Retrieve settings from settings.json, merging with default settings."""
        default_storage = str((self.db_path.parent / "media").resolve())
        valid_layouts = ("flat", "year_month", "media_type", "year_month_and_type")
        valid_cloud_modes = ("webhook", "google_sheets", "google_drive")
        valid_llm_modes = ("local_rules", "custom_endpoint")
        valid_whisper_models = ("tiny", "base", "small")
        defaults = {
            "auto_download_stickers": True,
            "auto_download_images": True,
            "auto_download_videos": True,
            "auto_download_files": True,
            "obs_auto_download_enabled": True,
            "ai_default_provider": "local_rules",
            "ai_oauth_model": "anthropic/claude-sonnet-4.5",
            "media_storage_dir": default_storage,
            "line_download_dir": "",
            "organize_by_chat_name": True,
            "media_subfolder_mode": "flat",
            "auto_update_enabled": True,
            "auto_update_interval_minutes": 5,
            "auto_sync_on_startup": True,
            "last_sync_timestamp_ms": 0,
            "last_sync_at": "",
            "cloud_mirror_enabled": False,
            "cloud_mirror_mode": "webhook",
            "cloud_mirror_endpoint": "",
            "cloud_mirror_sheet_range": "LINE_Vault!A1",
            "cloud_mirror_token": "",
            "cloud_mirror_last_synced_at": "",
            "gemini_api_key": "",
            "gemini_model": "gemini-2.5-flash",
            "llm_mode": "local_rules",
            "llm_endpoint_url": "http://127.0.0.1:11434/v1",
            "llm_model": "",
            "llm_api_key": "",
            "llm_egress_confirmed": False,
            "whisper_model_name": "base",
        }
        with self._lock:
            if not self._settings_path.is_file():
                try:
                    self._settings_path.write_text(
                        json.dumps(defaults, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                except OSError:
                    return dict(defaults)
                return dict(defaults)

            try:
                content = self._settings_path.read_text(encoding="utf-8")
                loaded = json.loads(content)
                if not isinstance(loaded, dict):
                    loaded = {}
            except (OSError, json.JSONDecodeError):
                loaded = {}

            merged = dict(defaults)
            merged.update(loaded)
            if not merged.get("media_storage_dir"):
                merged["media_storage_dir"] = default_storage
            if merged.get("media_subfolder_mode") not in valid_layouts:
                merged["media_subfolder_mode"] = "flat"
            if merged.get("cloud_mirror_mode") not in valid_cloud_modes:
                merged["cloud_mirror_mode"] = "webhook"
            if merged.get("llm_mode") not in valid_llm_modes:
                merged["llm_mode"] = "local_rules"
            if merged.get("whisper_model_name") not in valid_whisper_models:
                merged["whisper_model_name"] = "base"
            return merged

    def get_public_settings(self) -> dict:
        """Return settings with secret keys redacted and boolean presence indicators added."""
        raw = self.get_settings()
        pub = dict(raw)
        for skey in SECRET_SETTING_KEYS:
            has_val = bool(str(raw.get(skey) or "").strip())
            pub[f"has_{skey}"] = has_val
            pub[skey] = ""
        endpoint_url = str(raw.get("llm_endpoint_url") or "").strip()
        pub["llm_endpoint_is_local"] = is_local_loopback_endpoint(endpoint_url) if endpoint_url else True
        return pub

    def update_settings(self, new_settings: dict) -> dict:
        """Update settings and persist to settings.json."""
        if not isinstance(new_settings, dict):
            return self.get_settings()
        with self._lock:
            current = self.get_settings()
            old_llm_endpoint = str(current.get("llm_endpoint_url") or "").strip()
            for skey in SECRET_SETTING_KEYS:
                if new_settings.get(f"clear_{skey}") is True:
                    current[skey] = ""
            for k, v in new_settings.items():
                if k not in current:
                    continue
                if k in SECRET_SETTING_KEYS:
                    if new_settings.get(f"clear_{k}") is True:
                        current[k] = ""
                        continue
                    val_sec = str(v or "").strip()
                    if val_sec and val_sec != MASKED_SECRET_PLACEHOLDER:
                        current[k] = val_sec
                    continue
                if isinstance(current[k], bool):
                    current[k] = bool(v)
                elif isinstance(current[k], int):
                    try:
                        current[k] = int(v)
                    except (ValueError, TypeError):
                        continue
                elif isinstance(current[k], str):
                    val_str = str(v)
                    if k == "media_subfolder_mode" and val_str not in (
                        "flat",
                        "year_month",
                        "media_type",
                        "year_month_and_type",
                    ):
                        continue
                    if k == "cloud_mirror_mode" and val_str not in (
                        "webhook",
                        "google_sheets",
                        "google_drive",
                    ):
                        continue
                    if k == "llm_mode" and val_str not in ("local_rules", "custom_endpoint"):
                        continue
                    if k == "whisper_model_name" and val_str not in ("tiny", "base", "small"):
                        continue
                    current[k] = val_str.strip() if k not in ("media_storage_dir", "line_download_dir") else val_str.strip()

            # Changing the custom LLM endpoint to a different non-loopback host resets egress confirmation
            # unless the caller explicitly confirmed the new endpoint in the same payload.
            new_llm_endpoint = str(current.get("llm_endpoint_url") or "").strip()
            if (
                new_llm_endpoint != old_llm_endpoint
                and new_llm_endpoint
                and not is_local_loopback_endpoint(new_llm_endpoint)
                and "llm_egress_confirmed" not in new_settings
            ):
                current["llm_egress_confirmed"] = False

            try:
                self._settings_path.write_text(
                    json.dumps(current, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError:
                return current
            return current

    def upsert_chat(
        self,
        chat_id: str,
        chat_name: str,
        chat_type: str = "group",
        monitored: bool = False,
        auto_backup_media: bool = True,
        auto_analyze: bool = True,
        last_message_at: int = 0,
        unread_count: int = 0,
        notes: str = "",
    ) -> dict:
        """Insert or update chat metadata."""
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO chats (
                    chat_id, chat_name, chat_type, monitored,
                    auto_backup_media, auto_analyze, last_message_at,
                    unread_count, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    chat_name = excluded.chat_name,
                    chat_type = excluded.chat_type,
                    monitored = excluded.monitored,
                    auto_backup_media = excluded.auto_backup_media,
                    auto_analyze = excluded.auto_analyze,
                    last_message_at = MAX(chats.last_message_at, excluded.last_message_at),
                    unread_count = excluded.unread_count,
                    notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE chats.notes END,
                    updated_at = excluded.updated_at;
                """,
                (
                    chat_id,
                    chat_name,
                    chat_type,
                    1 if monitored else 0,
                    1 if auto_backup_media else 0,
                    1 if auto_analyze else 0,
                    last_message_at,
                    unread_count,
                    notes,
                    now_iso,
                    now_iso,
                ),
            )
        return self.get_chat(chat_id) or {}

    def set_chat_monitoring(
        self,
        chat_id: str,
        monitored: bool,
        auto_backup_media: bool = True,
        auto_analyze: bool = True,
    ) -> dict | None:
        """Toggle monitoring settings for a chat."""
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute(
                """
                UPDATE chats
                SET monitored = ?,
                    auto_backup_media = ?,
                    auto_analyze = ?,
                    updated_at = ?
                WHERE chat_id = ?;
                """,
                (
                    1 if monitored else 0,
                    1 if auto_backup_media else 0,
                    1 if auto_analyze else 0,
                    now_iso,
                    chat_id,
                ),
            )
        return self.get_chat(chat_id)

    def get_chat(self, chat_id: str) -> dict | None:
        """Retrieve single chat information by chat_id."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM chats WHERE chat_id = ?;", (chat_id,))
            row = cur.fetchone()
            if not row:
                return None
            res = dict(row)
            res["monitored"] = bool(res["monitored"])
            res["auto_backup_media"] = bool(res["auto_backup_media"])
            res["auto_analyze"] = bool(res["auto_analyze"])
            return res

    def delete_chat(self, chat_id: str) -> bool:
        """Delete a chat room and all its messages, FTS entries, media records, and AI insights."""
        if not chat_id:
            return False
        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute("SELECT chat_id FROM chats WHERE chat_id = ?;", (chat_id,))
            if not cur.fetchone():
                return False
            if self.has_fts5:
                try:
                    cur.execute("DELETE FROM messages_fts WHERE chat_id = ?;", (chat_id,))
                except sqlite3.Error:
                    pass
            cur.execute("DELETE FROM audio_transcripts WHERE chat_id = ?;", (chat_id,))
            cur.execute("DELETE FROM media_extractions WHERE chat_id = ?;", (chat_id,))
            cur.execute("DELETE FROM media_files WHERE chat_id = ?;", (chat_id,))
            cur.execute("DELETE FROM messages WHERE chat_id = ?;", (chat_id,))
            cur.execute("DELETE FROM insights WHERE chat_id = ?;", (chat_id,))
            cur.execute("DELETE FROM chats WHERE chat_id = ?;", (chat_id,))
            return True

    def clear_demo_data(self) -> list[str]:
        """Remove built-in demo chats and legacy placeholder chats, returning deleted chat_ids."""
        demo_ids = [
            "c_proj_delivery",
            "c_rd_core",
            "c_vendor_wang",
            "c_family_life",
            "c_line_edb_sync",
        ]
        deleted: list[str] = []
        for cid in demo_ids:
            if self.delete_chat(cid):
                deleted.append(cid)
        return deleted

    def list_chats(
        self,
        only_monitored: bool = False,
        chat_type: str | None = None,
        query: str | None = None,
    ) -> list[dict]:
        """List chats with optional filtering."""
        with self._lock:
            sql = "SELECT * FROM chats WHERE 1=1"
            params: list = []
            if only_monitored:
                sql += " AND monitored = 1"
            if chat_type and chat_type != "all":
                sql += " AND chat_type = ?"
                params.append(chat_type)
            if query and query.strip():
                sql += " AND (chat_name LIKE ? OR notes LIKE ?)"
                like_term = f"%{query.strip()}%"
                params.extend([like_term, like_term])
            sql += " ORDER BY last_message_at DESC, chat_name ASC"

            cur = self._conn.cursor()
            cur.execute(sql, params)
            rows = cur.fetchall()

            results = []
            for r in rows:
                item = dict(r)
                item["monitored"] = bool(item["monitored"])
                item["auto_backup_media"] = bool(item["auto_backup_media"])
                item["auto_analyze"] = bool(item["auto_analyze"])
                results.append(item)
            return results

    def upsert_message(
        self,
        message_id: str,
        chat_id: str,
        sender_id: str = "",
        sender_name: str = "",
        timestamp_ms: int = 0,
        content_type: str = "text",
        text_content: str = "",
        media_status: str = "none",
        file_name: str = "",
        raw_metadata: dict | None = None,
        bookmarked: bool = False,
    ) -> dict:
        """Insert or update a message record and update FTS5."""
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        metadata_str = json.dumps(raw_metadata or {}, ensure_ascii=False)

        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO messages (
                    message_id, chat_id, sender_id, sender_name,
                    timestamp_ms, content_type, text_content,
                    media_status, file_name, raw_metadata, bookmarked, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    media_status = CASE
                        WHEN messages.media_status = 'archived' THEN 'archived'
                        WHEN messages.media_status = 'cached_pending'
                             AND excluded.media_status IN ('pending', 'none') THEN 'cached_pending'
                        ELSE excluded.media_status
                    END,
                    file_name = CASE WHEN excluded.file_name != '' THEN excluded.file_name ELSE messages.file_name END,
                    raw_metadata = excluded.raw_metadata;
                """,
                (
                    message_id,
                    chat_id,
                    sender_id,
                    sender_name,
                    timestamp_ms,
                    content_type,
                    text_content,
                    media_status,
                    file_name,
                    metadata_str,
                    1 if bookmarked else 0,
                    now_iso,
                ),
            )

            # Update chat's last_message_at
            cur.execute(
                """
                UPDATE chats
                SET last_message_at = MAX(last_message_at, ?),
                    updated_at = ?
                WHERE chat_id = ?;
                """,
                (timestamp_ms, now_iso, chat_id),
            )

            # Update FTS5 if supported
            if self.has_fts5:
                try:
                    cur.execute("DELETE FROM messages_fts WHERE message_id = ?;", (message_id,))
                    cur.execute(
                        """
                        INSERT INTO messages_fts (message_id, chat_id, text_content, sender_name, file_name)
                        VALUES (?, ?, ?, ?, ?);
                        """,
                        (message_id, chat_id, text_content, sender_name, file_name),
                    )
                except sqlite3.Error:
                    self.has_fts5 = False

        return {
            "message_id": message_id,
            "chat_id": chat_id,
            "sender_id": sender_id,
            "sender_name": sender_name,
            "timestamp_ms": timestamp_ms,
            "content_type": content_type,
            "text_content": text_content,
            "media_status": media_status,
            "file_name": file_name,
            "bookmarked": bool(bookmarked),
        }

    def upsert_messages_batch(self, messages_data: list[dict]) -> int:
        """Batch insert or update message records in a single SQLite transaction."""
        if not messages_data:
            return 0
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        rows_to_insert = []

        for m in messages_data:
            m_id = str(m.get("message_id") or "")
            if not m_id:
                continue
            c_id = str(m.get("chat_id") or "")
            s_id = str(m.get("sender_id") or "")
            s_name = str(m.get("sender_name") or "")
            ts_ms = int(m.get("timestamp_ms") or 0)
            c_type = str(m.get("content_type") or "text")
            text = str(m.get("text_content") or "")
            m_status = str(m.get("media_status") or "none")
            f_name = str(m.get("file_name") or "")
            raw_meta = m.get("raw_metadata") or {}
            meta_str = json.dumps(raw_meta, ensure_ascii=False) if isinstance(raw_meta, dict) else str(raw_meta)
            bm = 1 if m.get("bookmarked") else 0

            rows_to_insert.append((
                m_id, c_id, s_id, s_name, ts_ms, c_type, text,
                m_status, f_name, meta_str, bm, now_iso,
            ))

        if not rows_to_insert:
            return 0

        with self._lock, self._conn:
            cur = self._conn.cursor()
            # Serialize the comparison with other writers, including other connections.
            if not self._conn.in_transaction:
                cur.execute("BEGIN IMMEDIATE;")
            prior = self._batch_message_state(cur, rows_to_insert)
            cur.executemany(
                """
                INSERT INTO messages (
                    message_id, chat_id, sender_id, sender_name,
                    timestamp_ms, content_type, text_content,
                    media_status, file_name, raw_metadata, bookmarked, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    media_status = CASE
                        WHEN messages.media_status = 'archived' THEN 'archived'
                        WHEN messages.media_status = 'cached_pending'
                             AND excluded.media_status IN ('pending', 'none') THEN 'cached_pending'
                        ELSE excluded.media_status
                    END,
                    file_name = CASE WHEN excluded.file_name != '' THEN excluded.file_name ELSE messages.file_name END,
                    raw_metadata = excluded.raw_metadata
                WHERE (
                    CASE
                        WHEN messages.media_status = 'archived' THEN 'archived'
                        WHEN messages.media_status = 'cached_pending'
                             AND excluded.media_status IN ('pending', 'none') THEN 'cached_pending'
                        ELSE excluded.media_status
                    END
                ) IS NOT messages.media_status
                   OR (excluded.file_name != '' AND messages.file_name IS NOT excluded.file_name)
                   OR messages.raw_metadata IS NOT excluded.raw_metadata;
                """,
                rows_to_insert,
            )
            if cur.rowcount == 0:
                return len(rows_to_insert)
            current = self._batch_message_state(cur, rows_to_insert)
            chats_to_touch: dict[str, int] = {}
            for mid, entry in current.items():
                if prior.get(mid) != entry:
                    cid, ts = entry[0], entry[1]
                    if cid:
                        chats_to_touch[cid] = max(chats_to_touch.get(cid, 0), ts)
            for cid, max_ts in chats_to_touch.items():
                cur.execute(
                    """
                    UPDATE chats
                    SET last_message_at = MAX(last_message_at, ?),
                        updated_at = ?
                    WHERE chat_id = ?;
                    """,
                    (max_ts, now_iso, cid),
                )
            if self.has_fts5:
                changed_fts = [
                    (mid, entry[0], entry[2], entry[3], entry[4])
                    for mid, entry in current.items()
                    if mid not in prior or entry[2:5] != prior[mid][2:5]
                ]
                cur.executemany(
                    "DELETE FROM messages_fts WHERE message_id = ?;",
                    [(item[0],) for item in changed_fts if item[0] in prior],
                )
                cur.executemany(
                    """
                    INSERT INTO messages_fts (message_id, chat_id, text_content, sender_name, file_name)
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    changed_fts,
                )
        return len(rows_to_insert)

    @staticmethod
    def _batch_message_state(cur: sqlite3.Cursor, rows: list[tuple]) -> dict[str, tuple]:
        ids = list(dict.fromkeys(row[0] for row in rows))
        state: dict[str, tuple] = {}
        # Stay below even SQLite's older 999-parameter default.
        for offset in range(0, len(ids), 400):
            chunk = ids[offset:offset + 400]
            parameters = ",".join("?" for _ in chunk)
            cur.execute(
                "SELECT message_id, chat_id, timestamp_ms, text_content, sender_name, file_name, "
                "media_status, raw_metadata FROM messages WHERE message_id IN (" + parameters + ");",
                chunk,
            )
            state.update((entry[0], tuple(entry)[1:]) for entry in cur)
        return state

    def toggle_message_bookmark(
        self,
        message_id: str,
        bookmarked: bool | None = None,
    ) -> dict | None:
        """Toggle or explicitly set bookmark flag on a message."""
        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute("SELECT bookmarked FROM messages WHERE message_id = ?;", (message_id,))
            row = cur.fetchone()
            if not row:
                return None
            curr_val = row[0] or 0
            if bookmarked is None:
                new_val = 1 if curr_val == 0 else 0
            else:
                new_val = 1 if bookmarked else 0

            cur.execute(
                "UPDATE messages SET bookmarked = ? WHERE message_id = ?;",
                (new_val, message_id),
            )
            cur.execute("SELECT * FROM messages WHERE message_id = ?;", (message_id,))
            updated_row = cur.fetchone()
            if not updated_row:
                return None
            res = dict(updated_row)
            res["bookmarked"] = bool(res.get("bookmarked", 0))
            return res

    def get_message(self, message_id: str) -> dict | None:
        """Return a single message row as a dict, or ``None`` when absent."""
        if not message_id:
            return None
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM messages WHERE message_id = ?;", (message_id,))
            row = cur.fetchone()
            if not row:
                return None
            res = dict(row)
            res["bookmarked"] = bool(res.get("bookmarked", 0))
            return res

    def has_original_media(self, message_id: str) -> bool:
        """Return True when ``message_id`` already has a non-thumbnail media row in ``media_files``."""
        if not message_id:
            return False
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                SELECT 1
                FROM media_files
                WHERE message_id = ? AND source_role != 'thumbnail'
                LIMIT 1;
                """,
                (message_id,),
            )
            return cur.fetchone() is not None

    def register_media(
        self,
        media_id: str,
        message_id: str,
        chat_id: str,
        media_type: str,
        file_name: str,
        mime_type: str,
        format_name: str,
        size_bytes: int,
        sha256: str,
        vault_rel_path: str,
        source_role: str = "original",
    ) -> dict:
        """Register archived media file in the vault without downgrading already-archived originals."""
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with self._lock, self._conn:
            cur = self._conn.cursor()
            if source_role == "thumbnail":
                cur.execute(
                    """
                    SELECT media_id, message_id, chat_id, media_type, file_name, mime_type,
                           format_name, size_bytes, sha256, vault_rel_path, source_role, archived_at
                    FROM media_files
                    WHERE message_id = ? AND source_role != 'thumbnail'
                    LIMIT 1;
                    """,
                    (message_id,),
                )
                existing_orig = cur.fetchone()
                if existing_orig is not None:
                    return dict(existing_orig)

            cur.execute(
                """
                INSERT INTO media_files (
                    media_id, message_id, chat_id, media_type,
                    file_name, mime_type, format_name, size_bytes,
                    sha256, vault_rel_path, source_role, archived_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(media_id) DO UPDATE SET
                    file_name = excluded.file_name,
                    mime_type = excluded.mime_type,
                    format_name = excluded.format_name,
                    size_bytes = excluded.size_bytes,
                    sha256 = excluded.sha256,
                    vault_rel_path = excluded.vault_rel_path,
                    source_role = excluded.source_role,
                    archived_at = excluded.archived_at;
                """,
                (
                    media_id,
                    message_id,
                    chat_id,
                    media_type,
                    file_name,
                    mime_type,
                    format_name,
                    size_bytes,
                    sha256,
                    vault_rel_path,
                    source_role,
                    now_iso,
                ),
            )
            if source_role != "thumbnail":
                cur.execute(
                    """
                    DELETE FROM media_files
                    WHERE message_id = ? AND source_role = 'thumbnail' AND media_id != ?;
                    """,
                    (message_id, media_id),
                )
                cur.execute(
                    """
                    UPDATE messages
                    SET media_status = 'archived',
                        file_name = CASE WHEN ? != '' THEN ? ELSE file_name END
                    WHERE message_id = ?;
                    """,
                    (file_name, file_name, message_id),
                )
            else:
                cur.execute(
                    """
                    UPDATE messages
                    SET media_status = CASE
                        WHEN media_status = 'archived' THEN 'archived'
                        ELSE 'cached_pending'
                    END
                    WHERE message_id = ?;
                    """,
                    (message_id,),
                )

        return {
            "media_id": media_id,
            "message_id": message_id,
            "chat_id": chat_id,
            "media_type": media_type,
            "file_name": file_name,
            "mime_type": mime_type,
            "format_name": format_name,
            "size_bytes": size_bytes,
            "sha256": sha256,
            "vault_rel_path": vault_rel_path,
            "source_role": source_role,
            "archived_at": now_iso,
        }

    def _parse_date_to_ms(self, date_str: str, is_end: bool = False) -> int | None:
        """Parse string date to millisecond timestamp."""
        if not date_str:
            return None
        cleaned = date_str.strip()
        try:
            if cleaned.isdigit():
                val = int(cleaned)
                return val if val > 10_000_000_000 else val * 1000
            # Parse ISO or YYYY-MM-DD
            if "T" in cleaned:
                dt = datetime.datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
            else:
                parts = cleaned.split("-")
                if len(parts) == 3:
                    if is_end:
                        dt = datetime.datetime(
                            int(parts[0]), int(parts[1]), int(parts[2]), 23, 59, 59, 999000
                        )
                    else:
                        dt = datetime.datetime(int(parts[0]), int(parts[1]), int(parts[2]), 0, 0, 0)
                else:
                    return None
            return int(dt.timestamp() * 1000)
        except (ValueError, TypeError, OverflowError):
            return None

    def _message_filter(
        self,
        cur: sqlite3.Cursor,
        query: str,
        chat_id: str | None,
        content_type: str | None,
        date_from: str | None,
        date_to: str | None,
        only_bookmarked: bool,
    ) -> tuple[str, list]:
        """WHERE clause (alias ``m``) and parameters shared by the full and the paged message queries."""
        params: list = []
        where_clauses: list[str] = ["1=1"]

        if chat_id:
            where_clauses.append("m.chat_id = ?")
            params.append(chat_id)

        if content_type and content_type != "all":
            where_clauses.append("m.content_type = ?")
            params.append(content_type)

        if only_bookmarked:
            where_clauses.append("m.bookmarked = 1")

        ms_from = self._parse_date_to_ms(date_from, is_end=False) if date_from else None
        if ms_from is not None:
            where_clauses.append("m.timestamp_ms >= ?")
            params.append(ms_from)

        ms_to = self._parse_date_to_ms(date_to, is_end=True) if date_to else None
        if ms_to is not None:
            where_clauses.append("m.timestamp_ms <= ?")
            params.append(ms_to)

        q_clean = query.strip() if query else ""

        # unicode61 treats adjacent Han characters as a single token.
        # Use a scoped, literal substring search for Han terms regardless of
        # whether this term has a token match elsewhere in the index.
        has_han = any(
            unicodedata.name(ch, "").startswith(("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-"))
            for ch in q_clean
        )

        matched_msg_ids = None
        if q_clean and self.has_fts5 and not has_han:
            try:
                # Sanitize for FTS5
                safe_query = '"' + q_clean.replace('"', '""') + '"'
                cur.execute(
                    "SELECT message_id FROM messages_fts WHERE messages_fts MATCH ?;",
                    (safe_query,),
                )
                rows = cur.fetchall()
                matched_msg_ids = [r[0] for r in rows]
            except sqlite3.OperationalError:
                matched_msg_ids = None

        if has_han:
            where_clauses.append(
                "(instr(lower(m.text_content), lower(?)) > 0 "
                "OR instr(lower(m.sender_name), lower(?)) > 0 "
                "OR instr(lower(m.file_name), lower(?)) > 0)"
            )
            params.extend((q_clean, q_clean, q_clean))
        elif matched_msg_ids:
            placeholders = ",".join("?" for _ in matched_msg_ids)
            where_clauses.append(f"m.message_id IN ({placeholders})")
            params.extend(matched_msg_ids)
        elif q_clean:
            like_term = f"%{q_clean}%"
            where_clauses.append(
                "(m.text_content LIKE ? OR m.sender_name LIKE ? OR m.file_name LIKE ?)"
            )
            params.extend([like_term, like_term, like_term])

        return " AND ".join(where_clauses), params

    def search_messages(
        self,
        query: str = "",
        chat_id: str | None = None,
        content_type: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        only_bookmarked: bool = False,
        limit: int = 0,
    ) -> list[dict]:
        """Search messages with FTS5 or LIKE fallback and join media information. limit<=0 returns all."""
        with self._lock:
            cur = self._conn.cursor()
            where_sql, params = self._message_filter(
                cur, query, chat_id, content_type, date_from, date_to, only_bookmarked
            )
            limit_clause = "LIMIT ?" if limit and limit > 0 else ""
            if limit and limit > 0:
                params.append(limit)
            return self._select_messages(cur, where_sql, params, limit_clause)

    def page_messages(
        self,
        query: str = "",
        chat_id: str | None = None,
        content_type: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        only_bookmarked: bool = False,
        limit: int = 200,
        before: tuple[int, str] | None = None,
        include_id: str | None = None,
    ) -> dict:
        """Newest matching messages first, one page at a time; each page is returned oldest to newest.

        ``before`` is the ``next_before`` of the previous page. ``include_id`` widens the first page so
        that it reaches back to that message. Pages are cut by message, so a message with several
        media rows is never split across two pages.
        """
        limit = max(1, int(limit))
        with self._lock:
            cur = self._conn.cursor()
            where_sql, params = self._message_filter(
                cur, query, chat_id, content_type, date_from, date_to, only_bookmarked
            )
            total = None
            if before is None:
                total = cur.execute(
                    f"SELECT COUNT(*) FROM messages m WHERE {where_sql};", params
                ).fetchone()[0]
                target = include_id and cur.execute(
                    "SELECT timestamp_ms, message_id FROM messages WHERE message_id = ?;", (include_id,)
                ).fetchone()
                if target:
                    newer = cur.execute(
                        f"SELECT COUNT(*) FROM messages m WHERE {where_sql} "
                        "AND (m.timestamp_ms, m.message_id) >= (?, ?);",
                        [*params, target[0], target[1]],
                    ).fetchone()[0]
                    limit = max(limit, newer + 20)
            else:
                where_sql += " AND (m.timestamp_ms, m.message_id) < (?, ?)"
                params.extend(before)
            keys = cur.execute(
                f"SELECT m.timestamp_ms, m.message_id FROM messages m WHERE {where_sql} "
                "ORDER BY m.timestamp_ms DESC, m.message_id DESC LIMIT ?;",
                [*params, limit + 1],
            ).fetchall()
            has_more = len(keys) > limit
            keys = keys[:limit]
            rows = []
            if keys:
                oldest, newest = tuple(keys[-1]), tuple(keys[0])
                rows = self._select_messages(
                    cur,
                    where_sql
                    + " AND (m.timestamp_ms, m.message_id) >= (?, ?)"
                    + " AND (m.timestamp_ms, m.message_id) <= (?, ?)",
                    [*params, *oldest, *newest],
                )
            return {
                "messages": rows,
                "total": total,
                "count": len(keys),
                "has_more": has_more,
                "next_before": {"ts": keys[-1][0], "id": keys[-1][1]} if has_more else None,
            }

    def _select_messages(
        self, cur: sqlite3.Cursor, where_sql: str, params: list, limit_clause: str = ""
    ) -> list[dict]:
        sql = f"""
            SELECT
                m.message_id,
                m.chat_id,
                c.chat_name,
                m.sender_id,
                m.sender_name,
                m.timestamp_ms,
                m.content_type,
                m.text_content,
                m.media_status,
                m.file_name,
                m.raw_metadata,
                m.bookmarked,
                m.created_at,
                COALESCE(mf.media_id, mf_stk.media_id) AS media_id,
                COALESCE(mf.media_type, mf_stk.media_type) AS media_type,
                COALESCE(mf.vault_rel_path, mf_stk.vault_rel_path) AS vault_rel_path,
                COALESCE(mf.mime_type, mf_stk.mime_type) AS mime_type,
                COALESCE(mf.format_name, mf_stk.format_name) AS format_name,
                COALESCE(mf.size_bytes, mf_stk.size_bytes) AS media_size_bytes,
                COALESCE(mf.sha256, mf_stk.sha256) AS media_sha256,
                COALESCE(mf.source_role, mf_stk.source_role) AS source_role,
                at.transcript_text AS transcript_text,
                me.extracted_json AS extracted_json
            FROM messages m
            LEFT JOIN chats c ON m.chat_id = c.chat_id
            LEFT JOIN media_files mf
                ON m.message_id = mf.message_id
               AND (
                   mf.source_role != 'thumbnail'
                   OR NOT EXISTS (
                       SELECT 1
                       FROM media_files mf2
                       WHERE mf2.message_id = m.message_id
                         AND mf2.source_role != 'thumbnail'
                   )
               )
            LEFT JOIN media_files mf_stk
                ON mf.media_id IS NULL
               AND m.content_type = 'sticker'
               AND m.file_name != ''
               AND mf_stk.media_id = (
                   SELECT s.media_id
                   FROM media_files s
                   WHERE s.source_role = 'sticker' AND s.file_name = m.file_name
                   LIMIT 1
               )
            LEFT JOIN audio_transcripts at
                ON COALESCE(mf.media_id, mf_stk.media_id) = at.media_id
            LEFT JOIN media_extractions me
                ON COALESCE(mf.media_id, mf_stk.media_id) = me.media_id
            WHERE {where_sql}
            ORDER BY m.timestamp_ms ASC, m.message_id ASC
            {limit_clause};
        """
        cur.execute(sql, params)
        rows = cur.fetchall()

        results = []
        for r in rows:
            d = dict(r)
            d["bookmarked"] = bool(d.get("bookmarked", 0))
            try:
                d["raw_metadata"] = json.loads(d.get("raw_metadata") or "{}")
            except (json.JSONDecodeError, TypeError):
                d["raw_metadata"] = {}
            raw_ext = d.pop("extracted_json", None)
            if raw_ext:
                try:
                    d["extracted_fields"] = json.loads(raw_ext)
                except (json.JSONDecodeError, TypeError):
                    d["extracted_fields"] = None
            else:
                d["extracted_fields"] = None
            results.append(d)
        return results

    def list_pending_media_messages(
        self,
        chat_id: str | None = None,
        limit: int = 0,
    ) -> list[dict]:
        """Return synced LINE media messages still awaiting full original files (newest first)."""
        with self._lock:
            cur = self._conn.cursor()
            params: list = []
            where = ["message_id LIKE 'line_%'", "media_status IN ('cached_pending', 'pending')"]
            if chat_id:
                where.append("chat_id = ?")
                params.append(chat_id)
            limit_sql = "LIMIT ?" if limit and limit > 0 else ""
            if limit and limit > 0:
                params.append(int(limit))
            cur.execute(
                f"""
                SELECT message_id, chat_id, timestamp_ms, content_type, file_name, media_status
                FROM messages
                WHERE {' AND '.join(where)}
                ORDER BY timestamp_ms DESC
                {limit_sql};
                """,
                params,
            )
            return [dict(r) for r in cur.fetchall()]

    def get_recent_messages(self, chat_id: str, limit: int = 80) -> list[dict]:
        """Return the newest ``limit`` messages of ``chat_id`` ordered from newest to oldest."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                SELECT message_id, chat_id, sender_id, sender_name, timestamp_ms, content_type, text_content
                FROM messages
                WHERE chat_id = ?
                ORDER BY timestamp_ms DESC
                LIMIT ?;
                """,
                (chat_id, max(1, int(limit))),
            )
            return [dict(r) for r in cur.fetchall()]

    def list_media(
        self,
        chat_id: str | None = None,
        media_type: str | None = None,
        query: str | None = None,
        limit: int = 0,
    ) -> list[dict]:
        """List archived media files. limit<=0 returns all."""
        with self._lock:
            cur = self._conn.cursor()
            sql = """
                SELECT
                    mf.*,
                    c.chat_name,
                    m.sender_name,
                    m.timestamp_ms,
                    m.content_type AS msg_content_type,
                    m.media_status AS msg_media_status,
                    at.transcript_text,
                    me.extracted_json
                FROM media_files mf
                LEFT JOIN chats c ON mf.chat_id = c.chat_id
                LEFT JOIN messages m ON mf.message_id = m.message_id
                LEFT JOIN audio_transcripts at ON mf.media_id = at.media_id
                LEFT JOIN media_extractions me ON mf.media_id = me.media_id
                WHERE 1=1
            """
            params: list = []
            if chat_id:
                sql += " AND mf.chat_id = ?"
                params.append(chat_id)
            if media_type and media_type != "all":
                sql += " AND mf.media_type = ?"
                params.append(media_type)
            if query and query.strip():
                sql += " AND (mf.file_name LIKE ? OR c.chat_name LIKE ?)"
                like_q = f"%{query.strip()}%"
                params.extend([like_q, like_q])

            sql += " ORDER BY m.timestamp_ms DESC, mf.archived_at DESC"
            if limit and limit > 0:
                sql += " LIMIT ?"
                params.append(limit)

            cur.execute(sql, params)
            items = []
            for r in cur.fetchall():
                d = dict(r)
                raw_ext = d.pop("extracted_json", None)
                if raw_ext:
                    try:
                        d["extracted_fields"] = json.loads(raw_ext)
                    except (json.JSONDecodeError, TypeError):
                        d["extracted_fields"] = None
                else:
                    d["extracted_fields"] = None
                items.append(d)
            return items

    def get_media(self, media_id: str) -> dict | None:
        """Get single media record by media_id."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM media_files WHERE media_id = ?;", (media_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def save_audio_transcript(
        self,
        media_id: str,
        model_name: str,
        transcript_text: str,
        segments: list[dict] | None = None,
        language: str = "zh",
        message_id: str = "",
        chat_id: str = "",
    ) -> dict:
        """Persist offline Whisper speech-to-text transcript for an audio media record."""
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        seg_json = json.dumps(segments or [], ensure_ascii=False)
        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO audio_transcripts (
                    media_id, message_id, chat_id, model_name, language,
                    transcript_text, segments_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(media_id) DO UPDATE SET
                    model_name = excluded.model_name,
                    language = excluded.language,
                    transcript_text = excluded.transcript_text,
                    segments_json = excluded.segments_json,
                    created_at = excluded.created_at;
                """,
                (media_id, message_id, chat_id, model_name, language, transcript_text, seg_json, now_iso),
            )
        return {
            "media_id": media_id,
            "message_id": message_id,
            "chat_id": chat_id,
            "model_name": model_name,
            "language": language,
            "transcript_text": transcript_text,
            "segments": segments or [],
            "created_at": now_iso,
        }

    def get_audio_transcript(self, media_id: str) -> dict | None:
        """Retrieve cached transcript for ``media_id`` if present."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM audio_transcripts WHERE media_id = ?;", (media_id,))
            row = cur.fetchone()
            if not row:
                return None
            d = dict(row)
            raw_seg = d.pop("segments_json", "[]")
            try:
                d["segments"] = json.loads(raw_seg or "[]")
            except (json.JSONDecodeError, TypeError):
                d["segments"] = []
            return d

    def save_media_extraction(
        self,
        media_id: str,
        doc_type: str,
        extracted_fields: dict,
        redaction_summary: dict | None = None,
        model_used: str = "",
        message_id: str = "",
        chat_id: str = "",
    ) -> dict:
        """Persist Gemini Function Calling extracted receipt/contract fields."""
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        ext_json = json.dumps(extracted_fields or {}, ensure_ascii=False)
        red_json = json.dumps(redaction_summary or {}, ensure_ascii=False)
        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO media_extractions (
                    media_id, message_id, chat_id, doc_type,
                    extracted_json, redaction_json, model_used, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(media_id) DO UPDATE SET
                    doc_type = excluded.doc_type,
                    extracted_json = excluded.extracted_json,
                    redaction_json = excluded.redaction_json,
                    model_used = excluded.model_used,
                    created_at = excluded.created_at;
                """,
                (media_id, message_id, chat_id, doc_type, ext_json, red_json, model_used, now_iso),
            )
        return {
            "media_id": media_id,
            "message_id": message_id,
            "chat_id": chat_id,
            "doc_type": doc_type,
            "extracted_fields": extracted_fields or {},
            "redaction_summary": redaction_summary or {},
            "model_used": model_used,
            "created_at": now_iso,
        }

    def get_media_extraction(self, media_id: str) -> dict | None:
        """Retrieve stored Gemini extraction result for ``media_id`` if present."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM media_extractions WHERE media_id = ?;", (media_id,))
            row = cur.fetchone()
            if not row:
                return None
            d = dict(row)
            try:
                d["extracted_fields"] = json.loads(d.pop("extracted_json", "{}") or "{}")
            except (json.JSONDecodeError, TypeError):
                d["extracted_fields"] = {}
            try:
                d["redaction_summary"] = json.loads(d.pop("redaction_json", "{}") or "{}")
            except (json.JSONDecodeError, TypeError):
                d["redaction_summary"] = {}
            return d

    def save_insight(
        self,
        chat_id: str,
        summary: str,
        action_items: list[dict],
        suggested_replies: list[dict],
        important_files: list[dict],
        urgency: str = "normal",
        engine_used: str = "local-smart-rules",
    ) -> dict:
        """Save an AI analysis insight for a chat."""
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        actions_json = json.dumps(action_items or [], ensure_ascii=False)
        replies_json = json.dumps(suggested_replies or [], ensure_ascii=False)
        files_json = json.dumps(important_files or [], ensure_ascii=False)

        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO insights (
                    chat_id, summary, action_items, suggested_replies,
                    important_files, urgency, engine_used, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    chat_id,
                    summary,
                    actions_json,
                    replies_json,
                    files_json,
                    urgency,
                    engine_used,
                    now_iso,
                ),
            )
            insight_id = cur.lastrowid

        return {
            "insight_id": insight_id,
            "chat_id": chat_id,
            "summary": summary,
            "action_items": action_items,
            "suggested_replies": suggested_replies,
            "important_files": important_files,
            "urgency": urgency,
            "engine_used": engine_used,
            "created_at": now_iso,
        }

    def get_latest_insight(self, chat_id: str) -> dict | None:
        """Retrieve most recent insight for a chat."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                SELECT * FROM insights
                WHERE chat_id = ?
                ORDER BY insight_id DESC
                LIMIT 1;
                """,
                (chat_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            res = dict(row)
            try:
                res["action_items"] = json.loads(res.get("action_items") or "[]")
            except (json.JSONDecodeError, TypeError):
                res["action_items"] = []
            try:
                res["suggested_replies"] = json.loads(res.get("suggested_replies") or "[]")
            except (json.JSONDecodeError, TypeError):
                res["suggested_replies"] = []
            try:
                res["important_files"] = json.loads(res.get("important_files") or "[]")
            except (json.JSONDecodeError, TypeError):
                res["important_files"] = []
            return res

    def update_action_item_status(
        self,
        chat_id: str,
        action_index: int,
        done: bool,
    ) -> dict | None:
        """Update completion status of an action item in the latest insight."""
        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute(
                """
                SELECT insight_id, action_items FROM insights
                WHERE chat_id = ?
                ORDER BY insight_id DESC
                LIMIT 1;
                """,
                (chat_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            insight_id = row[0]
            try:
                action_items = json.loads(row[1] or "[]")
            except (json.JSONDecodeError, TypeError):
                action_items = []

            if 0 <= action_index < len(action_items):
                action_items[action_index]["done"] = bool(done)
                actions_json = json.dumps(action_items, ensure_ascii=False)
                cur.execute(
                    "UPDATE insights SET action_items = ? WHERE insight_id = ?;",
                    (actions_json, insight_id),
                )
                return self.get_latest_insight(chat_id)
            return None

    def get_dashboard_stats(self) -> dict:
        """Calculate overall dashboard statistics."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM chats;")
            total_chats = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM chats WHERE monitored = 1;")
            monitored_chats = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM messages;")
            total_messages = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM media_files;")
            archived_media_count = cur.fetchone()[0]

            cur.execute(
                """
                SELECT COALESCE(SUM(size_bytes), 0)
                FROM (
                    SELECT MAX(size_bytes) AS size_bytes
                    FROM media_files
                    GROUP BY vault_rel_path
                );
                """
            )
            total_media_bytes = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM messages WHERE media_status IN ('pending', 'cached_pending');")
            pending_media_count = cur.fetchone()[0]

            # Count pending action items across latest insights
            cur.execute(
                """
                SELECT action_items FROM insights
                GROUP BY chat_id
                HAVING insight_id = MAX(insight_id);
                """
            )
            total_action_items = 0
            for r in cur.fetchall():
                try:
                    items = json.loads(r[0] or "[]")
                    total_action_items += len([item for item in items if not item.get("done")])
                except (json.JSONDecodeError, TypeError):
                    continue

            return {
                "total_chats": total_chats,
                "monitored_chats": monitored_chats,
                "total_messages": total_messages,
                "archived_media_count": archived_media_count,
                "total_media_bytes": total_media_bytes,
                "pending_media_count": pending_media_count,
                "action_items_count": total_action_items,
            }
