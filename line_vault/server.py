"""Zero-dependency HTTP server and REST API for LINE Vault built with ThreadingHTTPServer."""

import contextlib
import http.client
import json
import os
import platform
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from line_vault import (
    APP_AUTHOR,
    APP_NAME,
    APP_VERSION,
    GITHUB_RELEASES_URL,
    GITHUB_REPO,
    GITHUB_REPO_URL,
    get_default_vault_dir,
)
from line_vault.analyzer import ChatAnalyzer
from line_vault.archiver import MediaArchiver
from line_vault.cloud_mirror import preview_cloud_mirror, sync_cloud_mirror
from line_vault.db import VaultDB
from line_vault.gemini_extractor import build_extraction_preview, extract_media_fields
from line_vault.line_desktop_actor import BuiltinLineDesktopActor, LineDesktopError
from line_vault.transcriber import (
    ensure_whisper_model,
    get_whisper_status,
    transcribe_voice_media,
)

# ---------------------------------------------------------------------------
# Self-update download guard (CodeQL py/full-ssrf)
#
# `POST /api/download-update` makes this process fetch a URL that the client chose, so the URL
# is validated against a fixed shape instead of a string prefix: https, host exactly github.com,
# and a release asset of this project (GITHUB_REPO). Redirects are only followed to GitHub's own
# download hosts over https, and the body is size-bounded.
# ---------------------------------------------------------------------------
UPDATE_DOWNLOAD_HOST = "github.com"
UPDATE_REDIRECT_HOSTS = frozenset({
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
})
MAX_UPDATE_DOWNLOAD_BYTES = 512 * 1024 * 1024
_UPDATE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_UPDATE_ASSET_SUFFIXES = (".exe", ".zip")


def _has_unsafe_url_chars(value: str) -> bool:
    """Whitespace, control characters and backslashes are never part of a URL we accept."""
    return any(ord(ch) <= 0x20 or ord(ch) == 0x7F or ch == "\\" for ch in value)


