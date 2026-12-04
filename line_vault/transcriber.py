"""Offline local Whisper speech-to-text engine with SHA-256 verified GGML model downloads."""

from __future__ import annotations

import hashlib
import http.client
import os
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import wave
from collections.abc import Callable
from pathlib import Path

import numpy as np

from line_vault import APP_VERSION
from line_vault.db import VaultDB
from line_vault.gemini_extractor import resolve_vault_media_path

WHISPER_SAMPLE_RATE = 16000
MAX_MODEL_DOWNLOAD_BYTES = 600 * 1024 * 1024

# Pinned official ggerganov/whisper.cpp GGML model registry with verified LFS SHA-256 digests.
WHISPER_MODELS: dict[str, dict[str, object]] = {
    "tiny": {
        "filename": "ggml-tiny.bin",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny.bin",
        "sha256": "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21",
        "size_bytes": 77691713,
    },
    "base": {
        "filename": "ggml-base.bin",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin",
        "sha256": "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe",
        "size_bytes": 147951465,
    },
    "small": {
        "filename": "ggml-small.bin",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin",
        "sha256": "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b",
        "size_bytes": 487601967,
    },
}

_ALLOWED_HF_HOSTS = frozenset({
    "huggingface.co",
    "cdn-lfs.huggingface.co",
    "cdn-lfs.hf.co",
    "cdn-lfs-us-1.hf.co",
    "cdn-lfs-eu-1.hf.co",
    "cas-bridge.xethub.hf.co",
})

# Lightweight high-frequency Simplified -> Traditional Chinese character table so transcripts
# remain Traditional Chinese even when smaller Whisper checkpoints emit Simplified characters.
_S2T_CHAR_MAP = str.maketrans(
    "这那们来对时还会说个没开见经现发样点话请问道谢给觉进着过还让从当实动务报签总"
    "钱块万亿号电语音录视频图档传确认处决题议专户团员检测试验网系统设数库执结两"
    "间周点钟今明后昨岁东车门书长问听买卖关闭页码单据费税额汇账银转收付订货"
    "约条项责权义续期变通联邮址国台湾县区路街楼层室师经理总监听说读写译记备忘",
    "這那們來對時還會說個沒開見經現發樣點話請問道謝給覺進著過還讓從當實動務報簽總"
    "錢塊萬億號電語音錄視頻圖檔傳確認處決題議專戶團員檢測試驗網系統設數庫執結兩"
    "間週點鐘今明後昨歲東車門書長問聽買賣關閉頁碼單據費稅額匯賬銀轉收付訂貨"
    "約條項責權義續期變通聯郵址國台灣縣區路街樓層室師經理總監聽說讀寫譯記備忘",
)

_MODEL_LOCK = threading.Lock()
_LOADED_MODELS: dict[str, object] = {}


