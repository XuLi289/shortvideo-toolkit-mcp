# -*- coding: utf-8 -*-
"""Cross-platform helpers for media probing, binary discovery, and safe networking."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".flv"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)


def configure_stdio() -> None:
    """Ensure UTF-8 stdout/stderr on Windows consoles without failing in non-TTY pipes."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def find_executable(name: str, extra_paths: list[str | Path] | None = None) -> str | None:
    """Locate an executable via explicit candidates, environment overrides, or PATH."""
    env_key = f"SVT_{name.upper().replace('-', '_')}_PATH"
    env_val = os.environ.get(env_key, "").strip()
    if env_val and Path(env_val).is_file():
        return str(Path(env_val))

    if extra_paths:
        for p in extra_paths:
            cand = Path(p)
            if cand.is_file():
                return str(cand)

    found = shutil.which(name)
    if found:
        return found

    if os.name == "nt" and not name.lower().endswith(".exe"):
        found_exe = shutil.which(name + ".exe")
        if found_exe:
            return found_exe
    return None


def get_proxy_url(explicit_proxy: str | None = None) -> str | None:
    """Return explicit proxy or fall back to standard HTTP(S)_PROXY environment variables."""
    if explicit_proxy is not None:
        cleaned = explicit_proxy.strip()
        return cleaned or None
    for key in ("SVT_PROXY", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    return None


def build_opener(proxy_url: str | None = None) -> urllib.request.OpenerDirector:
    """Build a urllib opener that either uses the given proxy or connects directly."""
    if proxy_url:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
        )
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def ffprobe_media(path: Path, ffprobe_exe: str | None = None) -> dict[str, Any]:
    """Inspect video/audio metadata via ffprobe. Always returns a structured dict."""
    info: dict[str, Any] = {
        "file": path.name,
        "path": str(path),
        "size_bytes": path.stat().st_size if path.is_file() else 0,
        "size_mb": round(path.stat().st_size / (1024 * 1024), 2) if path.is_file() else 0.0,
        "ok": False,
        "width": 0,
        "height": 0,
        "duration": 0.0,
        "fps": 0.0,
        "has_audio": False,
        "video_codec": "",
    }
    if not path.is_file():
        info["error"] = "file_not_found"
        return info

    exe = ffprobe_exe or find_executable("ffprobe")
    if not exe:
        info["error"] = "ffprobe_not_found"
        return info

    try:
        proc = subprocess.run(
            [
                exe,
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except Exception as exc:
        info["error"] = f"ffprobe_exec_error: {exc}"
        return info

    if proc.returncode != 0 or "{" not in proc.stdout:
        info["error"] = (proc.stderr or f"ffprobe_exit_{proc.returncode}").strip()[:200]
        return info

    try:
        data = json.loads(proc.stdout[proc.stdout.find("{") :])
        info["duration"] = round(float((data.get("format") or {}).get("duration") or 0.0), 2)
        for stream in data.get("streams") or []:
            ctype = stream.get("codec_type")
            if ctype == "video" and info["width"] == 0:
                info["width"] = int(stream.get("width") or 0)
                info["height"] = int(stream.get("height") or 0)
                info["video_codec"] = str(stream.get("codec_name") or "")
                rate = str(stream.get("r_frame_rate") or "0/1")
                if "/" in rate:
                    num, den = rate.split("/", 1)
                    if float(den or 0) > 0:
                        info["fps"] = round(float(num) / float(den), 2)
            elif ctype == "audio":
                info["has_audio"] = True
        info["ok"] = info["width"] > 0 and info["height"] > 0 and info["duration"] > 0
    except Exception as exc:
        info["error"] = f"ffprobe_parse_error: {exc}"
    return info


def check_environment() -> dict[str, Any]:
    """Inspect installed tools, optional Python packages, and GPU acceleration providers."""
    def _has_module(mod: str) -> bool:
        try:
            __import__(mod)
            return True
        except Exception:
            return False

    ffmpeg = find_executable("ffmpeg")
    ffprobe = find_executable("ffprobe")
    ytdlp = find_executable("yt-dlp")

    has_pil = _has_module("PIL")
    has_cv2 = _has_module("cv2")
    has_np = _has_module("numpy")
    has_rembg = _has_module("rembg")
    has_ort = _has_module("onnxruntime")

    providers: list[str] = []
    if has_ort:
        try:
            import onnxruntime as ort  # type: ignore
            providers = list(ort.get_available_providers())
        except Exception:
            providers = []

    return {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "binaries": {
            "ffmpeg": ffmpeg or None,
            "ffprobe": ffprobe or None,
            "yt_dlp": ytdlp or None,
        },
        "packages": {
            "pillow": has_pil,
            "opencv": has_cv2,
            "numpy": has_np,
            "rembg": has_rembg,
            "onnxruntime": has_ort,
        },
        "onnx_providers": providers,
        "capabilities": {
            "tiktok_download": True,
            "tiktok_download_verified": bool(ffprobe),
            "clip_wash_rules": bool(ffprobe),
            "clip_wash_contact_sheet": bool(ffmpeg and has_pil),
            "video_matting": bool(ffmpeg and has_pil and has_cv2 and has_np and has_rembg and has_ort),
        },
        "hints": [
            h for h in [
                None if ffmpeg and ffprobe else "Install FFmpeg/FFprobe (e.g. winget install Gyan.FFmpeg / brew install ffmpeg / apt install ffmpeg) to enable video validation, washing, and matting.",
                None if ytdlp else "Optional: install yt-dlp (`pip install yt-dlp`) as a fallback downloader for non-TikTok or rate-limited links.",
                None if has_pil else "Optional: install Pillow (`pip install pillow`) to generate 4x4 review contact sheets and run AI visual washing.",
                None if (has_cv2 and has_np and has_rembg and has_ort) else "Optional: install matting deps (`pip install opencv-python-headless numpy pillow rembg onnxruntime`) to enable video alpha matting & background replacement.",
            ] if h
        ],
    }