def resolve_update_download_url(user_url: str | None, asset_name: str) -> str | None:
    """Return a safe release-asset URL for ``user_url``, or ``None`` if it is not one.

    An empty ``user_url`` selects the latest release asset ``asset_name``. A non-empty value must
    be ``https://github.com/<GITHUB_REPO>/releases/latest/download/<asset>`` or
    ``https://github.com/<GITHUB_REPO>/releases/download/<tag>/<asset>`` with no userinfo, port,
    query, fragment, whitespace or backslash. The returned URL is rebuilt from the project
    constants plus the two validated path segments, never echoed from the input.
    """
    repo_prefix = f"https://{UPDATE_DOWNLOAD_HOST}/{GITHUB_REPO}/releases"
    if not user_url:
        return f"{repo_prefix}/latest/download/{asset_name}"
    if not isinstance(user_url, str) or _has_unsafe_url_chars(user_url):
        return None
    try:
        parts = urllib.parse.urlsplit(user_url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc != UPDATE_DOWNLOAD_HOST or port is not None:
        return None
    if parts.query or parts.fragment:
        return None
    segments = parts.path.split("/")
    expected_head = ["", *GITHUB_REPO.split("/"), "releases"]
    if segments[: len(expected_head)] != expected_head:
        return None
    tail = segments[len(expected_head):]
    if len(tail) != 3:
        return None
    if tail[0] == "latest" and tail[1] == "download":
        tag: str | None = None
    elif tail[0] == "download":
        tag = tail[1]
    else:
        return None
    asset = tail[2]
    if tag is not None and not _UPDATE_SEGMENT_RE.match(tag):
        return None
    if not _UPDATE_SEGMENT_RE.match(asset) or not asset.lower().endswith(_UPDATE_ASSET_SUFFIXES):
        return None
    if tag is None:
        return f"{repo_prefix}/latest/download/{asset}"
    return f"{repo_prefix}/download/{tag}/{asset}"


def _is_allowed_update_redirect(target: str) -> bool:
    """True only for https URLs on GitHub's download hosts (no userinfo, default port)."""
    if _has_unsafe_url_chars(target):
        return False
    try:
        parts = urllib.parse.urlsplit(target)
        port = parts.port
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc in UPDATE_REDIRECT_HOSTS and port is None


class UpdateRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to GitHub download hosts over https; refuse everything else."""

    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_allowed_update_redirect(newurl):
            raise urllib.error.HTTPError(
                req.full_url, code, "redirect to a non-GitHub target blocked", headers, fp
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def build_update_opener() -> urllib.request.OpenerDirector:
    """URL opener whose redirect handling is restricted by :class:`UpdateRedirectHandler`."""
    return urllib.request.build_opener(UpdateRedirectHandler())


def fetch_update_asset(
    url: str,
    *,
    opener: urllib.request.OpenerDirector | None = None,
    max_bytes: int = MAX_UPDATE_DOWNLOAD_BYTES,
    timeout: float = 60,
) -> bytes:
    """Download a release asset, re-validating ``url`` and bounding the body to ``max_bytes``.

    Raises ``ValueError`` for a URL that is not one of this project's release assets or a body
    larger than ``max_bytes``; network failures propagate as ``URLError``/``OSError``.
    """
    safe_url = resolve_update_download_url(url, "") if url else None
    if safe_url is None or not url:
        raise ValueError("update URL is not a release asset of this project")
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": f"LINE-Vault/{APP_VERSION}",
            "Accept": "application/octet-stream, */*",
        },
    )
    active_opener = opener if opener is not None else build_update_opener()
    with active_opener.open(req, timeout=timeout) as resp:
        declared = resp.headers.get("Content-Length") if resp.headers is not None else None
        if declared is not None and declared.isdigit() and int(declared) > max_bytes:
            raise ValueError("update asset exceeds the size limit")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("update asset exceeds the size limit")
            chunks.append(chunk)
    return b"".join(chunks)


def _parse_semver(ver_str: str) -> tuple[int, int, int]:
    """Parse semantic version string like 'v1.0.0' into a comparable (major, minor, patch) tuple."""
    cleaned = str(ver_str or "").strip().lstrip("vV")
    parts = re.findall(r"\d+", cleaned)
    nums = [int(p) for p in parts[:3]]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


class VaultAutoUpdater:
    """Background daemon thread for startup incremental sync and periodic LINE archiving."""

    def __init__(
        self,
        db: VaultDB,
        archiver: MediaArchiver,
        analyzer: ChatAnalyzer,
        *,
        reader_factory=None,
    ):
        self.db = db
        self.archiver = archiver
        self.analyzer = analyzer
        self._reader_factory = reader_factory
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._status_lock = threading.Lock()
        self._startup_sync_status: dict[str, object] = {
            "state": "idle",
            "incremental": True,
            "since_ms": 0,
            "chats_synced": 0,
            "messages_synced": 0,
            "media_archived": 0,
            "finished_at": "",
            "error": "",
        }

    def get_startup_sync_status(self) -> dict[str, object]:
        """Return a thread-safe snapshot of the startup incremental sync state."""
        with self._status_lock:
            return dict(self._startup_sync_status)

    def _set_startup_status(self, **patch: object) -> None:
        with self._status_lock:
            self._startup_sync_status.update(patch)

    def start(self) -> None:
        """Start the background daemon updater thread."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="VaultAutoUpdater")
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """Signal the updater thread to stop and wait for termination."""
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _make_reader(self):
        if self._reader_factory is not None:
            return self._reader_factory()
        from line_vault.line_reader import BuiltinLineReader

        return BuiltinLineReader()

    def _run_startup_sync(self) -> None:
        """Run one immediate incremental sync on application launch when enabled."""
        import datetime

        settings = self.db.get_settings()
        if not settings.get("auto_sync_on_startup", True):
            self._set_startup_status(
                state="skipped",
                finished_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                error="",
            )
            return

        self._set_startup_status(
            state="running",
            incremental=True,
            chats_synced=0,
            messages_synced=0,
            media_archived=0,
            finished_at="",
            error="",
        )
        try:
            reader = self._make_reader()
            res = reader.run_native_sync(
                self.archiver,
                days=0,
                analyzer=self.analyzer,
                incremental=True,
            )
            self._set_startup_status(
                state="done",
                incremental=bool(res.get("incremental", True)),
                since_ms=int(res.get("since_ms", 0)),
                chats_synced=int(res.get("chats_synced", 0)),
                messages_synced=int(res.get("messages_synced", 0)),
                media_archived=int(res.get("media_archived", 0)),
                finished_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                error="",
            )
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            self._set_startup_status(
                state="error",
                finished_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                error=str(exc),
            )

    def _run(self) -> None:
        """Startup incremental sync followed by periodic auto-sync loop."""
        if not self._stop_event.is_set():
            self._run_startup_sync()

        while not self._stop_event.is_set():
            settings = self.db.get_settings()
            if not settings.get("auto_update_enabled", True):
                if self._stop_event.wait(timeout=2.0):
                    break
                continue

            interval_min = max(1, int(settings.get("auto_update_interval_minutes", 5)))
            interval_sec = interval_min * 60

            if self._stop_event.wait(timeout=interval_sec):
                break

            try:
                import datetime

                reader = self._make_reader()
                # Incremental sync already re-analyzes only the chats that received new messages.
                res = reader.run_native_sync(
                    self.archiver,
                    days=0,
                    analyzer=self.analyzer,
                    incremental=True,
                )
                prev_raw = self.get_startup_sync_status().get("sync_seq")
                prev_seq = int(prev_raw) if isinstance(prev_raw, (int, float, str)) else 0
                if int(res.get("messages_synced", 0)) > 0 or int(res.get("chats_synced", 0)) > 0 or int(res.get("media_archived", 0)) > 0:
                    self._set_startup_status(
                        sync_seq=prev_seq + 1,
                        chats_synced=int(res.get("chats_synced", 0)),
                        messages_synced=int(res.get("messages_synced", 0)),
                        media_archived=int(res.get("media_archived", 0)),
                        finished_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    )
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                continue


# Failures an analysis or text import can legitimately hit: bad input (ValueError), database
# trouble (sqlite3.Error) and file I/O (OSError). Anything else is a program defect and is
# allowed to surface instead of being reported as an ordinary 500.
EXPECTED_ANALYSIS_ERRORS = (ValueError, sqlite3.Error, OSError)


def _safe_obs_progress() -> dict:
    from line_vault.obs_downloader import get_obs_batch_progress

    return get_obs_batch_progress()


class VaultRequestHandler(BaseHTTPRequestHandler):
    """Request handler implementing static asset serving and REST API endpoints."""

    server_vault_dir: Path
    allowed_scan_root: Path
    db: VaultDB
    archiver: MediaArchiver
    analyzer: ChatAnalyzer
    desktop_actor: BuiltinLineDesktopActor
    static_dir: Path

    def log_message(self, format_str: str, *args) -> None:
        """Suppress standard logging in tests/quiet mode."""
        pass

    def _resolve_safe_scan_dir(self, user_dir: str | None) -> str | None:
        """Resolve and validate custom LINE scan directory against path injection."""
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        default_line_root = os.path.normpath(os.path.join(local_appdata, "LINE")) if local_appdata else ""
        default_line_dir = os.path.normpath(os.path.join(default_line_root, "Data")) if default_line_root else ""

        if not user_dir or not isinstance(user_dir, str) or not user_dir.strip():
            return default_line_dir if (default_line_dir and os.path.isdir(default_line_dir)) else None

        user_dir_str = user_dir.strip()
        if user_dir_str in (
            default_line_dir,
            default_line_root,
            "%LOCALAPPDATA%\\LINE\\Data",
            "%LOCALAPPDATA%\\LINE",
        ):
            return default_line_dir if (default_line_dir and os.path.isdir(default_line_dir)) else None

        # Disallow traversal and control characters
        if ".." in user_dir_str or any(c in user_dir_str for c in "\x00\r\n\t"):
            return None

        base_path = os.path.normpath(str(self.allowed_scan_root))
        if user_dir_str.startswith(base_path):
            rel_part = os.path.relpath(user_dir_str, base_path)
        else:
            rel_part = user_dir_str

        # Standard CodeQL sanitized path pattern: os.path.normpath(os.path.join(base_path, rel_part))
        fullpath = os.path.normpath(os.path.join(base_path, rel_part))
        if not fullpath.startswith(base_path):
            return None

        if not os.path.isdir(fullpath):
            return None
        return fullpath

    def _allowed_hosts(self) -> set[str]:
        port = self.server.server_address[1]
        return {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    def _guard_request(self) -> bool:
        """Refuse requests whose Host or Origin is not this loopback server itself.

        A foreign Origin means a web page in the user's browser is calling us (CSRF / cross-site
        reads); a foreign Host means DNS rebinding. Requests without an Origin header (address
        bar, curl, MCP clients) are unaffected. Returns False after sending a 403.
        """
        hosts = self._allowed_hosts()
        host = (self.headers.get("Host") or "").strip().lower()
        origin = self.headers.get("Origin")
        if host not in hosts or (origin is not None and origin.strip().lower() not in {f"http://{h}" for h in hosts}):
            self._send_error("Forbidden: request is not from this local server", status=403)
            return False
        return True

    def _send_cors_headers(self) -> None:
        # The header value is always a constant from the allow-list, never the request's own
        # bytes (so no CR/LF or odd casing can reach the response); no wildcard grant.
        origin = self.headers.get("Origin")
        if origin is not None:
            wanted = origin.strip().lower()
            for allowed in sorted(f"http://{h}" for h in self._allowed_hosts()):
                if wanted == allowed:
                    self.send_header("Access-Control-Allow-Origin", allowed)
                    self.send_header("Vary", "Origin")
                    break
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

    def do_OPTIONS(self) -> None:
        if not self._guard_request():
            return
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def _send_json(self, data: object, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, message: str, status: int = 400) -> None:
        self._send_json({"error": message, "status": status}, status=status)

    def _read_json_body(self) -> dict:
        content_length = int(self.headers.get("Content-Length", 0))
        if content_length <= 0:
            return {}
        body = self.rfile.read(content_length)
        try:
            return json.loads(body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def do_GET(self) -> None:
        if not self._guard_request():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        # 1. Static Web UI files
        if path in ("/", "/index.html"):
            return self._serve_static_file("index.html", "text/html; charset=utf-8")
        if path in ("/styles.css", "/static/styles.css"):
            return self._serve_static_file("styles.css", "text/css; charset=utf-8")
        if path in ("/app.js", "/static/app.js"):
            return self._serve_static_file("app.js", "application/javascript; charset=utf-8")
        if path in ("/lightbox.js", "/static/lightbox.js"):
            return self._serve_static_file("lightbox.js", "application/javascript; charset=utf-8")
        if path in ("/settings_tabs.js", "/static/settings_tabs.js"):
            return self._serve_static_file("settings_tabs.js", "application/javascript; charset=utf-8")
        if path in ("/ai_assistant.js", "/static/ai_assistant.js"):
            return self._serve_static_file("ai_assistant.js", "application/javascript; charset=utf-8")

        # 2. API Endpoints
        if path == "/api/status":
            stats = self.db.get_dashboard_stats()
            pub_settings = self.db.get_public_settings()
            local_appdata = os.environ.get("LOCALAPPDATA", "")
            line_path = Path(local_appdata) / "LINE" if local_appdata else None
            line_detected = bool(line_path and line_path.exists())

            updater = getattr(self.server, "auto_updater", None)
            startup_sync = updater.get_startup_sync_status() if updater is not None else {"state": "idle"}

            return self._send_json({
                "status": "online",
                "version": APP_VERSION,
                "app_name": APP_NAME,
                "author": APP_AUTHOR,
                "github_repo": GITHUB_REPO,
                "github_url": GITHUB_REPO_URL,
                "releases_url": GITHUB_RELEASES_URL,
                "stats": stats,
                "vault_dir": str(self.server_vault_dir),
                "line_detected": line_detected,
                "line_path": str(line_path) if line_detected else "",
                "fts5_enabled": self.db.has_fts5,
                "platform": platform.platform(),
                "has_gemini_api_key": bool(pub_settings.get("has_gemini_api_key")),
                "cloud_mirror_enabled": bool(pub_settings.get("cloud_mirror_enabled")),
                "llm_mode": str(pub_settings.get("llm_mode") or "local_rules"),
                "llm_endpoint_is_local": bool(pub_settings.get("llm_endpoint_is_local", True)),
                "auto_sync_on_startup": bool(pub_settings.get("auto_sync_on_startup", True)),
                "last_sync_at": str(pub_settings.get("last_sync_at") or ""),
                "last_sync_timestamp_ms": int(pub_settings.get("last_sync_timestamp_ms") or 0),
                "startup_sync": startup_sync,
                "line_desktop": self.desktop_actor.get_status(),
                "obs_progress": _safe_obs_progress(),
            })

        if path == "/api/line-desktop/status":
            return self._send_json(self.desktop_actor.get_status())

        if path == "/api/ai/providers":
            from line_vault.ai_providers import list_ai_providers

            return self._send_json(list_ai_providers(self.server_vault_dir, self.db.get_settings()))

        if path == "/api/ai/oauth/openrouter/start":
            from line_vault.ai_providers import start_openrouter_oauth

            host_hdr = str(self.headers.get("Host") or "127.0.0.1:8765").strip()
            return self._send_json(start_openrouter_oauth(f"http://{host_hdr}"))

        if path == "/api/ai/oauth/openrouter/callback":
            import html as _html

            from line_vault.ai_providers import exchange_openrouter_oauth_code

            code = query.get("code", [""])[0]
            state = query.get("state", [""])[0]
            res = exchange_openrouter_oauth_code(self.server_vault_dir, code, state)
            ok = bool(res.get("success"))
            title = "OpenRouter OAuth 授權成功" if ok else "OpenRouter OAuth 授權失敗"
            msg = _html.escape(
                "已完成授權並以 Windows DPAPI 加密保存，您可以關閉此視窗回到 LINE Vault。"
                if ok
                else str(res.get("error") or "授權失敗")
            )
            html_page = (
                "<!doctype html><html lang='zh-Hant'><head><meta charset='utf-8'>"
                f"<title>{title}</title>"
                "<style>body{font-family:system-ui,sans-serif;background:#0d1117;color:#e6edf3;"
                "display:flex;align-items:center;justify-content:center;height:100vh;margin:0;}"
                ".card{background:#161b22;border:1px solid #30363d;border-radius:12px;padding:28px 32px;max-width:440px;text-align:center;}"
                "h2{margin-top:0;}</style></head><body><div class='card'>"
                f"<h2>{'✅ ' if ok else '⚠️ '}{title}</h2><p>{msg}</p>"
                "<script>try{if(window.opener){window.opener.postMessage({type:'lv_oauth_done',provider:'openrouter',ok:"
                + ("true" if ok else "false")
                + "}, '*');}}catch(e){}</script></div></body></html>"
            ).encode("utf-8")
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_page)))
            self.end_headers()
            self.wfile.write(html_page)
            return

        if path == "/api/settings":
            return self._send_json(self.db.get_public_settings())

        if path == "/api/whisper/status":
            pub_settings = self.db.get_public_settings()
            selected_model = str(pub_settings.get("whisper_model_name") or "base")
            return self._send_json(get_whisper_status(self.server_vault_dir, selected_model=selected_model))

        if path.startswith("/api/media/transcript/"):
            media_id = urllib.parse.unquote(path[len("/api/media/transcript/"):])
            transcript = self.db.get_audio_transcript(media_id)
            if not transcript:
                return self._send_error("Transcript not found", status=404)
            return self._send_json(transcript)

        if path.startswith("/api/media/extraction/"):
            media_id = urllib.parse.unquote(path[len("/api/media/extraction/"):])
            extraction = self.db.get_media_extraction(media_id)
            if not extraction:
                return self._send_error("Extraction not found", status=404)
            return self._send_json(extraction)

        if path == "/api/about":
            return self._send_json({
                "app_name": APP_NAME,
                "version": APP_VERSION,
                "author": APP_AUTHOR,
                "license": "MIT License",
                "github_repo": GITHUB_REPO,
                "github_url": GITHUB_REPO_URL,
                "github_repo_url": GITHUB_REPO_URL,
                "releases_url": GITHUB_RELEASES_URL,
                "github_releases_url": GITHUB_RELEASES_URL,
                "download_exe_url": f"{GITHUB_RELEASES_URL}/latest/download/LINE-Vault-win64.exe",
                "platform": platform.platform(),
                "vault_dir": str(self.server_vault_dir),
            })

        if path == "/api/check-update":
            api_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
            default_exe_url = f"{GITHUB_RELEASES_URL}/latest/download/LINE-Vault-win64.exe"
            default_zip_url = f"{GITHUB_RELEASES_URL}/latest/download/LINE-Vault-v{APP_VERSION}-win64.zip"
            try:
                req = urllib.request.Request(
                    api_url,
                    headers={
                        "Accept": "application/vnd.github+json",
                        "User-Agent": f"LINE-Vault/{APP_VERSION}",
                    },
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    rel_data = json.loads(resp.read().decode("utf-8"))
                if not isinstance(rel_data, dict):
                    raise ValueError("unexpected release payload")
                tag_name = str(rel_data.get("tag_name") or f"v{APP_VERSION}")
                latest_ver = tag_name.lstrip("vV") or APP_VERSION
                has_update = _parse_semver(latest_ver) > _parse_semver(APP_VERSION)
                html_url = str(rel_data.get("html_url") or GITHUB_RELEASES_URL)
                published_at = str(rel_data.get("published_at") or "")
                body_notes = str(rel_data.get("body") or "")
                exe_url = default_exe_url
                zip_url = default_zip_url
                for asset in rel_data.get("assets") or []:
                    if not isinstance(asset, dict):
                        continue
                    aname = str(asset.get("name") or "")
                    burl = str(asset.get("browser_download_url") or "")
                    if burl and aname.lower().endswith(".exe"):
                        exe_url = burl
                    elif burl and aname.lower().endswith(".zip"):
                        zip_url = burl
                return self._send_json({
                    "status": "ok",
                    "current_version": APP_VERSION,
                    "latest_version": latest_ver,
                    "tag_name": tag_name,
                    "has_update": has_update,
                    "release_url": html_url,
                    "download_exe_url": exe_url,
                    "download_zip_url": zip_url,
                    "published_at": published_at,
                    "release_notes": body_notes[:1000],
                })
            except (OSError, ValueError, http.client.HTTPException) as exc:
                return self._send_json({
                    "status": "offline",
                    "current_version": APP_VERSION,
                    "latest_version": APP_VERSION,
                    "tag_name": f"v{APP_VERSION}",
                    "has_update": False,
                    "release_url": GITHUB_RELEASES_URL,
                    "download_exe_url": default_exe_url,
                    "download_zip_url": default_zip_url,
                    "published_at": "",
                    "message": f"無法連線至 GitHub API ({exc})，可直接開啟 Releases 網頁檢視。",
                })

        if path == "/api/chats":
            only_mon = query.get("monitored", [""])[0] in ("1", "true")
            c_type = query.get("chat_type", [None])[0]
            q_text = query.get("q", [None])[0]
            chats = self.db.list_chats(only_monitored=only_mon, chat_type=c_type, query=q_text)
            return self._send_json(chats)

        if path == "/api/messages":
            chat_id = query.get("chat_id", [None])[0]
            q_text = query.get("q", [""])[0]
            c_type = query.get("content_type", [None])[0]
            d_from = query.get("date_from", [None])[0]
            d_to = query.get("date_to", [None])[0]
            only_bm = query.get("bookmarked", ["0"])[0] in ("1", "true")
            limit_str = query.get("limit", ["0"])[0]
            try:
                limit = int(limit_str)
            except ValueError:
                limit = 0

            if query.get("paged", ["0"])[0] == "1":
                before = None
                before_id = query.get("before_id", [None])[0]
                if before_id is not None:
                    try:
                        before = (int(query.get("before_ts", [""])[0]), before_id)
                    except ValueError:
                        return self._send_error("Invalid before_ts", status=400)
                return self._send_json(
                    self.db.page_messages(
                        query=q_text,
                        chat_id=chat_id,
                        content_type=c_type,
                        date_from=d_from,
                        date_to=d_to,
                        only_bookmarked=only_bm,
                        limit=min(limit, 1000) if limit > 0 else 200,
                        before=before,
                        include_id=query.get("include_id", [None])[0],
                    )
                )

            msgs = self.db.search_messages(
                query=q_text,
                chat_id=chat_id,
                content_type=c_type,
                date_from=d_from,
                date_to=d_to,
                only_bookmarked=only_bm,
                limit=limit,
            )
            return self._send_json(msgs)

        if path == "/api/media":
            chat_id = query.get("chat_id", [None])[0]
            m_type = query.get("media_type", [None])[0]
            q_text = query.get("q", [None])[0]
            limit_str = query.get("limit", ["0"])[0]
            try:
                limit = int(limit_str)
            except ValueError:
                limit = 0

            media_list = self.db.list_media(
                chat_id=chat_id,
                media_type=m_type,
                query=q_text,
                limit=limit,
            )
            return self._send_json(media_list)

        # GET /api/media/file/<media_id>
        if path.startswith("/api/media/file/"):
            media_id = path[len("/api/media/file/"):]
            return self._serve_media_file(media_id)

        # GET /api/insights/<chat_id>
        if path.startswith("/api/insights/"):
            chat_id = path[len("/api/insights/"):]
            insight = self.db.get_latest_insight(chat_id)
            if not insight:
                return self._send_error("No insight found for chat", status=404)
            return self._send_json(insight)

        # GET /api/export/<chat_id>
        if path.startswith("/api/export/"):
            chat_id = path[len("/api/export/"):]
            fmt = query.get("fmt", ["markdown"])[0]
            try:
                filename, mime_type, content = self.archiver.export_chat_report(chat_id, fmt=fmt)
                body = content.encode("utf-8")
                safe_ascii_name = re.sub(r"[^A-Za-z0-9_.\-]", "_", filename)
                safe_utf8_name = urllib.parse.quote(filename)
                self.send_response(200)
                self._send_cors_headers()
                self.send_header("Content-Type", mime_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{safe_ascii_name}"; filename*=UTF-8\'\'{safe_utf8_name}',
                )
                self.end_headers()
                self.wfile.write(body)
                return
            except ValueError as ve:
                return self._send_error(str(ve), status=404)
            except (KeyError, OSError) as exc:
                return self._send_error(str(exc), status=500)

        return self._send_error("Not Found", status=404)

    def do_DELETE(self) -> None:
        if not self._guard_request():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # DELETE /api/chats/<chat_id>
        delete_match = re.match(r"^/api/chats/([^/]+)$", path)
        if delete_match:
            chat_id = urllib.parse.unquote(delete_match.group(1))
            removed = self.archiver.delete_chat(chat_id)
            if not removed:
                return self._send_error("Chat not found", status=404)
            stats = self.db.get_dashboard_stats()
            return self._send_json({"success": True, "deleted_chat_id": chat_id, "stats": stats})

        return self._send_error("Not Found", status=404)

    def do_POST(self) -> None:
        if not self._guard_request():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # POST /api/settings
        if path == "/api/settings":
            body = self._read_json_body()
            self.db.update_settings(body)
            return self._send_json(self.db.get_public_settings())

        # POST /api/cloud-mirror/preview
        if path == "/api/cloud-mirror/preview":
            body = self._read_json_body()
            chat_id = str(body.get("chat_id") or "").strip() or None
            try:
                preview = preview_cloud_mirror(self.db, chat_id=chat_id)
                return self._send_json(preview)
            except ValueError as ve:
                return self._send_error(str(ve), status=404)

        # POST /api/cloud-mirror/sync
        if path == "/api/cloud-mirror/sync":
            body = self._read_json_body()
            chat_id = str(body.get("chat_id") or "").strip() or None
            try:
                res = sync_cloud_mirror(self.db, chat_id=chat_id)
                return self._send_json(res)
            except PermissionError as pe:
                return self._send_error(str(pe), status=403)
            except ValueError as ve:
                return self._send_error(str(ve), status=400)
            except ConnectionError as ce:
                return self._send_error(str(ce), status=502)

        # POST /api/whisper/download-model
        if path == "/api/whisper/download-model":
            body = self._read_json_body()
            model_name = str(body.get("model_name") or self.db.get_settings().get("whisper_model_name") or "base").strip()
            try:
                dest = ensure_whisper_model(self.server_vault_dir, model_name=model_name)
                return self._send_json({
                    "success": True,
                    "model_name": model_name,
                    "model_path": str(dest),
                    "whisper_status": get_whisper_status(self.server_vault_dir, selected_model=model_name),
                })
            except ValueError as ve:
                return self._send_error(str(ve), status=400)
            except ConnectionError as ce:
                return self._send_error(str(ce), status=502)

        # POST /api/whisper/transcribe/<media_id>
        whisper_match = re.match(r"^/api/whisper/transcribe/([^/]+)$", path)
        if whisper_match:
            media_id = urllib.parse.unquote(whisper_match.group(1))
            body = self._read_json_body()
            force = bool(body.get("force", False))
            try:
                result = transcribe_voice_media(
                    self.db,
                    self.server_vault_dir,
                    media_id,
                    force=force,
                )
                return self._send_json(result)
            except LookupError as le:
                return self._send_error(str(le), status=404)
            except PermissionError as pe:
                return self._send_error(str(pe), status=403)
            except FileNotFoundError as fnf:
                return self._send_error(str(fnf), status=404)
            except ValueError as ve:
                return self._send_error(str(ve), status=400)
            except ConnectionError as ce:
                return self._send_error(str(ce), status=502)
            except RuntimeError as re_err:
                return self._send_error(str(re_err), status=500)

        # POST /api/media/<media_id>/extract-preview
        ext_prev_match = re.match(r"^/api/media/([^/]+)/extract-preview$", path)
        if ext_prev_match:
            media_id = urllib.parse.unquote(ext_prev_match.group(1))
            body = self._read_json_body()
            user_note = str(body.get("user_note") or "")
            try:
                preview = build_extraction_preview(
                    self.db,
                    self.server_vault_dir,
                    media_id,
                    user_note=user_note,
                )
                return self._send_json(preview)
            except PermissionError as pe:
                return self._send_error(str(pe), status=403)
            except LookupError as le:
                return self._send_error(str(le), status=404)
            except FileNotFoundError as fnf:
                return self._send_error(str(fnf), status=404)
            except ValueError as ve:
                return self._send_error(str(ve), status=400)

        # POST /api/media/<media_id>/extract-fields
        ext_fields_match = re.match(r"^/api/media/([^/]+)/extract-fields$", path)
        if ext_fields_match:
            media_id = urllib.parse.unquote(ext_fields_match.group(1))
            body = self._read_json_body()
            confirmed = bool(body.get("confirmed", False))
            user_note = str(body.get("user_note") or "")
            lang = str(body.get("lang") or "zh-TW")
            try:
                result = extract_media_fields(
                    self.db,
                    self.server_vault_dir,
                    media_id,
                    confirmed=confirmed,
                    user_note=user_note,
                    lang=lang,
                )
                return self._send_json(result)
            except PermissionError as pe:
                return self._send_error(str(pe), status=403)
            except LookupError as le:
                return self._send_error(str(le), status=404)
            except FileNotFoundError as fnf:
                return self._send_error(str(fnf), status=404)
            except ValueError as ve:
                return self._send_error(str(ve), status=400)
            except ConnectionError as ce:
                return self._send_error(str(ce), status=502)

        # POST /api/settings/migrate-layout
        if path == "/api/settings/migrate-layout":
            res = self.archiver.migrate_media_subfolder_layout()
            return self._send_json({"success": True, "migration": res})

        # POST /api/pick-folder
        if path == "/api/pick-folder":
            body = self._read_json_body()
            mock_path = str(body.get("mock_path") or "").strip()
            selected_path = mock_path
            if not selected_path and os.environ.get("PYTEST_CURRENT_TEST"):
                selected_path = str(self.server_vault_dir)
            elif not selected_path and sys.platform == "win32":
                try:
                    # Pure hardcoded STA WinForms script with a TopMost owner so the dialog never hides behind --app
                    ps_script = (
                        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                        "Add-Type -AssemblyName System.Windows.Forms; "
                        "[System.Windows.Forms.Application]::EnableVisualStyles(); "
                        "$owner = New-Object System.Windows.Forms.Form; "
                        "$owner.TopMost = $true; "
                        "$owner.StartPosition = 'CenterScreen'; "
                        "$owner.Width = 1; $owner.Height = 1; $owner.ShowInTaskbar = $false; $owner.Opacity = 0; "
                        "$owner.Show(); $owner.Activate(); "
                        "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
                        "$f.Description = '請選擇資料夾'; "
                        "$f.ShowNewFolderButton = $true; "
                        "try { "
                        "  if ($f.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { "
                        "    Write-Output $f.SelectedPath "
                        "  } "
                        "} finally { $owner.Close(); $owner.Dispose() }"
                    )
                    proc = subprocess.run(
                        ["powershell", "-NoProfile", "-Sta", "-NonInteractive", "-Command", ps_script],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        timeout=120,
                        check=False,
                    )
                    out = proc.stdout.strip()
                    if out and os.path.isabs(out) and os.path.isdir(out):
                        selected_path = out
                except (subprocess.SubprocessError, OSError):
                    selected_path = ""
            return self._send_json({"status": "ok", "selected_path": selected_path})

        # POST /api/chats/<chat_id>/delete
        del_match = re.match(r"^/api/chats/([^/]+)/delete$", path)
        if del_match:
            chat_id = urllib.parse.unquote(del_match.group(1))
            removed = self.archiver.delete_chat(chat_id)
            if not removed:
                return self._send_error("Chat not found", status=404)
            stats = self.db.get_dashboard_stats()
            return self._send_json({"success": True, "deleted_chat_id": chat_id, "stats": stats})

        # POST /api/chats/<chat_id>/monitor
        monitor_match = re.match(r"^/api/chats/([^/]+)/monitor$", path)
        if monitor_match:
            chat_id = urllib.parse.unquote(monitor_match.group(1))
            body = self._read_json_body()
            monitored = bool(body.get("monitored", True))
            auto_backup = bool(body.get("auto_backup_media", True))
            auto_analyze = bool(body.get("auto_analyze", True))

            updated = self.db.set_chat_monitoring(
                chat_id=chat_id,
                monitored=monitored,
                auto_backup_media=auto_backup,
                auto_analyze=auto_analyze,
            )
            if not updated:
                return self._send_error("Chat not found", status=404)

            # Auto analyze if monitoring enabled
            if monitored and auto_analyze:
                try:
                    self.analyzer.analyze_chat(chat_id)
                except EXPECTED_ANALYSIS_ERRORS as exc:
                    updated["analysis_error"] = str(exc)

            return self._send_json(updated)

        # POST /api/messages/<message_id>/bookmark
        bm_match = re.match(r"^/api/messages/([^/]+)/bookmark$", path)
        if bm_match:
            message_id = bm_match.group(1)
            body = self._read_json_body()
            target_val = body.get("bookmarked")
            updated = self.db.toggle_message_bookmark(message_id, bookmarked=target_val)
            if not updated:
                return self._send_error("Message not found", status=404)
            return self._send_json(updated)

        # POST /api/insights/<chat_id>/action-status
        action_match = re.match(r"^/api/insights/([^/]+)/action-status$", path)
        if action_match:
            chat_id = action_match.group(1)
            body = self._read_json_body()
            if "action_index" not in body:
                return self._send_error("Missing action_index", status=400)
            try:
                action_idx = int(body["action_index"])
            except ValueError:
                return self._send_error("Invalid action_index", status=400)
            done = bool(body.get("done", True))
            updated = self.db.update_action_item_status(chat_id, action_idx, done=done)
            if not updated:
                return self._send_error("Insight or action item not found", status=404)
            return self._send_json(updated)

        # POST /api/import-text
        if path == "/api/import-text":
            body = self._read_json_body()
            chat_name = body.get("chat_name", "")
            text_content = body.get("text_content", "")
            chat_id = body.get("chat_id")
            auto_analyze = bool(body.get("auto_analyze", True))
            if not text_content.strip():
                return self._send_error("Empty text_content", status=400)
            try:
                res = self.archiver.import_line_text_export(
                    chat_name=chat_name,
                    text_content=text_content,
                    chat_id=chat_id,
                    analyzer=self.analyzer if auto_analyze else None,
                )
                stats = self.db.get_dashboard_stats()
                return self._send_json({"success": True, "import_result": res, "stats": stats})
            except EXPECTED_ANALYSIS_ERRORS as exc:
                return self._send_error(str(exc), status=500)

        # POST /api/analyze/<chat_id>
        analyze_match = re.match(r"^/api/analyze/([^/]+)$", path)
        if analyze_match:
            chat_id = analyze_match.group(1)
            body = self._read_json_body()
            lang = body.get("lang", "zh-TW")
            try:
                insight = self.analyzer.analyze_chat(chat_id, lang=lang)
                return self._send_json(insight)
            except PermissionError as pe:
                return self._send_error(str(pe), status=403)
            except ConnectionError as ce:
                return self._send_error(str(ce), status=502)
            except ValueError as ve:
                status_code = 404 if str(ve).startswith("Chat not found:") else 400
                return self._send_error(str(ve), status=status_code)
            except EXPECTED_ANALYSIS_ERRORS as exc:
                return self._send_error(str(exc), status=500)

        # POST /api/analyze-all
        if path == "/api/analyze-all":
            body = self._read_json_body()
            lang = body.get("lang", "zh-TW")
            chats = self.db.list_chats(only_monitored=True)
            results = []
            errors = []
            for c in chats:
                try:
                    res = self.analyzer.analyze_chat(c["chat_id"], lang=lang)
                    results.append(res)
                except (PermissionError, ConnectionError, *EXPECTED_ANALYSIS_ERRORS) as exc:
                    errors.append({"chat_id": c["chat_id"], "error": str(exc)})
            return self._send_json({"analyzed_count": len(results), "insights": results, "errors": errors})

        # POST /api/demo/seed
        if path == "/api/demo/seed":
            seed_res = self.archiver.seed_demo_data(analyzer=self.analyzer)
            stats = self.db.get_dashboard_stats()
            return self._send_json({"success": True, "seed_result": seed_res, "stats": stats})

        # POST /api/demo/clear
        if path == "/api/demo/clear":
            clear_res = self.archiver.clear_demo_data()
            stats = self.db.get_dashboard_stats()
            return self._send_json({"success": True, "clear_result": clear_res, "stats": stats})

        # POST /api/heartbeat
        if path == "/api/heartbeat":
            self.server.last_heartbeat_time = time.time()
            self.server.has_active_client = True
            self.server.shutdown_pending_time = None
            return self._send_json({"status": "alive"})

        # POST /api/shutdown
        if path == "/api/shutdown":
            self.server.shutdown_pending_time = time.time()
            return self._send_json({"status": "shutdown_pending"})

        # POST /api/open-url
        if path == "/api/open-url":
            body = self._read_json_body()
            requested_url = str(body.get("url") or "").strip()
            ALLOWED_URLS = {
                GITHUB_REPO_URL: GITHUB_REPO_URL,
                GITHUB_RELEASES_URL: GITHUB_RELEASES_URL,
                f"{GITHUB_REPO_URL}/": f"{GITHUB_REPO_URL}/",
                f"{GITHUB_REPO_URL}/releases": f"{GITHUB_REPO_URL}/releases",
                f"{GITHUB_REPO_URL}/releases/latest": f"{GITHUB_REPO_URL}/releases/latest",
            }
            target_url = ALLOWED_URLS.get(requested_url)
            if not target_url and requested_url.startswith(f"{GITHUB_REPO_URL}/"):
                safe_suffix = re.sub(r"[^a-zA-Z0-9\-_./]", "", requested_url[len(GITHUB_REPO_URL):])
                target_url = f"{GITHUB_REPO_URL}{safe_suffix}"
            if not target_url:
                target_url = GITHUB_REPO_URL

            try:
                webbrowser.open(target_url)
                return self._send_json({"success": True, "opened_url": target_url})
            except (OSError, ValueError, webbrowser.Error) as exc:
                return self._send_error(str(exc), status=500)

        # POST /api/download-update
        if path == "/api/download-update":
            body = self._read_json_body()
            asset_type = str(body.get("asset_type") or "exe").strip().lower()
            asset_name = "LINE-Vault-win64.zip" if asset_type == "zip" else "LINE-Vault-win64.exe"
            user_url = str(body.get("download_url") or "").strip()
            dl_url = resolve_update_download_url(user_url, asset_name)
            if dl_url is None:
                return self._send_error(
                    "download_url must be a release asset of this project on github.com", status=400
                )
            if dl_url.lower().endswith(".zip"):
                asset_name = "LINE-Vault-win64.zip"

            downloads_dir = Path.home() / "Downloads"
            if not downloads_dir.exists():
                downloads_dir = self.server_vault_dir
            dest_path = downloads_dir / f"LINE-Vault-latest-{asset_name}"
            try:
                data_bytes = fetch_update_asset(dl_url)
                dest_path.write_bytes(data_bytes)
                return self._send_json({
                    "success": True,
                    "saved_path": str(dest_path),
                    "size_bytes": len(data_bytes),
                })
            except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError) as exc:
                return self._send_error(f"下載更新檔案失敗 ({exc})", status=500)

        # POST /api/scan-line
        if path == "/api/scan-line":
            body = self._read_json_body()
            if body.get("use_mcp_reader"):
                safe_cache = self._resolve_safe_scan_dir(body.get("cache_dir"))
                sync_res = self.archiver.sync_from_mcp_reader(
                    chat_name=body.get("chat_name"),
                    days=int(body.get("days", 0)),
                    analyzer=self.analyzer,
                    cache_root=safe_cache,
                )
                stats = self.db.get_dashboard_stats()
                return self._send_json({"success": True, "sync_result": sync_res, "stats": stats})

            raw_cache_dir = body.get("cache_dir")
            safe_dir = self._resolve_safe_scan_dir(raw_cache_dir)
            if not safe_dir:
                return self._send_error("Invalid or inaccessible LINE cache directory", status=403 if raw_cache_dir else 404)
            scan_res = self.archiver.scan_local_line_directory(safe_dir, analyzer=self.analyzer)
            stats = self.db.get_dashboard_stats()
            return self._send_json({"success": True, "scan_result": scan_res, "stats": stats})

        # POST /api/sync-mcp (retained endpoint name for UI compatibility; uses built-in native engine)
        if path == "/api/sync-mcp":
            body = self._read_json_body()
            chat_name = body.get("chat_name")
            days = int(body.get("days", 0))
            safe_cache = self._resolve_safe_scan_dir(body.get("cache_dir"))
            sync_res = self.archiver.sync_from_mcp_reader(
                chat_name=chat_name,
                days=days,
                analyzer=self.analyzer,
                cache_root=safe_cache,
            )
            stats = self.db.get_dashboard_stats()
            return self._send_json({"success": True, "sync_result": sync_res, "stats": stats})

        # POST /api/ai/oauth/openrouter/disconnect
        if path == "/api/ai/oauth/openrouter/disconnect":
            from line_vault.ai_providers import clear_openrouter_oauth_key

            clear_openrouter_oauth_key(self.server_vault_dir)
            return self._send_json({"success": True, "connected": False})

        # POST /api/messages/analyze
        if path == "/api/messages/analyze":
            from line_vault.ai_providers import analyze_single_message

            body = self._read_json_body()
            req_mid = str(body.get("message_id") or "").strip()
            if not req_mid:
                return self._send_error("message_id is required", status=400)
            provider_id = str(body.get("provider") or "local_rules").strip()
            model_name = str(body.get("model") or "").strip()
            custom_q = str(body.get("question") or "").strip()
            try:
                res = analyze_single_message(
                    self.db,
                    self.server_vault_dir,
                    message_id=req_mid,
                    provider_id=provider_id,
                    model=model_name,
                    custom_question=custom_q,
                )
                return self._send_json(res)
            except (ValueError, OSError, sqlite3.Error) as exc:
                return self._send_json({"success": False, "error": str(exc)}, status=400)

        # POST /api/obs/cancel
        if path == "/api/obs/cancel":
            from line_vault.obs_downloader import request_cancel_obs_batch

            return self._send_json({"success": True, "obs_progress": request_cancel_obs_batch()})

        # POST /api/media/download-original
        if path == "/api/media/download-original":
            from line_vault.obs_downloader import download_and_archive_obs_media

            body = self._read_json_body()
            req_message_id = str(body.get("message_id") or "").strip()
            if not req_message_id:
                return self._send_error("message_id is required", status=400)
            msg = self.db.get_message(req_message_id) if hasattr(self.db, "get_message") else None
            if not msg:
                return self._send_error("Message not found", status=404)
            # Always use trusted DB-sourced message_id and chat_id (never taint filesystem paths with request body)
            trusted_mid = str(msg.get("message_id") or "")
            trusted_cid = str(msg.get("chat_id") or "")
            res = download_and_archive_obs_media(
                self.archiver,
                message_id=trusted_mid,
                chat_id=trusted_cid,
                content_type=str(msg.get("content_type") or "image"),
                file_name=str(msg.get("file_name") or ""),
                key_material=body.get("key_material") or None,
            )
            st = res.get("status")
            if st in ("archived", "already_archived"):
                stats = self.db.get_dashboard_stats()
                return self._send_json({"success": True, **res, "stats": stats})
            code_map = {
                "no_session": (503, "找不到執行中的 LINE 桌面版工作階段，請確認 LINE 已登入開啟。"),
                "expired": (410, "此媒體在 LINE 雲端已過期（超過 14–30 天保存期限），無法再下載原檔。"),
                "auth_error": (401, "LINE 工作階段權杖已更新或失效，請在 LINE 視窗隨意切換聊天室後重試。"),
                "rate_limited": (429, "LINE 伺服器暫時限流，請稍候再試。"),
                "too_large": (413, "檔案超過單檔下載上限（128 MB）。"),
                "unsupported_id": (400, "此訊息非 LINE 原始訊息編號（如純文字匯入），無法從雲端下載。"),
            }
            http_code, err_msg = code_map.get(str(st), (502, f"下載原檔失敗（{st}）"))
            return self._send_json({"success": False, "error": err_msg, **res}, status=http_code)

        # POST /api/upgrade-originals
        if path == "/api/upgrade-originals":
            from line_vault.line_reader import BuiltinLineReader

            body = self._read_json_body()
            chat_id = str(body.get("chat_id") or "").strip() or None
            safe_cache = self._resolve_safe_scan_dir(body.get("cache_dir"))
            reader = BuiltinLineReader(line_root=safe_cache)
            upgrade_res = reader.upgrade_pending_originals(
                self.archiver,
                chat_id=chat_id,
            )
            stats = self.db.get_dashboard_stats()
            return self._send_json({"success": True, "upgrade": upgrade_res, "stats": stats})

        # POST /api/line-desktop/open-chat
        if path == "/api/line-desktop/open-chat":
            body = self._read_json_body()
            chat_id = str(body.get("chat_id") or "").strip()
            expected_name = body.get("expected_chat_name")
            if not chat_id:
                return self._send_error("chat_id is required", status=400)
            try:
                res = self.desktop_actor.open_chat(
                    chat_id=chat_id,
                    expected_chat_name=str(expected_name) if expected_name is not None else None,
                )
                return self._send_json(res)
            except LineDesktopError as exc:
                status_code = 409 if exc.code in ("LINE_BUSY", "CHAT_IDENTITY_CHANGED") else 400
                return self._send_json(
                    {"success": False, "code": exc.code, "error": exc.message, "details": exc.details},
                    status=status_code,
                )

        # POST /api/line-desktop/open-message
        if path == "/api/line-desktop/open-message":
            from line_vault.line_reader import BuiltinLineReader

            body = self._read_json_body()
            message_id = str(body.get("message_id") or "").strip()
            chat_id = str(body.get("chat_id") or "").strip() or None
            if not message_id:
                return self._send_error("message_id is required", status=400)
            try:
                res = self.desktop_actor.open_message(
                    message_id=message_id,
                    chat_id=chat_id,
                )
                resolved_cid = str(res.get("chat_id") or "")
                if resolved_cid and not os.environ.get("PYTEST_CURRENT_TEST"):
                    archiver_ref = self.archiver

                    def _bg_pickup(cid: str) -> None:
                        for wait_s in (2.5, 7.5):
                            time.sleep(wait_s)
                            with contextlib.suppress(OSError, ValueError, sqlite3.Error):
                                BuiltinLineReader().upgrade_pending_originals(
                                    archiver_ref,
                                    chat_id=cid,
                                    max_messages=120,
                                )

                    threading.Thread(
                        target=_bg_pickup,
                        args=(resolved_cid,),
                        daemon=True,
                        name="lv-open-msg-pickup",
                    ).start()
                return self._send_json(res)
            except LineDesktopError as exc:
                status_code = 409 if exc.code in ("LINE_BUSY", "CHAT_IDENTITY_CHANGED") else 400
                return self._send_json(
                    {"success": False, "code": exc.code, "error": exc.message, "details": exc.details},
                    status=status_code,
                )

        # POST /api/line-desktop/reply
        if path == "/api/line-desktop/reply":
            body = self._read_json_body()
            chat_id = str(body.get("chat_id") or "").strip()
            message = str(body.get("message") or "")
            expected_name = body.get("expected_chat_name")
            mode = str(body.get("mode") or "stage").strip().lower()
            if mode not in ("stage", "send"):
                return self._send_error("mode must be 'stage' or 'send'", status=400)
            auto_send = mode == "send"
            confirmed = bool(body.get("confirmed", False))
            idem_key = str(body.get("idempotency_key") or "").strip() or None
            if not chat_id:
                return self._send_error("chat_id is required", status=400)
            try:
                res = self.desktop_actor.stage_or_send_reply(
                    chat_id=chat_id,
                    message=message,
                    expected_chat_name=str(expected_name) if expected_name is not None else None,
                    auto_send=auto_send,
                    confirmed=confirmed,
                    idempotency_key=idem_key,
                )
                return self._send_json(res)
            except LineDesktopError as exc:
                status_code = (
                    409
                    if exc.code
                    in ("LINE_BUSY", "CHAT_IDENTITY_CHANGED", "LINE_SEND_KEY_CONFLICT", "LINE_SEND_UNCERTAIN")
                    else 400
                )
                return self._send_json(
                    {"success": False, "code": exc.code, "error": exc.message, "details": exc.details},
                    status=status_code,
                )

        # POST /api/line-desktop/stage-file
        if path == "/api/line-desktop/stage-file":
            body = self._read_json_body()
            chat_id = str(body.get("chat_id") or "").strip()
            media_id = str(body.get("media_id") or "").strip()
            expected_name = body.get("expected_chat_name")
            if not chat_id or not media_id:
                return self._send_error("chat_id and media_id are required", status=400)
            try:
                res = self.desktop_actor.stage_vault_media_file(
                    chat_id=chat_id,
                    media_id=media_id,
                    expected_chat_name=str(expected_name) if expected_name is not None else None,
                )
                return self._send_json(res)
            except LineDesktopError as exc:
                status_code = 409 if exc.code in ("LINE_BUSY", "CHAT_IDENTITY_CHANGED") else 400
                return self._send_json(
                    {"success": False, "code": exc.code, "error": exc.message, "details": exc.details},
                    status=status_code,
                )

        return self._send_error("Not Found", status=404)

    def _serve_static_file(self, filename: str, mime_type: str) -> None:
        filepath = self.static_dir / filename
        if not filepath.is_file():
            return self._send_error(f"Static file {filename} not found", status=404)

        with open(filepath, "rb") as f:
            content = f.read()

        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", mime_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.end_headers()
        self.wfile.write(content)

    def _serve_media_file(self, media_id: str) -> None:
        media = self.db.get_media(media_id)
        if not media:
            return self._send_error("Media not found", status=404)

        rel_path = media.get("vault_rel_path") or ""
        base_vault = os.path.normpath(os.path.realpath(str(self.server_vault_dir)))
        settings = self.db.get_settings()
        custom_storage = os.path.normpath(os.path.realpath(str(settings.get("media_storage_dir", ""))))

        allowed_roots = [base_vault]
        if custom_storage and os.path.isdir(custom_storage):
            allowed_roots.append(custom_storage)

        if os.path.isabs(rel_path):
            fullpath = os.path.normpath(os.path.realpath(rel_path))
        else:
            fullpath = os.path.normpath(os.path.realpath(os.path.join(base_vault, rel_path)))
            if not os.path.isfile(fullpath) and custom_storage:
                cand = os.path.normpath(os.path.realpath(os.path.join(custom_storage, rel_path)))
                if os.path.isfile(cand):
                    fullpath = cand

        is_allowed = any(
            fullpath == root or fullpath.startswith(root + os.sep)
            for root in allowed_roots
        )
        if not is_allowed:
            return self._send_error("Access denied", status=403)

        if not os.path.isfile(fullpath):
            return self._send_error("File on disk not found", status=404)

        file_path = Path(fullpath)
        file_size = os.path.getsize(fullpath)
        m_type = media.get("media_type")

        # Guard against undecodable/encrypted media on disk (e.g. b'\xb5\xb5' raw LINE cache)
        if m_type == "image":
            is_valid_img = False
            try:
                with open(fullpath, "rb") as f_probe:
                    head = f_probe.read(16)
                if head.startswith(b"\xff\xd8\xff") or head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"GIF8") or (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
                    is_valid_img = True
            except OSError:
                pass

            if not is_valid_img:
                # Attempt transparent AES-128-ECB `.eimg` decryption and atomic in-place self-healing
                healed_bytes: bytes | None = None
                healed_mime = "image/jpeg"
                try:
                    with open(fullpath, "rb") as f_enc:
                        raw_enc = f_enc.read()
                    if len(raw_enc) >= 16 and (len(raw_enc) % 16) == 0:
                        from line_vault.eimg_crypto import acquire_eimg_key, decrypt_eimg_bytes

                        ek = acquire_eimg_key(
                            vault_dir=self.server_vault_dir,
                            probe_blocks=[raw_enc[:16]],
                        )
                        if ek:
                            plain_img = decrypt_eimg_bytes(raw_enc, ek)
                            if plain_img is not None:
                                from line_vault.crypto import sniff_media_format

                                s_info = sniff_media_format(plain_img)
                                healed_bytes = plain_img
                                healed_mime = s_info.get("mime_type") or "image/jpeg"
                                # Atomically replace encrypted .eimg on disk so future requests are instant plaintext
                                tmp_heal = fullpath + ".dec.tmp"
                                try:
                                    with open(tmp_heal, "wb") as tf:
                                        tf.write(plain_img)
                                    os.replace(tmp_heal, fullpath)
                                    with self.db._lock, self.db._conn:
                                        self.db._conn.execute(
                                            "UPDATE media_files SET size_bytes = ?, mime_type = ?, format_name = ? WHERE media_id = ?;",
                                            (len(plain_img), healed_mime, s_info.get("format") or "jpeg", media_id),
                                        )
                                except (OSError, sqlite3.Error):
                                    with contextlib.suppress(OSError):
                                        if os.path.exists(tmp_heal):
                                            os.unlink(tmp_heal)
                except OSError:
                    healed_bytes = None

                if healed_bytes is not None:
                    self.send_response(200)
                    self._send_cors_headers()
                    self.send_header("Content-Type", healed_mime)
                    self.send_header("Content-Length", str(len(healed_bytes)))
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self.wfile.write(healed_bytes)
                    return

                # Deliver a safe 1x1 transparent PNG to prevent browser broken-image icon and FastStone format alert
                TRANSPARENT_PNG = bytes.fromhex(
                    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
                    "890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
                )
                self.send_response(200)
                self._send_cors_headers()
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(TRANSPARENT_PNG)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(TRANSPARENT_PNG)
                return

        mime_type = media.get("mime_type") or "application/octet-stream"
        filename = media.get("file_name") or file_path.name
        safe_ascii_name = re.sub(r"[^A-Za-z0-9_.\-]", "_", filename)
        safe_utf8_name = urllib.parse.quote(filename)
        disposition_type = "inline" if m_type in ("image", "video", "audio") else "attachment"

        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", mime_type)
        self.send_header("Content-Length", str(file_size))
        self.send_header(
            "Content-Disposition",
            f'{disposition_type}; filename="{safe_ascii_name}"; filename*=UTF-8\'\'{safe_utf8_name}',
        )
        self.end_headers()

        try:
            with open(fullpath, "rb") as f:
                while chunk := f.read(65536):
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        break
        except (OSError, ValueError):
            return


class _ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that refuses to co-bind an already-occupied port on Windows."""

    allow_reuse_address = False

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def create_server(
    vault_dir: Path | str | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    allowed_scan_root: Path | str | None = None,
    enable_auto_updater: bool = False,
    reader_factory=None,
    desktop_backend=None,
) -> ThreadingHTTPServer:
    """Create configured ThreadingHTTPServer instance."""
    if vault_dir is None or str(vault_dir) == "vault_data":
        v_dir = get_default_vault_dir()
    else:
        v_dir = Path(vault_dir).resolve()
    v_dir.mkdir(parents=True, exist_ok=True)

    scan_root = Path(allowed_scan_root).resolve() if allowed_scan_root else v_dir.parent.resolve()

    db = VaultDB(v_dir / "vault.db")
    archiver = MediaArchiver(v_dir, db)
    analyzer = ChatAnalyzer(db)
    desktop_actor = BuiltinLineDesktopActor(v_dir, db, archiver, backend=desktop_backend)

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        static_dir = (Path(meipass) / "line_vault" / "static").resolve()
    else:
        static_dir = (Path(__file__).parent / "static").resolve()

    class BoundHandler(VaultRequestHandler):
        pass

    BoundHandler.server_vault_dir = v_dir
    BoundHandler.allowed_scan_root = scan_root
    BoundHandler.db = db
    BoundHandler.archiver = archiver
    BoundHandler.analyzer = analyzer
    BoundHandler.desktop_actor = desktop_actor
    BoundHandler.static_dir = static_dir

    server = _ExclusiveThreadingHTTPServer((host, port), BoundHandler)
    server.db = db
    server.desktop_actor = desktop_actor
    server.last_heartbeat_time = time.time()
    server.has_active_client = False
    server.shutdown_requested = False
    server.shutdown_pending_time = None
    if enable_auto_updater:
        updater = VaultAutoUpdater(db, archiver, analyzer, reader_factory=reader_factory)
        updater.start()
        server.auto_updater = updater
    else:
        server.auto_updater = None
    return server


def run_server(
    vault_dir: Path | str | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
    allowed_scan_root: Path | str | None = None,
) -> None:
    """Run the LINE Vault HTTP server until interrupted."""
    effective_vault = get_default_vault_dir() if (vault_dir is None or str(vault_dir) == "vault_data") else Path(vault_dir).resolve()
    server = create_server(
        vault_dir=effective_vault,
        host=host,
        port=port,
        allowed_scan_root=allowed_scan_root,
        enable_auto_updater=True,
    )
    url = f"http://{host}:{port}"
    print(f"[*] LINE Vault server started at {url}")
    print(f"[*] Vault directory: {effective_vault}")

    if open_browser:
        try:
            webbrowser.open(url)
        except webbrowser.Error:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[*] Shutting down LINE Vault server...")
    finally:
        if getattr(server, "auto_updater", None):
            server.auto_updater.stop()
        server.server_close()