class _HuggingFaceRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow HTTPS redirects strictly to Hugging Face model/LFS CDN hosts."""

    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            parts = urllib.parse.urlsplit(newurl)
        except ValueError as exc:
            raise urllib.error.HTTPError(req.full_url, code, "invalid redirect URL", headers, fp) from exc
        host = (parts.hostname or "").lower()
        is_allowed_hf = host in _ALLOWED_HF_HOSTS or host.endswith((".hf.co", ".huggingface.co"))
        if parts.scheme != "https" or not is_allowed_hf:
            raise urllib.error.HTTPError(
                req.full_url, code, "redirect outside Hugging Face CDN blocked", headers, fp
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def normalize_zh_tw(text: str) -> str:
    """Normalize common Simplified Chinese characters to Traditional Chinese."""
    if not text:
        return ""
    return text.translate(_S2T_CHAR_MAP).strip()


def compute_file_sha256(file_path: Path) -> str:
    """Compute hex SHA-256 of ``file_path`` in streaming chunks."""
    digest = hashlib.sha256()
    with open(file_path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def get_models_dir(vault_dir: Path) -> Path:
    """Return ``<vault_dir>/models`` directory (never inside the git repository source tree)."""
    models_dir = (Path(vault_dir).resolve() / "models").resolve()
    models_dir.mkdir(parents=True, exist_ok=True)
    return models_dir


def get_whisper_status(vault_dir: Path, selected_model: str = "base") -> dict:
    """Inspect local availability and SHA-256 verification status of Whisper GGML models."""
    models_dir = get_models_dir(vault_dir)
    if selected_model not in WHISPER_MODELS:
        selected_model = "base"

    available_list: list[dict] = []
    for name, spec in WHISPER_MODELS.items():
        path = models_dir / str(spec["filename"])
        installed = path.is_file() and path.stat().st_size == int(spec["size_bytes"])
        available_list.append({
            "model_name": name,
            "filename": spec["filename"],
            "expected_sha256": spec["sha256"],
            "expected_size_bytes": spec["size_bytes"],
            "installed": installed,
        })

    sel_spec = WHISPER_MODELS[selected_model]
    sel_path = models_dir / str(sel_spec["filename"])
    return {
        "selected_model": selected_model,
        "models_dir": str(models_dir),
        "selected_installed": sel_path.is_file(),
        "models": available_list,
        "ffmpeg_available": _find_ffmpeg_binary() is not None,
    }


def ensure_whisper_model(
    vault_dir: Path,
    model_name: str = "base",
    *,
    opener: urllib.request.OpenerDirector | None = None,
    model_registry: dict[str, dict[str, object]] | None = None,
    timeout: float = 120.0,
) -> Path:
    """Ensure the requested Whisper GGML model exists locally and matches its pinned SHA-256.

    Downloads to a temporary ``.part`` file on first use, verifies SHA-256 before renaming, and
    immediately deletes any corrupted or tampered payload.
    """
    registry = model_registry if model_registry is not None else WHISPER_MODELS
    if model_name not in registry:
        raise ValueError(f"UNSUPPORTED_WHISPER_MODEL: {model_name}")

    spec = registry[model_name]
    expected_sha = str(spec["sha256"]).lower()
    filename = str(spec["filename"])
    url = str(spec["url"])

    models_dir = get_models_dir(vault_dir)
    dest_path = models_dir / filename

    if dest_path.is_file():
        actual_sha = compute_file_sha256(dest_path).lower()
        if actual_sha == expected_sha:
            return dest_path
        try:
            dest_path.unlink()
        except OSError:
            pass
        raise ValueError(
            f"WHISPER_MODEL_SHA256_MISMATCH: local {filename} digest {actual_sha} != {expected_sha}"
        )

    part_path = models_dir / f"{filename}.part"
    active_opener = opener if opener is not None else urllib.request.build_opener(_HuggingFaceRedirectHandler())
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"LINE-Vault/{APP_VERSION}",
            "Accept": "application/octet-stream, */*",
        },
    )

    hasher = hashlib.sha256()
    total_written = 0
    try:
        with active_opener.open(req, timeout=timeout) as resp, open(part_path, "wb") as out_fh:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > MAX_MODEL_DOWNLOAD_BYTES:
                    raise ValueError("WHISPER_MODEL_TOO_LARGE: download exceeded safety cap")
                hasher.update(chunk)
                out_fh.write(chunk)
    except (urllib.error.HTTPError, urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise ConnectionError(f"WHISPER_MODEL_DOWNLOAD_FAILED: {type(exc).__name__}") from exc
    except ValueError:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise

    actual_sha = hasher.hexdigest().lower()
    if actual_sha != expected_sha:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise ValueError(
            f"WHISPER_MODEL_SHA256_MISMATCH: downloaded {filename} digest {actual_sha} != {expected_sha}"
        )

    os.replace(part_path, dest_path)
    return dest_path


def _find_ffmpeg_binary() -> str | None:
    """Locate ``ffmpeg`` on PATH or standard Windows WinGet installation directories."""
    direct = shutil.which("ffmpeg")
    if direct:
        return direct
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        winget_link = Path(local_app) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"
        if winget_link.is_file():
            return str(winget_link)
        pkg_root = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if pkg_root.is_dir():
            for cand in pkg_root.glob("*FFmpeg*/*/bin/ffmpeg.exe"):
                if cand.is_file():
                    return str(cand)
    return None


def _decode_wav_to_float32_16k(wav_path: Path) -> np.ndarray:
    """Decode any PCM WAV (8/16/32-bit, mono/stereo, arbitrary sample rate) to 16 kHz mono float32."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()
        if channels < 1 or framerate <= 0:
            raise ValueError("INVALID_WAV_AUDIO: invalid channel count or sample rate")
        raw = wf.readframes(nframes)

    if nframes == 0 or not raw:
        return np.zeros(WHISPER_SAMPLE_RATE, dtype=np.float32)

    if sampwidth == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 2:
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 4:
        samples = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"UNSUPPORTED_WAV_SAMPLE_WIDTH: {sampwidth}")

    if channels > 1:
        usable = (len(samples) // channels) * channels
        samples = samples[:usable].reshape(-1, channels).mean(axis=1).astype(np.float32)

    if framerate != WHISPER_SAMPLE_RATE and len(samples) > 1:
        target_len = max(1, int(round(len(samples) * WHISPER_SAMPLE_RATE / framerate)))
        x_old = np.linspace(0.0, 1.0, num=len(samples), endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
        samples = np.interp(x_new, x_old, samples).astype(np.float32)

    return np.ascontiguousarray(samples, dtype=np.float32)


def load_audio_waveform_16k(file_path: Path) -> np.ndarray:
    """Load WAV directly in pure Python or transcode compressed audio (M4A/MP3/OGG/AAC) via ffmpeg."""
    head = b""
    try:
        with open(file_path, "rb") as fh:
            head = fh.read(12)
    except OSError as exc:
        raise FileNotFoundError(f"Cannot read audio file: {file_path}") from exc

    is_riff_wav = len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    if is_riff_wav or file_path.suffix.lower() == ".wav":
        return _decode_wav_to_float32_16k(file_path)

    ffmpeg_bin = _find_ffmpeg_binary()
    if not ffmpeg_bin:
        raise RuntimeError(
            "FFMPEG_REQUIRED_FOR_COMPRESSED_AUDIO: install ffmpeg (e.g. winget install Gyan.FFmpeg) to decode non-WAV voice messages"
        )

    tmp_fd, tmp_wav_str = tempfile.mkstemp(suffix=".wav", prefix="line_vault_stt_")
    os.close(tmp_fd)
    tmp_wav = Path(tmp_wav_str)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-nostdin",
                "-y",
                "-i",
                str(file_path),
                "-ac",
                "1",
                "-ar",
                str(WHISPER_SAMPLE_RATE),
                "-acodec",
                "pcm_s16le",
                str(tmp_wav),
            ],
            capture_output=True,
            timeout=60,
            check=False,
            creationflags=creationflags,
        )
        if proc.returncode != 0 or not tmp_wav.is_file() or tmp_wav.stat().st_size == 0:
            raise ValueError("AUDIO_DECODE_FAILED: ffmpeg could not decode the voice message")
        return _decode_wav_to_float32_16k(tmp_wav)
    except subprocess.SubprocessError as exc:
        raise RuntimeError(f"AUDIO_DECODE_SUBPROCESS_ERROR: {type(exc).__name__}") from exc
    finally:
        if tmp_wav.exists():
            try:
                tmp_wav.unlink()
            except OSError:
                pass


