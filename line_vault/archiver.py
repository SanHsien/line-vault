"""Media archiver for LINE E2EE media payloads, cache scanning, and demo seeding."""

import datetime
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from line_vault.crypto import (
    decrypt_e2ee_media,
    encrypt_e2ee_media,
    generate_key_material,
    sniff_media_format,
)
from line_vault.db import VaultDB
from line_vault.line_reader import BuiltinLineReader, try_deobfuscate_xor_media


def _sanitize_path_part(text: str) -> str:
    """Sanitize string for safe directory and file names."""
    return re.sub(r"[^a-zA-Z0-9_\-]", "_", text)


def _sanitize_chat_folder_name(chat_name: str, fallback_id: str = "") -> str:
    """Sanitize chat room name for directory names, preserving CJK/Unicode and replacing illegal chars."""
    if not chat_name or not str(chat_name).strip():
        return _sanitize_path_part(fallback_id) if fallback_id else "chat"
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(chat_name)).strip(" ._")
    if not cleaned:
        return _sanitize_path_part(fallback_id) if fallback_id else "chat"
    return cleaned


class MediaArchiver:
    """Handles permanent archiving of LINE media attachments, cache extraction, and mock seeding."""

    def __init__(self, vault_dir: Path | str, db: VaultDB):
        self.vault_dir = Path(vault_dir).resolve()
        self.media_dir = self.vault_dir / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.db = db

    def _get_chat_folder_name(self, chat_id: str, chat_name: str | None = None) -> str:
        """Resolve destination subdirectory for a chat room according to settings."""
        settings = self.db.get_settings() if hasattr(self, "db") and self.db else {}
        if not settings.get("organize_by_chat_name", True):
            return _sanitize_path_part(chat_id)
        effective_name = chat_name
        if not effective_name and hasattr(self, "db") and self.db:
            chat_info = self.db.get_chat(chat_id)
            if chat_info and chat_info.get("chat_name"):
                effective_name = chat_info["chat_name"]
        return _sanitize_chat_folder_name(effective_name or chat_id, fallback_id=chat_id)

    def _get_storage_root(self) -> Path:
        """Resolve base media storage root directory according to settings."""
        if hasattr(self, "db") and self.db:
            settings = self.db.get_settings()
            custom_dir = settings.get("media_storage_dir")
            if custom_dir and str(custom_dir).strip():
                root = Path(custom_dir).resolve()
                root.mkdir(parents=True, exist_ok=True)
                return root
        return self.media_dir

    @staticmethod
    def _type_bucket_folder(media_type: str, source_role: str = "original") -> str:
        """Map media_type and source_role to a stable subfolder bucket name."""
        if source_role == "sticker":
            return "stickers"
        if media_type == "image":
            return "images"
        if media_type == "video":
            return "videos"
        if media_type == "audio":
            return "audio"
        return "files"

    @staticmethod
    def _format_year_month(timestamp_ms: int | None) -> str:
        """Format millisecond timestamp as YYYY-MM in local timezone (or current month if invalid)."""
        if timestamp_ms and timestamp_ms > 0:
            try:
                ts_sec = timestamp_ms / 1000.0 if timestamp_ms > 10_000_000_000 else float(timestamp_ms)
                dt = datetime.datetime.fromtimestamp(ts_sec)
                return dt.strftime("%Y-%m")
            except (ValueError, OSError, OverflowError):
                pass
        return datetime.datetime.now().strftime("%Y-%m")

    def _resolve_media_folder(
        self,
        chat_id: str,
        chat_name: str | None = None,
        *,
        message_id: str | None = None,
        media_type: str = "file",
        source_role: str = "original",
        timestamp_ms: int | None = None,
    ) -> Path:
        """Resolve target directory honoring chat folder + optional year-month / media-type layering."""
        storage_root = self._get_storage_root()
        folder_name = self._get_chat_folder_name(chat_id, chat_name)
        target = storage_root / folder_name

        settings = self.db.get_settings() if hasattr(self, "db") and self.db else {}
        mode = settings.get("media_subfolder_mode", "flat")
        if mode in ("year_month", "year_month_and_type"):
            eff_ts = timestamp_ms
            if (eff_ts is None or eff_ts <= 0) and message_id and hasattr(self, "db") and self.db:
                eff_ts = self.db.get_message_timestamp_ms(message_id)
            target = target / self._format_year_month(eff_ts)
        if mode in ("media_type", "year_month_and_type"):
            target = target / self._type_bucket_folder(media_type, source_role)

        target.mkdir(parents=True, exist_ok=True)
        return target

    def migrate_media_subfolder_layout(self) -> dict:
        """Idempotently reorganize existing archived media files into the configured subfolder layout."""
        storage_root = self._get_storage_root()
        base_vault = self.vault_dir.resolve()

        with self.db._lock:
            cur = self.db._conn.cursor()
            cur.execute(
                """
                SELECT
                    mf.media_id,
                    mf.message_id,
                    mf.chat_id,
                    mf.media_type,
                    mf.source_role,
                    mf.vault_rel_path,
                    m.timestamp_ms,
                    c.chat_name
                FROM media_files mf
                LEFT JOIN messages m ON mf.message_id = m.message_id
                LEFT JOIN chats c ON mf.chat_id = c.chat_id
                ORDER BY mf.archived_at ASC, mf.media_id ASC;
                """
            )
            rows = [dict(r) for r in cur.fetchall()]

        moved_files = 0
        updated_records = 0
        already_aligned = 0
        missing_files = 0
        moved_source_map: dict[Path, Path] = {}
        touched_old_dirs: set[Path] = set()
        updates: list[tuple[str, str]] = []

        for row in rows:
            rel_path = row.get("vault_rel_path") or ""
            if not rel_path:
                missing_files += 1
                continue
            old_path = Path(rel_path)
            if not old_path.is_absolute():
                old_abs = (base_vault / old_path).resolve()
                if not old_abs.is_file():
                    cand = (storage_root / old_path).resolve()
                    if cand.is_file():
                        old_abs = cand
            else:
                old_abs = old_path.resolve()

            target_dir = self._resolve_media_folder(
                chat_id=row["chat_id"],
                chat_name=row.get("chat_name"),
                message_id=row.get("message_id"),
                media_type=row.get("media_type") or "file",
                source_role=row.get("source_role") or "original",
                timestamp_ms=row.get("timestamp_ms"),
            )
            new_abs = (target_dir / old_abs.name).resolve()

            if old_abs == new_abs:
                already_aligned += 1
                continue

            if old_abs in moved_source_map:
                final_abs = moved_source_map[old_abs]
            elif old_abs.is_file():
                touched_old_dirs.add(old_abs.parent)
                if new_abs.is_file():
                    try:
                        old_abs.unlink()
                    except OSError:
                        pass
                else:
                    shutil.move(str(old_abs), str(new_abs))
                moved_source_map[old_abs] = new_abs
                final_abs = new_abs
                moved_files += 1
            elif new_abs.is_file():
                final_abs = new_abs
            else:
                missing_files += 1
                continue

            try:
                new_rel = final_abs.relative_to(base_vault).as_posix()
            except ValueError:
                new_rel = str(final_abs)
            if new_rel != rel_path:
                updates.append((new_rel, row["media_id"]))
                updated_records += 1

        if updates:
            with self.db._lock, self.db._conn:
                self.db._conn.executemany(
                    "UPDATE media_files SET vault_rel_path = ? WHERE media_id = ?;",
                    updates,
                )

        # Clean up empty intermediate layer directories (never remove storage_root or chat root folders)
        for old_dir in sorted(touched_old_dirs, key=lambda p: len(p.parts), reverse=True):
            curr = old_dir
            while curr != storage_root and storage_root in curr.parents and curr.parent != storage_root:
                try:
                    next(curr.iterdir())
                    break
                except StopIteration:
                    try:
                        curr.rmdir()
                    except OSError:
                        break
                    curr = curr.parent
                except OSError:
                    break

        return {
            "mode": self.db.get_settings().get("media_subfolder_mode", "flat"),
            "moved_files": moved_files,
            "updated_records": updated_records,
            "already_aligned": already_aligned,
            "missing_files": missing_files,
        }

    def archive_encrypted_bytes(
        self,
        message_id: str,
        chat_id: str,
        encrypted_data: bytes,
        material_b64: str,
        fallback_filename: str | None = None,
        source_role: str = "original",
    ) -> dict:
        """Authenticate, decrypt, inspect, and permanently archive an encrypted media payload."""
        decrypted_bytes = decrypt_e2ee_media(encrypted_data, material_b64)
        info = sniff_media_format(decrypted_bytes, fallback_filename)

        safe_msg = _sanitize_path_part(message_id)
        chat_folder = self._resolve_media_folder(
            chat_id,
            message_id=message_id,
            media_type=info["media_type"],
            source_role=source_role,
        )

        sha10 = info["sha256"][:10]
        ext = info["ext"]
        filename = fallback_filename or f"{safe_msg}_{sha10}{ext}"
        if not filename.endswith(ext):
            filename += ext

        dest_file = chat_folder / f"{safe_msg}_{sha10}{ext}"
        with open(dest_file, "wb") as f:
            f.write(decrypted_bytes)

        try:
            rel_path = dest_file.relative_to(self.vault_dir).as_posix()
        except ValueError:
            rel_path = str(dest_file.resolve())
        media_id = f"m_{safe_msg}_{sha10[:8]}"

        record = self.db.register_media(
            media_id=media_id,
            message_id=message_id,
            chat_id=chat_id,
            media_type=info["media_type"],
            file_name=filename,
            mime_type=info["mime_type"],
            format_name=info["format"],
            size_bytes=info["size_bytes"],
            sha256=info["sha256"],
            vault_rel_path=rel_path,
            source_role=source_role,
        )
        return record

    def scan_and_archive_line_cache(
        self,
        chat_id: str,
        message_id: str,
        cache_root: Path | str,
        material_b64: str | None = None,
        declared_bytes: int = 0,
        fallback_filename: str | None = None,
        thumb_path: Path | str | None = None,
    ) -> dict:
        """Scan LINE cache directory for a candidate matching declared_bytes + 32, decrypt, and archive."""
        root = Path(cache_root).resolve()
        if not root.exists():
            return {"status": "cache_root_not_found", "message_id": message_id}

        chat_hash = hashlib.sha1(chat_id.encode("utf-8")).hexdigest()
        expected_size = declared_bytes + 32

        # Candidate paths to inspect (only when declared_bytes > 0 and material_b64)
        candidate_paths: list[Path] = []
        if declared_bytes > 0 and material_b64:
            # 1. Standard LINE 26.x cache pattern: <account_bucket>/<chat_hash>/m/
            has_chat_bucket = False
            for bucket in root.glob(f"*/{chat_hash}"):
                if bucket.is_dir():
                    has_chat_bucket = True
                    m_dir = bucket / "m"
                    if m_dir.is_dir():
                        try:
                            for match in m_dir.iterdir():
                                if match.is_file() and match.stat().st_size == expected_size:
                                    candidate_paths.append(match)
                        except OSError:
                            continue

            # 2. Bounded fallback search only when this chat has no dedicated bucket folder
            if not candidate_paths and not has_chat_bucket:
                inspected = 0
                for f in root.rglob("*"):
                    inspected += 1
                    if inspected > 1200:
                        break
                    try:
                        if f.is_file() and f.stat().st_size == expected_size:
                            candidate_paths.append(f)
                    except OSError:
                        continue

        for cand in candidate_paths:
            try:
                with open(cand, "rb") as cf:
                    cand_data = cf.read()
                record = self.archive_encrypted_bytes(
                    message_id=message_id,
                    chat_id=chat_id,
                    encrypted_data=cand_data,
                    material_b64=material_b64,
                    fallback_filename=fallback_filename,
                    source_role="original",
                )
                return {"status": "archived", "media": record, "source_cache": str(cand)}
            except (ValueError, OSError, sqlite3.Error):
                continue

        # If original not yet in cache, check if thumbnail exists
        if thumb_path:
            t_path = Path(thumb_path).resolve()
            if t_path.is_file():
                try:
                    with open(t_path, "rb") as tf:
                        t_data = tf.read()
                    # Check if thumb is encrypted, single-byte XOR obfuscated, or plaintext
                    try:
                        thumb_decrypted = decrypt_e2ee_media(t_data, material_b64) if material_b64 else t_data
                    except ValueError:
                        thumb_decrypted = t_data

                    info = sniff_media_format(thumb_decrypted, fallback_filename or "thumb.jpg")
                    if info["format"] == "bin":
                        deobf = try_deobfuscate_xor_media(thumb_decrypted)
                        deobf_info = sniff_media_format(deobf, fallback_filename or "thumb.jpg")
                        if deobf_info["format"] != "bin":
                            thumb_decrypted = deobf
                            info = deobf_info

                    if info.get("format") == "bin" or info.get("media_type") not in ("image", "video"):
                        # Thumbnail is still encrypted or undecodable; do not save corrupt file with .jpg extension
                        return {"status": "thumb_undecodable", "message_id": message_id}
                    safe_msg = _sanitize_path_part(message_id)
                    chat_folder = self._resolve_media_folder(
                        chat_id,
                        message_id=message_id,
                        media_type="image",
                        source_role="thumbnail",
                    )

                    dest_file = chat_folder / f"{safe_msg}_thumb_{info['sha256'][:8]}{info['ext']}"
                    with open(dest_file, "wb") as f:
                        f.write(thumb_decrypted)

                    try:
                        rel_path = dest_file.relative_to(self.vault_dir).as_posix()
                    except ValueError:
                        rel_path = str(dest_file.resolve())
                    media_id = f"m_{safe_msg}_thumb"

                    if not self.db.get_chat(chat_id):
                        self.db.upsert_chat(chat_id=chat_id, chat_name=chat_id)
                    # Ensure message row exists and mark as cached_pending before registering media FK
                    self.db.upsert_message(
                        message_id=message_id,
                        chat_id=chat_id,
                        media_status="cached_pending",
                        file_name=fallback_filename or "",
                    )
                    record = self.db.register_media(
                        media_id=media_id,
                        message_id=message_id,
                        chat_id=chat_id,
                        media_type="image",
                        file_name=f"thumb_{fallback_filename or 'preview.jpg'}",
                        mime_type=info["mime_type"],
                        format_name=info["format"],
                        size_bytes=info["size_bytes"],
                        sha256=info["sha256"],
                        vault_rel_path=rel_path,
                        source_role="thumbnail",
                    )
                    self.db.upsert_message(
                        message_id=message_id,
                        chat_id=chat_id,
                        media_status="cached_pending",
                        file_name=fallback_filename or "",
                    )
                    return {
                        "status": "cached_pending",
                        "media": record,
                        "pending_original": True,
                    }
                except (ValueError, OSError, sqlite3.Error) as exc:
                    return {
                        "status": "thumbnail_error",
                        "message_id": message_id,
                        "error": str(exc),
                    }

        return {"status": "not_found", "message_id": message_id}

    def archive_local_file(
        self,
        chat_id: str,
        message_id: str,
        source_file: Path | str,
        fallback_filename: str | None = None,
        source_role: str = "original",
    ) -> dict:
        """Directly archive a local disk file (e.g. from downloadedPath or originalPath) as original media."""
        src_path = Path(source_file).resolve()
        if not src_path.is_file():
            return {"status": "file_not_found", "message_id": message_id}

        try:
            file_bytes = src_path.read_bytes()
        except OSError as exc:
            return {"status": "read_error", "message_id": message_id, "error": str(exc)}

        info = sniff_media_format(file_bytes, fallback_filename or src_path.name)
        safe_msg = _sanitize_path_part(message_id)
        chat_folder = self._resolve_media_folder(
            chat_id,
            message_id=message_id,
            media_type=info["media_type"],
            source_role=source_role,
        )

        eff_filename = fallback_filename or src_path.name
        dest_file = chat_folder / f"{safe_msg}_{info['sha256'][:8]}{info['ext']}"
        with open(dest_file, "wb") as f:
            f.write(file_bytes)

        try:
            rel_path = dest_file.relative_to(self.vault_dir).as_posix()
        except ValueError:
            rel_path = str(dest_file.resolve())

        media_id = f"m_{safe_msg}_{info['sha256'][:8]}"
        if not self.db.get_chat(chat_id):
            self.db.upsert_chat(chat_id=chat_id, chat_name=chat_id)

        self.db.upsert_message(
            message_id=message_id,
            chat_id=chat_id,
            media_status="archived",
            file_name=eff_filename,
        )
        record = self.db.register_media(
            media_id=media_id,
            message_id=message_id,
            chat_id=chat_id,
            media_type=info["media_type"],
            file_name=eff_filename,
            mime_type=info["mime_type"],
            format_name=info["format"],
            size_bytes=info["size_bytes"],
            sha256=info["sha256"],
            vault_rel_path=rel_path,
            source_role=source_role,
        )
        self.db.upsert_message(
            message_id=message_id,
            chat_id=chat_id,
            media_status="archived",
            file_name=eff_filename,
        )
        return {"status": "archived", "media": record, "source_role": source_role}

    def auto_link_cached_media_to_chats(
        self,
        cache_root: Path | str,
        *,
        chat_ids: list[str] | set[str] | None = None,
        since_ms: int | None = None,
    ) -> int:
        """Scan cache directory, correlate subfolders matching sha1(chat_id), and auto-archive media.

        When ``chat_ids`` or ``since_ms`` is supplied (incremental sync), only those chats and
        recently modified cache files are inspected to avoid re-hashing the entire historical cache.
        """
        root = Path(cache_root).resolve()
        if not root.exists():
            return 0

        chats = self.db.list_chats()
        if not chats:
            return 0
        if chat_ids is not None:
            allowed_ids = set(chat_ids)
            chats = [c for c in chats if c["chat_id"] in allowed_ids]
            if not chats:
                return 0

        min_mtime_sec = ((int(since_ms) - 60_000) / 1000.0) if (since_ms and int(since_ms) > 0) else 0.0

        hash_map: dict[str, dict] = {}
        for c in chats:
            cid = c["chat_id"]
            h = hashlib.sha1(cid.encode("utf-8")).hexdigest()
            hash_map[h] = c

        total_linked = 0

        for chash, chat_info in hash_map.items():
            cid = chat_info["chat_id"]
            cname = chat_info.get("chat_name") or cid

            # Look for Cache/*/<chash>/**/*
            candidate_files: list[Path] = []
            for m_dir in root.glob(f"*/{chash}/**"):
                if m_dir.is_dir():
                    try:
                        for f in m_dir.iterdir():
                            if not f.is_file():
                                continue
                            st = f.stat()
                            if st.st_size <= 128:
                                continue
                            if min_mtime_sec > 0.0 and st.st_mtime < min_mtime_sec:
                                continue
                            candidate_files.append(f)
                    except OSError:
                        continue

            for f in candidate_files:
                try:
                    raw = f.read_bytes()
                    info = sniff_media_format(raw, fallback_filename=f.name)
                    if info["format"] == "bin":
                        deobf = try_deobfuscate_xor_media(raw)
                        deobf_info = sniff_media_format(deobf, fallback_filename=f.name)
                        if deobf_info["format"] != "bin":
                            raw = deobf
                            info = deobf_info

                    if info["format"] in ("bin", "unknown"):
                        continue

                    mtime_ms = int(f.stat().st_mtime * 1000)
                    chat_folder = self._resolve_media_folder(
                        cid,
                        cname,
                        media_type=info["media_type"],
                        source_role="cache_recovery",
                        timestamp_ms=mtime_ms,
                    )
                    dest_file = chat_folder / f"cache_{info['sha256'][:10]}{info['ext']}"
                    if not dest_file.exists():
                        with open(dest_file, "wb") as out:
                            out.write(raw)

                    try:
                        rel_path = dest_file.relative_to(self.vault_dir).as_posix()
                    except ValueError:
                        rel_path = str(dest_file.resolve())

                    media_id = f"m_cache_{info['sha256'][:12]}"
                    if not self.db.get_media(media_id):
                        dummy_msg_id = f"msg_{cid[-6:]}_{info['sha256'][:8]}"
                        self.db.upsert_message(
                            message_id=dummy_msg_id,
                            chat_id=cid,
                            content_type=info["media_type"],
                            text_content=f"[{info['media_type'].upper()}] {dest_file.name}",
                            media_status="archived",
                            file_name=dest_file.name,
                        )
                        self.db.register_media(
                            media_id=media_id,
                            message_id=dummy_msg_id,
                            chat_id=cid,
                            media_type=info["media_type"],
                            file_name=dest_file.name,
                            mime_type=info["mime_type"],
                            format_name=info["format"],
                            size_bytes=info["size_bytes"],
                            sha256=info["sha256"],
                            vault_rel_path=rel_path,
                            source_role="cache_recovery",
                        )
                        total_linked += 1
                except (OSError, ValueError, sqlite3.Error):
                    continue

        return total_linked

    def scan_local_line_directory(self, line_data_dir: Path | str, analyzer=None) -> dict:
        """Scan a local LINE Data/Cache directory and import/archive discovered media assets."""
        root = Path(line_data_dir).resolve()
        if not root.exists():
            raise FileNotFoundError(f"LINE directory not found: {root}")

        edb_files = [p.name for p in root.rglob("*.edb") if p.is_file()]
        files_inspected = 0
        media_imported = 0
        chat_id = "c_local_line_scan"

        for candidate in root.rglob("*"):
            if not candidate.is_file():
                continue
            if candidate.suffix.lower() in (".edb", ".edb-wal", ".edb-shm", ".db", ".sqlite", ".ini", ".log"):
                continue
            files_inspected += 1
            if files_inspected > 500:
                break
            try:
                size = candidate.stat().st_size
                if size == 0 or size > 50 * 1024 * 1024:
                    continue
                raw = candidate.read_bytes()
                restored = try_deobfuscate_xor_media(raw)
                info = sniff_media_format(restored, fallback_filename=candidate.name)
                if info["format"] == "bin":
                    continue

                if not self.db.get_chat(chat_id):
                    self.db.upsert_chat(
                        chat_id=chat_id,
                        chat_name="本機 LINE 快取掃描歸檔",
                        chat_type="group",
                        monitored=True,
                        notes=f"自動掃描自 {root}",
                    )

                sha10 = info["sha256"][:10]
                msg_id = f"scan_{sha10}"
                mtime_ms = int(candidate.stat().st_mtime * 1000)
                ext = info["ext"]
                safe_name = candidate.name if candidate.name.endswith(ext) else f"{candidate.stem}{ext}"

                chat_folder = self._resolve_media_folder(
                    chat_id,
                    "本機 LINE 快取掃描歸檔",
                    message_id=msg_id,
                    media_type=info["media_type"],
                    source_role="original",
                    timestamp_ms=mtime_ms,
                )
                dest_file = chat_folder / f"{msg_id}{ext}"
                dest_file.write_bytes(restored)

                try:
                    rel_path = dest_file.relative_to(self.vault_dir).as_posix()
                except ValueError:
                    rel_path = str(dest_file.resolve())

                self.db.upsert_message(
                    message_id=msg_id,
                    chat_id=chat_id,
                    sender_id="local_line",
                    sender_name="LINE 本機快取",
                    timestamp_ms=mtime_ms,
                    content_type=info["media_type"],
                    text_content=f"自本機快取永久歸檔：{safe_name}",
                    media_status="archived",
                    file_name=safe_name,
                )
                self.db.register_media(
                    media_id=f"m_{msg_id}",
                    message_id=msg_id,
                    chat_id=chat_id,
                    media_type=info["media_type"],
                    file_name=safe_name,
                    mime_type=info["mime_type"],
                    format_name=info["format"],
                    size_bytes=info["size_bytes"],
                    sha256=info["sha256"],
                    vault_rel_path=rel_path,
                    source_role="original",
                )
                media_imported += 1
            except OSError:
                continue

        if media_imported > 0 and analyzer is not None:
            analyzer.analyze_chat(chat_id)

        return {
            "scanned_dir": str(root),
            "edb_databases_found": edb_files,
            "files_inspected": files_inspected,
            "media_imported": media_imported,
        }

    def download_and_archive_sticker(
        self,
        chat_id: str,
        message_id: str,
        stk_id: str | int,
        stk_pkg_id: str | int | None = None,
        stk_ver: str | int | None = None,
        chat_name: str | None = None,
        fetcher=None,
        sticker_root: Path | str | None = None,
    ) -> dict:
        """Download or fetch from local LINE cache a sticker, permanently archiving it to the vault."""
        stk_id_str = str(stk_id).strip()
        if not stk_id_str:
            return {"status": "invalid_sticker_id", "message_id": message_id}

        chat_folder = self._resolve_media_folder(
            chat_id,
            chat_name,
            message_id=message_id,
            media_type="image",
            source_role="sticker",
        )

        dest_file = chat_folder / f"sticker_{stk_id_str}.png"
        media_id = f"m_stk_{_sanitize_path_part(message_id)}_{stk_id_str}"

        try:
            rel_path = dest_file.relative_to(self.vault_dir).as_posix()
        except ValueError:
            rel_path = str(dest_file.resolve())

        # 1. Local vault cache first (repeat without re-downloading)
        if dest_file.is_file() and dest_file.stat().st_size > 0:
            existing = self.db.get_media(media_id)
            if existing:
                self.db.upsert_message(
                    message_id=message_id,
                    chat_id=chat_id,
                    media_status="archived",
                    file_name=f"sticker_{stk_id_str}.png",
                )
                return {"status": "archived", "media": existing, "cached": True}

            sticker_bytes = dest_file.read_bytes()
            record = self.db.register_media(
                media_id=media_id,
                message_id=message_id,
                chat_id=chat_id,
                media_type="image",
                file_name=f"sticker_{stk_id_str}.png",
                mime_type="image/png",
                format_name="png",
                size_bytes=len(sticker_bytes),
                sha256=hashlib.sha256(sticker_bytes).hexdigest(),
                vault_rel_path=rel_path,
                source_role="sticker",
            )
            return {"status": "archived", "media": record, "cached": True}

        # 2. Check local Windows LINE Sticker cache: %LOCALAPPDATA%\\LINE\\Data\\Sticker\\<STKPKGID>\\<STKID>.png
        sticker_bytes = None
        stk_pkg_str = str(stk_pkg_id).strip() if stk_pkg_id else ""
        candidate_paths: list[Path] = []
        if sticker_root:
            s_root = Path(sticker_root).resolve()
            if stk_pkg_str:
                candidate_paths.append(s_root / stk_pkg_str / f"{stk_id_str}.png")
            candidate_paths.append(s_root / f"{stk_id_str}.png")
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        if local_appdata and stk_pkg_str:
            candidate_paths.append(
                Path(local_appdata) / "LINE" / "Data" / "Sticker" / stk_pkg_str / f"{stk_id_str}.png"
            )

        for cand in candidate_paths:
            try:
                if cand.is_file() and cand.stat().st_size > 0:
                    sticker_bytes = cand.read_bytes()
                    break
            except OSError:
                continue

        # 3. If missing from local cache, download from official LINE sticker CDN
        if sticker_bytes is None:
            cdn_urls = [
                f"https://stickershop.line-scdn.net/stickershop/v1/sticker/{stk_id_str}/iPhone/sticker@2x.png",
                f"https://stickershop.line-scdn.net/stickershop/v1/sticker/{stk_id_str}/android/sticker.png",
            ]
            for url in cdn_urls:
                if fetcher is not None:
                    try:
                        res = fetcher(url)
                        if res and len(res) > 0:
                            sticker_bytes = res
                            break
                    except (OSError, ValueError, RuntimeError):
                        continue
                else:
                    req = urllib.request.Request(
                        url,
                        headers={"User-Agent": "LINE/10.0.0 (Windows; Win64; x64)"},
                    )
                    try:
                        with urllib.request.urlopen(req, timeout=10.0) as resp:
                            if resp.status == 200:
                                data = resp.read()
                                if data and len(data) > 0:
                                    sticker_bytes = data
                                    break
                    except (urllib.error.URLError, TimeoutError, OSError):
                        continue

        if sticker_bytes is None:
            return {
                "status": "download_failed",
                "message_id": message_id,
                "sticker_id": stk_id_str,
                "error": "Sticker could not be retrieved from local cache or CDN",
            }

        dest_file.write_bytes(sticker_bytes)
        record = self.db.register_media(
            media_id=media_id,
            message_id=message_id,
            chat_id=chat_id,
            media_type="image",
            file_name=f"sticker_{stk_id_str}.png",
            mime_type="image/png",
            format_name="png",
            size_bytes=len(sticker_bytes),
            sha256=hashlib.sha256(sticker_bytes).hexdigest(),
            vault_rel_path=rel_path,
            source_role="sticker",
        )
        return {"status": "archived", "media": record, "file_path": str(dest_file)}

    def sync_from_mcp_reader(
        self,
        chat_name: str | None = None,
        days: int = 0,
        analyzer=None,
        reader_script: Path | str | None = None,
        cache_root: Path | str | None = None,
        runner=None,
    ) -> dict:
        """Bridge with line-desktop-mcp encrypted .edb / WAL reader.

        Extracts chats, messages, and key materials, then uses scan_and_archive_line_cache
        to permanently save media from local LINE cache before expiration.
        """
        if reader_script is not None:
            resolved_reader = Path(reader_script).resolve()
        else:
            env_reader = os.environ.get("LINE_VAULT_READER_SCRIPT")
            if env_reader:
                resolved_reader = Path(env_reader).resolve()
            else:
                resolved_reader = Path("C:/GitHub/line-desktop-mcp/src/extensions/python/line-reader.py").resolve()

        python_exe = os.environ.get("LINE_MCP_PYTHON", sys.executable)

        if cache_root is not None:
            resolved_cache_root = Path(cache_root).resolve()
        else:
            local_appdata = os.environ.get("LOCALAPPDATA", "")
            resolved_cache_root = (
                Path(local_appdata) / "LINE" / "Data"
                if local_appdata
                else Path("vault_data/cache")
            )

        if runner is None:
            env_reader = os.environ.get("LINE_VAULT_READER_SCRIPT")
            explicit_reader = reader_script or env_reader
            if not explicit_reader or not Path(explicit_reader).resolve().is_file() or getattr(sys, "frozen", False):
                # Always use the built-in native Windows LINE Reader Engine by default
                native_reader = BuiltinLineReader(line_root=resolved_cache_root)
                return native_reader.run_native_sync(
                    self,
                    chat_name=chat_name,
                    days=days,
                    analyzer=analyzer,
                )

            def default_runner(action: str, extra_args: list[str]) -> dict:
                cmd = [python_exe, str(resolved_reader), action, *extra_args]
                payload = {}
                if action == "recent":
                    days_val = int(extra_args[0]) if extra_args and extra_args[0].isdigit() else days
                    payload = {"action": "recent", "days": days_val}
                elif action == "messages":
                    c_name = extra_args[0] if extra_args else (chat_name or "")
                    days_val = int(extra_args[1]) if len(extra_args) > 1 and extra_args[1].isdigit() else days
                    payload = {"action": "messages", "chatName": c_name, "days": days_val}
                input_str = json.dumps(payload)
                try:
                    proc = subprocess.run(
                        cmd,
                        input=input_str,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=30,
                        check=False,
                    )
                    out = proc.stdout.strip()
                    if out:
                        return json.loads(out)
                except (subprocess.SubprocessError, json.JSONDecodeError, OSError):
                    pass
                return {}

            exec_runner = default_runner
        else:
            exec_runner = runner

        recent_res = exec_runner("recent", [str(days)])
        all_recent: list[dict] = []
        if isinstance(recent_res, dict):
            all_recent = recent_res.get("recentChats") or recent_res.get("chats") or []
        elif isinstance(recent_res, list):
            all_recent = recent_res

        chats_to_sync: list[dict] = []
        if chat_name:
            matched = [
                c for c in all_recent
                if (c.get("chatName") or c.get("name")) == chat_name
            ]
            chats_to_sync = matched if matched else [{"chatName": chat_name, "chatType": "group"}]
        else:
            chats_to_sync = all_recent

        chats_synced_count = 0
        messages_synced_count = 0
        media_archived_count = 0
        synced_chat_ids: list[str] = []

        for ch in chats_to_sync:
            c_name = ch.get("chatName") or ch.get("name") or (chat_name if chat_name else "未命名聊天室")
            c_id = ch.get("chatId") or ch.get("id") or f"c_{hashlib.md5(c_name.encode('utf-8')).hexdigest()[:12]}"
            c_type = ch.get("chatType") or ch.get("type") or "group"
            unread = int(ch.get("unreadCount") or 0)

            self.db.upsert_chat(
                chat_id=c_id,
                chat_name=c_name,
                chat_type=c_type,
                monitored=True,
                unread_count=unread,
            )
            chats_synced_count += 1
            synced_chat_ids.append(c_id)

            msg_res = exec_runner("messages", [c_name, str(days), "--include-media-meta"])
            raw_msgs = []
            if isinstance(msg_res, dict):
                raw_msgs = msg_res.get("messages") or []
            elif isinstance(msg_res, list):
                raw_msgs = msg_res

            for msg in raw_msgs:
                msg_id = (
                    msg.get("id")
                    or msg.get("messageId")
                    or f"m_{hashlib.md5(str(msg).encode('utf-8')).hexdigest()[:12]}"
                )
                sender_name = msg.get("sender") or msg.get("senderName") or "成員"
                sender_id = msg.get("senderId") or ""
                text = msg.get("text") or msg.get("content") or ""
                c_type_msg = msg.get("type") or ("image" if msg.get("isImage") else "text")
                ts_ms = int(msg.get("timestampMs") or msg.get("timestamp") or 0)
                if ts_ms < 10000000000:
                    ts_ms *= 1000

                file_name = msg.get("fileName") or ""
                thumb_path = msg.get("thumbPath")

                key_material = msg.get("keyMaterial")
                declared_bytes = msg.get("declaredBytes")
                if not key_material and isinstance(msg.get("media"), dict):
                    media_dict = msg["media"]
                    key_material = media_dict.get("keyMaterial")
                    declared_bytes = media_dict.get("declaredBytes")
                    file_name = file_name or media_dict.get("fileName") or ""
                    thumb_path = thumb_path or media_dict.get("thumbPath")

                initial_status = "none"
                if key_material and declared_bytes:
                    initial_status = "pending"

                self.db.upsert_message(
                    message_id=msg_id,
                    chat_id=c_id,
                    sender_id=sender_id,
                    sender_name=sender_name,
                    timestamp_ms=ts_ms,
                    content_type=c_type_msg,
                    text_content=text,
                    media_status=initial_status,
                    file_name=file_name,
                )
                messages_synced_count += 1

                if key_material and declared_bytes:
                    scan_res = self.scan_and_archive_line_cache(
                        chat_id=c_id,
                        message_id=msg_id,
                        cache_root=resolved_cache_root,
                        material_b64=key_material,
                        declared_bytes=int(declared_bytes),
                        fallback_filename=file_name,
                        thumb_path=thumb_path,
                    )
                    if scan_res.get("status") == "archived":
                        media_archived_count += 1

        if analyzer:
            for cid in synced_chat_ids:
                try:
                    analyzer.analyze_chat(cid)
                except (ValueError, sqlite3.Error):
                    continue

        return {
            "status": "ok",
            "chats_synced": chats_synced_count,
            "messages_synced": messages_synced_count,
            "media_archived": media_archived_count,
        }

    def seed_demo_data(self, analyzer=None) -> dict:
        """Seed realistic Traditional Chinese chat history, media files, and AI insights."""
        # 1. Create Chats
        chats = [
            {
                "chat_id": "c_proj_delivery",
                "chat_name": "專案A-客戶交付群",
                "chat_type": "group",
                "monitored": True,
                "auto_backup_media": True,
                "auto_analyze": True,
                "unread_count": 0,
                "notes": "Q4 客戶重要交付專案，本週五驗收初版",
            },
            {
                "chat_id": "c_rd_core",
                "chat_name": "產品研發核心群",
                "chat_type": "group",
                "monitored": True,
                "auto_backup_media": True,
                "auto_analyze": True,
                "unread_count": 0,
                "notes": "微服務核心演算法與發布追蹤",
            },
            {
                "chat_id": "c_vendor_wang",
                "chat_name": "王小明（供應商）",
                "chat_type": "direct",
                "monitored": True,
                "auto_backup_media": True,
                "auto_analyze": True,
                "unread_count": 1,
                "notes": "伺服器硬體報價與發票請款窗口",
            },
            {
                "chat_id": "c_family_life",
                "chat_name": "家庭生活與帳單群",
                "chat_type": "group",
                "monitored": False,
                "auto_backup_media": False,
                "auto_analyze": False,
                "unread_count": 0,
                "notes": "家庭生活日常與水電開銷",
            },
        ]

        for c in chats:
            self.db.upsert_chat(**c)

        # Base timestamp: recent days
        base_ts = 1730000000000

        # 2. Seed Messages & Media for c_proj_delivery
        key_delivery = generate_key_material()
        self.db.upsert_message(
            message_id="msg_d_01",
            chat_id="c_proj_delivery",
            sender_id="u_pm",
            sender_name="專案經理 陳雅婷",
            timestamp_ms=base_ts + 10000,
            content_type="text",
            text_content="各位同仁好，客戶要求本週五 (11/06) 17:00 前務必交付系統初版，請前端與後端同仁盡快確認進度！",
        )
        self.db.upsert_message(
            message_id="msg_d_02",
            chat_id="c_proj_delivery",
            sender_id="u_be",
            sender_name="後端工程師 林書豪",
            timestamp_ms=base_ts + 20000,
            content_type="text",
            text_content="後端 API 均已部署至測試機，相關文件已上傳至共用資料夾，目前正與前端進行串接驗證。",
        )

        # Valid 1x1 PNG bytes
        valid_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
            b"\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00"
            b"IEND\xaeB`\x82"
        )
        enc_png = encrypt_e2ee_media(valid_png, key_delivery)
        self.db.upsert_message(
            message_id="msg_d_03",
            chat_id="c_proj_delivery",
            sender_id="u_ui",
            sender_name="設計師 張詠欣",
            timestamp_ms=base_ts + 30000,
            content_type="image",
            text_content="交付版本的 UI 成果截圖如下，請大家確認視覺與元件佈局。",
            media_status="archived",
            file_name="delivery_ui_preview.png",
        )
        self.archive_encrypted_bytes(
            message_id="msg_d_03",
            chat_id="c_proj_delivery",
            encrypted_data=enc_png,
            material_b64=key_delivery,
            fallback_filename="delivery_ui_preview.png",
        )

        # Valid PDF bytes
        valid_pdf = (
            b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n"
            b"xref\n0 4\n0000000000 65535 f \n0000000010 00000 n \n0000000060 00000 n \n"
            b"0000000117 00000 n \ntrailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n190\n%%EOF\n"
        )
        enc_pdf = encrypt_e2ee_media(valid_pdf, key_delivery)
        self.db.upsert_message(
            message_id="msg_d_04",
            chat_id="c_proj_delivery",
            sender_id="u_client",
            sender_name="客戶代表 許總監",
            timestamp_ms=base_ts + 40000,
            content_type="file",
            text_content="收到截圖！請記得將正式報價單（含稅 NT$ 180,000）與簽署合約一併附在交付檔案中，謝謝。",
            media_status="archived",
            file_name="正式報價合約_Q4.pdf",
        )
        self.archive_encrypted_bytes(
            message_id="msg_d_04",
            chat_id="c_proj_delivery",
            encrypted_data=enc_pdf,
            material_b64=key_delivery,
            fallback_filename="正式報價合約_Q4.pdf",
        )

        self.db.upsert_message(
            message_id="msg_d_05",
            chat_id="c_proj_delivery",
            sender_id="u_pm",
            sender_name="專案經理 陳雅婷",
            timestamp_ms=base_ts + 50000,
            content_type="text",
            text_content="好的許總監，合約與報價單已經備齊，請技術團隊同仁於今天下班前完成最後驗收測試並回報！",
        )

        # 3. Seed Messages & Media for c_rd_core
        key_rd = generate_key_material()
        # Valid MP4 header container bytes
        valid_mp4 = (
            b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42"
            b"\x00\x00\x00\x08free\x00\x00\x00\x10mdat\x00\x01\x02\x03\x04\x05\x06\x07"
        )
        enc_mp4 = encrypt_e2ee_media(valid_mp4, key_rd)
        self.db.upsert_message(
            message_id="msg_rd_01",
            chat_id="c_rd_core",
            sender_id="u_arch",
            sender_name="架構師 王大為",
            timestamp_ms=base_ts + 60000,
            content_type="video",
            text_content="我們的新版本微服務已經通過高併發壓力測試，完整效能示範錄影在此。",
            media_status="archived",
            file_name="stress_test_demo.mp4",
        )
        self.archive_encrypted_bytes(
            message_id="msg_rd_01",
            chat_id="c_rd_core",
            encrypted_data=enc_mp4,
            material_b64=key_rd,
            fallback_filename="stress_test_demo.mp4",
        )

        # Valid ZIP bytes
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("deploy.sh", "#!/bin/bash\necho 'Deploying microservices...'\n")
            zf.writestr("release_notes.txt", "Version 2.4.0 Release Build\n")
        valid_zip = zip_buf.getvalue()
        enc_zip = encrypt_e2ee_media(valid_zip, key_rd)

        self.db.upsert_message(
            message_id="msg_rd_02",
            chat_id="c_rd_core",
            sender_id="u_qa",
            sender_name="測試經理 鄭惠芬",
            timestamp_ms=base_ts + 70000,
            content_type="text",
            text_content="請問預計何時可以出正式測試報告？另外完整部署壓縮包是否已打包完成？",
        )
        self.db.upsert_message(
            message_id="msg_rd_03",
            chat_id="c_rd_core",
            sender_id="u_arch",
            sender_name="架構師 王大為",
            timestamp_ms=base_ts + 80000,
            content_type="file",
            text_content="打包好的發布包在此，請測試團隊下載驗收。",
            media_status="archived",
            file_name="release_v2.4.0_bundle.zip",
        )
        self.archive_encrypted_bytes(
            message_id="msg_rd_03",
            chat_id="c_rd_core",
            encrypted_data=enc_zip,
            material_b64=key_rd,
            fallback_filename="release_v2.4.0_bundle.zip",
        )
        self.db.upsert_message(
            message_id="msg_rd_04",
            chat_id="c_rd_core",
            sender_id="u_qa",
            sender_name="測試經理 鄭惠芬",
            timestamp_ms=base_ts + 90000,
            content_type="text",
            text_content="收到發布包，馬上進行安裝測試，預計明天中午前反饋測試結果！",
        )

        # 4. Seed Messages for c_vendor_wang
        self.db.upsert_message(
            message_id="msg_w_01",
            chat_id="c_vendor_wang",
            sender_id="u_wang",
            sender_name="王小明",
            timestamp_ms=base_ts + 100000,
            content_type="text",
            text_content="您好！本季度的伺服器零件採購報價已更新，總額為 NT$ 65,000 元，發票將於下週一開立，請問這批零件數量能否在今天下班前確認？",
        )
        self.db.upsert_message(
            message_id="msg_w_02",
            chat_id="c_vendor_wang",
            sender_id="u_me",
            sender_name="我",
            timestamp_ms=base_ts + 110000,
            content_type="text",
            text_content="好的小明，我先與採購部核對數量後馬上回覆您。",
        )
        self.db.upsert_message(
            message_id="msg_w_03",
            chat_id="c_vendor_wang",
            sender_id="u_wang",
            sender_name="王小明",
            timestamp_ms=base_ts + 120000,
            content_type="text",
            text_content="麻煩您了，如果需要調整規格清單請隨時告知，感謝配合！",
        )

        # 5. Seed Messages for c_family_life
        self.db.upsert_message(
            message_id="msg_fam_01",
            chat_id="c_family_life",
            sender_id="u_mom",
            sender_name="媽媽",
            timestamp_ms=base_ts + 130000,
            content_type="text",
            text_content="本月的水電瓦斯費帳單已經寄到囉，總共 3,450 元，請記得這週末前去繳納～",
        )
        self.db.upsert_message(
            message_id="msg_fam_02",
            chat_id="c_family_life",
            sender_id="u_dad",
            sender_name="爸爸",
            timestamp_ms=base_ts + 140000,
            content_type="text",
            text_content="收到，我星期六去超商繳！",
        )
        self.db.upsert_message(
            message_id="msg_fam_03",
            chat_id="c_family_life",
            sender_id="u_sis",
            sender_name="妹妹",
            timestamp_ms=base_ts + 150000,
            content_type="text",
            text_content="週末大家要不要一起吃火鍋慶祝？",
        )

        # 6. Run AI Analysis if analyzer provided
        analyzed_count = 0
        if analyzer:
            for cid in ["c_proj_delivery", "c_rd_core", "c_vendor_wang"]:
                analyzer.analyze_chat(cid)
                analyzed_count += 1

        return {
            "chats_seeded": len(chats),
            "media_seeded": 4,
            "monitored_analyzed": analyzed_count,
        }

    def delete_chat(self, chat_id: str) -> bool:
        """Delete a single chat room from the DB and remove its archived media directory."""
        import shutil

        deleted = self.db.delete_chat(chat_id)
        for folder_name in {chat_id, _sanitize_path_part(chat_id)}:
            if folder_name:
                target = self.media_dir / folder_name
                if target.exists() and target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
        return deleted

    def clear_demo_data(self) -> dict:
        """Delete all demo/test/placeholder chats and their media directories."""
        import shutil

        deleted_ids = self.db.clear_demo_data()
        for cid in [
            "c_proj_delivery",
            "c_rd_core",
            "c_vendor_wang",
            "c_family_life",
            "c_line_edb_sync",
        ]:
            for folder_name in {cid, _sanitize_path_part(cid)}:
                target = self.media_dir / folder_name
                if target.exists() and target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
        return {
            "status": "ok",
            "deleted_chats": deleted_ids,
            "deleted_count": len(deleted_ids),
        }

    def import_line_text_export(
        self,
        chat_name: str,
        text_content: str,
        chat_id: str | None = None,
        analyzer=None,
    ) -> dict:
        """Parse LINE desktop/mobile exported chat text (or general .txt test files) and import into vault DB."""
        cleaned_text = text_content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
        lines = cleaned_text.splitlines()
        detected_name = (chat_name or "").strip()
        if not detected_name:
            for line in lines[:8]:
                m = re.search(
                    r"\[LINE\]\s*(?:Chat history with|與)?\s*([^\r\n]+?)(?:的聊天記錄|的聊天紀錄|的聊天歷史記錄)?$",
                    line.strip(),
                )
                if m and m.group(1).strip():
                    detected_name = m.group(1).strip()
                    break
            if not detected_name:
                detected_name = "匯入聊天室"

        if not chat_id:
            safe_name = _sanitize_path_part(detected_name)
            name_hash = hashlib.sha1(detected_name.encode("utf-8")).hexdigest()[:8]
            chat_id = f"c_imp_{safe_name[:12]}_{name_hash}"

        is_group = any(w in detected_name for w in ["群", "團隊", "專案", "Group", "Team", "Project"])
        self.db.upsert_chat(
            chat_id=chat_id,
            chat_name=detected_name,
            chat_type="group" if is_group else "direct",
            monitored=True,
        )

        current_date = datetime.date.today()
        base_ts = int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1000)

        # Standalone date header: e.g. "2026/10/31（六）", "2026.10.31 星期六", "2026-10-31"
        date_only_pattern = re.compile(
            r"^(\d{4})[/\.\-年](\d{1,2})[/\.\-月](\d{1,2})日?(?:\s*[\(（]?[週周星期A-Za-z一二三四五六日天]+[\)）]?)?\s*$"
        )
        # Tab-separated LINE export: "[optional date] HH:MM\tSender\tMessage"
        msg_tab_pattern = re.compile(
            r"^(?:(\d{4})[/\.\-](\d{1,2})[/\.\-](\d{1,2})\s+)?"
            r"(\d{1,2}:\d{2}(?:\s*[AaPp][Mm])?|(?:上午|下午|午前|午後)\s*\d{1,2}:\d{2})\t([^\t]+)\t(.*)$"
        )
        # Space-separated LINE export: "[optional date] [上午/下午] HH:MM Sender Message"
        msg_space_pattern = re.compile(
            r"^(?:(\d{4})[/\.\-](\d{1,2})[/\.\-](\d{1,2})\s+)?"
            r"((?:(?:上午|下午|午前|午後)\s*)?\d{1,2}:\d{2}(?:\s*[AaPp][Mm])?)\s+(\S+)\s+(.+)$"
        )

        parsed_records: list[dict] = []

        def _parse_time_to_ms(c_date: datetime.date, t_str: str, seq: int) -> int:
            hour = 12
            minute = 0
            is_pm = any(tok in t_str.upper() for tok in ("下午", "午後", "PM"))
            is_am = any(tok in t_str.upper() for tok in ("上午", "午前", "AM"))
            t_clean = re.sub(r"[上午下午午前午後AaPpMm\s]", "", t_str)
            if ":" in t_clean:
                parts = t_clean.split(":")
                if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                    hour = int(parts[0])
                    minute = int(parts[1])
                    if is_pm and hour < 12:
                        hour += 12
                    elif is_am and hour == 12:
                        hour = 0
            try:
                dt = datetime.datetime(
                    c_date.year,
                    c_date.month,
                    c_date.day,
                    max(0, min(23, hour)),
                    max(0, min(59, minute)),
                    tzinfo=datetime.timezone.utc,
                )
                return int(dt.timestamp() * 1000) + (seq % 60) * 1000
            except (ValueError, OverflowError):
                return base_ts + seq * 1000

        def _classify_body(raw_body: str) -> tuple[str, str]:
            b_clean = raw_body.strip()
            if b_clean in ("[照片]", "[Photo]", "[圖片]", "[相片]"):
                return "image", ""
            if b_clean in ("[影片]", "[Video]"):
                return "video", ""
            if b_clean in ("[語音訊息]", "[Voice message]", "[音訊]"):
                return "audio", ""
            if b_clean.startswith("[檔案]") or b_clean.startswith("[File]"):
                return "file", b_clean.replace("[檔案]", "").replace("[File]", "").strip()
            return "text", ""

        for raw_line in lines:
            line_str = raw_line.strip("\r")
            stripped = line_str.strip()
            if not stripped:
                continue
            if stripped.startswith("[LINE]") or stripped.startswith("儲存日期") or stripped.startswith("Saved on"):
                continue

            date_m = date_only_pattern.match(stripped)
            if date_m:
                try:
                    current_date = datetime.date(
                        int(date_m.group(1)),
                        int(date_m.group(2)),
                        int(date_m.group(3)),
                    )
                except ValueError:
                    pass
                continue

            tab_m = msg_tab_pattern.match(line_str)
            if tab_m:
                if tab_m.group(1) and tab_m.group(2) and tab_m.group(3):
                    try:
                        current_date = datetime.date(
                            int(tab_m.group(1)),
                            int(tab_m.group(2)),
                            int(tab_m.group(3)),
                        )
                    except ValueError:
                        pass
                time_part = tab_m.group(4).strip()
                sender = tab_m.group(5).strip()
                body = tab_m.group(6)
                c_type, f_name = _classify_body(body)
                parsed_records.append({
                    "sender": sender,
                    "timestamp_ms": _parse_time_to_ms(current_date, time_part, len(parsed_records)),
                    "content_type": c_type,
                    "text_content": body,
                    "file_name": f_name,
                })
                continue

            space_m = msg_space_pattern.match(line_str)
            if space_m:
                if space_m.group(1) and space_m.group(2) and space_m.group(3):
                    try:
                        current_date = datetime.date(
                            int(space_m.group(1)),
                            int(space_m.group(2)),
                            int(space_m.group(3)),
                        )
                    except ValueError:
                        pass
                time_part = space_m.group(4).strip()
                sender = space_m.group(5).strip()
                body = space_m.group(6)
                c_type, f_name = _classify_body(body)
                parsed_records.append({
                    "sender": sender,
                    "timestamp_ms": _parse_time_to_ms(current_date, time_part, len(parsed_records)),
                    "content_type": c_type,
                    "text_content": body,
                    "file_name": f_name,
                })
                continue

            # Continuation line of a multi-line message (if we already started parsing messages)
            if parsed_records:
                parsed_records[-1]["text_content"] += "\n" + stripped

        # Fallback: if the user selected a plain .txt file without HH:MM headers, import non-empty lines
        if not parsed_records:
            for idx, raw_line in enumerate(lines):
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("[LINE]"):
                    continue
                sender = "匯入紀錄"
                body = stripped
                if ":" in stripped or "：" in stripped:
                    sep = "：" if "：" in stripped else ":"
                    parts = stripped.split(sep, 1)
                    if 1 <= len(parts[0].strip()) <= 20 and parts[1].strip():
                        sender = parts[0].strip()
                        body = parts[1].strip()
                parsed_records.append({
                    "sender": sender,
                    "timestamp_ms": base_ts + idx * 1000,
                    "content_type": "text",
                    "text_content": body,
                    "file_name": "",
                })

        imported_messages = 0
        for idx, rec in enumerate(parsed_records, start=1):
            sender = rec["sender"]
            msg_hash = hashlib.sha1(f"{chat_id}_{idx}_{rec['timestamp_ms']}_{rec['text_content'][:32]}".encode("utf-8")).hexdigest()[:6]
            msg_id = f"msg_imp_{chat_id[-6:]}_{idx:04d}_{msg_hash}"
            sender_id = "u_me" if sender in ("我", "Me") else f"u_{_sanitize_path_part(sender)[:10]}"
            self.db.upsert_message(
                message_id=msg_id,
                chat_id=chat_id,
                sender_id=sender_id,
                sender_name=sender,
                timestamp_ms=rec["timestamp_ms"],
                content_type=rec["content_type"],
                text_content=rec["text_content"],
                file_name=rec["file_name"],
                media_status="none",
            )
            imported_messages += 1

        analyzed = False
        if analyzer and imported_messages > 0:
            analyzer.analyze_chat(chat_id)
            analyzed = True

        return {
            "status": "ok",
            "chat_id": chat_id,
            "chat_name": detected_name,
            "imported_messages": imported_messages,
            "analyzed": analyzed,
        }

    def export_chat_report(self, chat_id: str, fmt: str = "markdown") -> tuple[str, str, str]:
        """Export comprehensive chat and AI analysis report as Markdown or JSON."""
        chat = self.db.get_chat(chat_id)
        if not chat:
            raise ValueError(f"Chat not found: {chat_id}")

        chat_name = chat.get("chat_name") or "未命名聊天室"
        safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", chat_name).strip(" ._") or _sanitize_path_part(chat_id)
        messages = self.db.search_messages(chat_id=chat_id, limit=0)
        insight = self.db.get_latest_insight(chat_id)

        now_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        if fmt.lower() == "json":
            filename = f"line_vault_report_{safe_name}.json"
            mime_type = "application/json"
            data = {
                "chat": chat,
                "exported_at": now_str,
                "message_count": len(messages),
                "insight": insight,
                "messages": messages,
            }
            content = json.dumps(data, ensure_ascii=False, indent=2)
            return filename, mime_type, content

        # Markdown report
        filename = f"line_vault_report_{safe_name}.md"
        mime_type = "text/markdown; charset=utf-8"

        lines = [
            f"# LINE Vault 對話與智能分析報告 - {chat_name}",
            "",
            "> 🛡️ **LINE Vault Windows 本地金庫永久存檔**",
            f"> 匯出時間：`{now_str}` ｜ 聊天室 ID：`{chat_id}` ｜ 對話訊息總數：`{len(messages)}`",
            "",
            "---",
            "",
            "## 1. AI 執行摘要 (Executive Summary)",
            "",
        ]

        if insight:
            urgency_badge = {
                "high": "🔴 緊急 (High)",
                "medium": "🟡 中等 (Medium)",
                "normal": "🟢 正常 (Normal)",
            }.get(insight.get("urgency", "normal"), "🟢 正常")

            lines.extend([
                f"- **綜合研判狀態**：{urgency_badge}",
                f"- **分析引擎**：`{insight.get('engine_used', 'local-smart-rules')}`",
                f"- **分析時間**：`{insight.get('created_at', '')}`",
                "",
                f"> {insight.get('summary', '尚未產生摘要。')}",
                "",
            ])
        else:
            lines.extend([
                "_目前尚無 AI 分析摘要紀錄。可在主控台點擊「AI 智能分析」即時生成。_",
                "",
            ])

        lines.extend([
            "---",
            "",
            "## 2. 待辦事項清單 (Action Items & Check-Off)",
            "",
        ])

        actions = insight.get("action_items", []) if insight else []
        if actions:
            for idx, a in enumerate(actions):
                is_done = bool(a.get("done", False))
                check = "[x]" if is_done else "[ ]"
                title = a.get("title", "")
                assignee = a.get("assignee", "未指派")
                due = a.get("due_hint", "無期限")
                priority = a.get("priority", "normal")
                lines.append(f"- {check} **#{idx+1} {title}**  ")
                lines.append(f"  - 負責人：`{assignee}` ｜ 到期/備註：`{due}` ｜ 優先級：`{priority}`")
            lines.append("")
        else:
            lines.extend(["_本聊天室目前無待執行項目。_", ""])

        lines.extend([
            "---",
            "",
            "## 3. 關鍵流通檔案健康度 (Attachment Health & Local Vault)",
            "",
        ])

        files = insight.get("important_files", []) if insight else []
        if files:
            lines.extend([
                "| 檔名 / 附件名稱 | 類型 | 狀態 | 金庫防過期建議 |",
                "| :--- | :---: | :---: | :--- |",
            ])
            for f in files:
                fname = f.get("file_name", "未知")
                mtype = f.get("media_type", "檔案")
                status = f.get("status", "none")
                advice = f.get("action_advice", "")
                status_icon = "🟢 已金庫保存" if status == "archived" else ("🟡 縮圖快取中" if status == "cached_pending" else "🔴 待下載防過期")
                lines.append(f"| `{fname}` | {mtype} | {status_icon} | {advice} |")
            lines.append("")
        else:
            lines.extend(["_本聊天室對話中無重要流通檔案附件。_", ""])

        lines.extend([
            "---",
            "",
            "## 4. 建議回覆 (Suggested Smart Replies)",
            "",
        ])

        replies = insight.get("suggested_replies", []) if insight else []
        if replies:
            for r in replies:
                lbl = r.get("label", "回覆建議")
                tone = r.get("tone", "專業禮貌")
                txt = r.get("text", "")
                lines.append(f"- **{lbl}** （語氣：_{tone}_）：")
                lines.append(f"  > {txt}")
            lines.append("")
        else:
            lines.extend(["_無建議回覆。_", ""])

        lines.extend([
            "---",
            "",
            "## 5. 最近對話紀錄 (Recent Messages)",
            "",
            "| 時間 | 發送者 | 內容 / 附件 | 收藏 ⭐ |",
            "| :--- | :--- | :--- | :---: |",
        ])

        recent_msgs = messages[-50:] if len(messages) > 50 else messages
        for m in recent_msgs:
            ts = m.get("timestamp_ms", 0)
            try:
                time_display = datetime.datetime.fromtimestamp(ts / 1000, tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")
            except (ValueError, OSError, OverflowError):
                time_display = "-"
            sender = m.get("sender_name") or "未知"
            text = (m.get("text_content") or "").replace("\n", " ").replace("|", "\\|")
            fname = m.get("file_name") or ""
            desc = text if text else (f"[附件: {fname}]" if fname else f"[{m.get('content_type', '檔案')}]")
            starred = "⭐" if m.get("bookmarked") else "-"
            lines.append(f"| {time_display} | {sender} | {desc} | {starred} |")

        lines.append("")
        content = "\n".join(lines)
        return filename, mime_type, content