def _run_pywhispercpp_inference(model_path: Path, waveform: np.ndarray) -> list[dict]:
    """Run local whisper.cpp inference via pywhispercpp with noconsole-safe settings."""
    from pywhispercpp.model import Model

    cache_key = str(model_path.resolve())
    with _MODEL_LOCK:
        model = _LOADED_MODELS.get(cache_key)
        if model is None:
            model = Model(
                model=cache_key,
                redirect_whispercpp_logs_to=False,
                print_progress=False,
                print_realtime=False,
                print_timestamps=False,
            )
            _LOADED_MODELS[cache_key] = model

        segments = model.transcribe(
            waveform,
            language="zh",
            initial_prompt="以下是繁體中文語音訊息紀錄：",
            print_progress=False,
            print_realtime=False,
        )

    out_segments: list[dict] = []
    for seg in segments:
        txt = normalize_zh_tw(str(getattr(seg, "text", "") or ""))
        if txt:
            out_segments.append({
                "start_cs": int(getattr(seg, "t0", 0)),
                "end_cs": int(getattr(seg, "t1", 0)),
                "text": txt,
            })
    return out_segments


def transcribe_voice_media(
    db: VaultDB,
    vault_dir: Path,
    media_id: str,
    *,
    force: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    model_registry: dict[str, dict[str, object]] | None = None,
    transcribe_fn: Callable[[Path, np.ndarray], list[dict]] | None = None,
) -> dict:
    """Transcribe a vaulted audio message offline into Traditional Chinese subtitles."""
    if not force:
        cached = db.get_audio_transcript(media_id)
        if cached:
            cached["cached"] = True
            return cached

    media, file_path = resolve_vault_media_path(db, vault_dir, media_id)
    m_type = str(media.get("media_type") or "").lower()
    if m_type not in ("audio", "video"):
        raise ValueError(f"UNSUPPORTED_MEDIA_FOR_STT: media_type={m_type}")

    settings = db.get_settings()
    model_name = str(settings.get("whisper_model_name") or "base").strip()
    verified_model_path = ensure_whisper_model(
        vault_dir,
        model_name=model_name,
        opener=opener,
        model_registry=model_registry,
    )
    waveform = load_audio_waveform_16k(file_path)
    runner = transcribe_fn if transcribe_fn is not None else _run_pywhispercpp_inference
    segments = runner(verified_model_path, waveform)
    joined_text = " ".join(s["text"] for s in segments if s.get("text")).strip()
    if not joined_text:
        joined_text = "（未偵測到清晰語音內容）"
    else:
        joined_text = normalize_zh_tw(joined_text)

    saved = db.save_audio_transcript(
        media_id=media_id,
        model_name=model_name,
        transcript_text=joined_text,
        segments=segments,
        language="zh-TW",
        message_id=str(media.get("message_id") or ""),
        chat_id=str(media.get("chat_id") or ""),
    )
    saved["cached"] = False
    return saved
