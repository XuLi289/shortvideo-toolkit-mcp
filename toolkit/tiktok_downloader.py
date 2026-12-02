# -*- coding: utf-8 -*-
"""Tool 1: Watermark-free TikTok & short-video batch downloader with ffprobe validation.

Primary for TikTok: tikwm.com HD API (?url=...&hd=1, no cookies/login required) with
direct-first / proxy-fallback stream download.
Fallback: yt-dlp (if installed in PATH or configured via SVT_YT_DLP_PATH).
Every downloaded file is verified by ffprobe (width > 0, height > 0, duration > 0, size > min_bytes).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .common import DEFAULT_UA, build_opener, ffprobe_media, find_executable, get_proxy_url

DEFAULT_MIN_BYTES = 50_000
DEFAULT_THROTTLE_SEC = 1.5


def _extract_video_id(url: str, fallback_idx: int) -> str:
    m = re.search(r"/video/(\d+)", url)
    if m:
        return m.group(1)
    m2 = re.search(r"([A-Za-z0-9_-]{8,24})/?$", urllib.parse.urlparse(url).path.rstrip("/"))
    if m2:
        return m2.group(1)
    return f"clip_{fallback_idx:03d}"


def _extract_author(url: str) -> str:
    m = re.search(r"/@([A-Za-z0-9._-]+)", url)
    if m:
        return re.sub(r"[^A-Za-z0-9._-]+", "_", m.group(1)).strip("._") or "creator"
    return "creator"


def _is_tiktok_url(url: str) -> bool:
    host = urllib.parse.urlparse(url).netloc.lower()
    return any(h in host for h in ("tiktok.com", "douyin.com", "vt.tiktok.com", "vm.tiktok.com"))


def _is_valid_video(meta: dict[str, Any], min_bytes: int, require_ffprobe: bool) -> bool:
    if int(meta.get("size_bytes") or 0) < min_bytes:
        return False
    if meta.get("error") == "ffprobe_not_found" and not require_ffprobe:
        return True
    return (
        int(meta.get("width") or 0) > 0
        and int(meta.get("height") or 0) > 0
        and float(meta.get("duration") or 0) > 0
    )


def download_via_tikwm(
    url: str,
    dest: Path,
    proxy_url: str | None = None,
    min_bytes: int = DEFAULT_MIN_BYTES,
    timeout_sec: int = 90,
) -> tuple[bool, str, str, dict[str, Any]]:
    """Resolve watermark-free HD MP4 via tikwm API and download stream."""
    api_url = "https://www.tikwm.com/api/?url=" + urllib.parse.quote(url, safe="") + "&hd=1"
    direct_opener = build_opener(None)
    proxy_opener = build_opener(proxy_url) if proxy_url else None

    api_openers = [("proxy", proxy_opener), ("direct", direct_opener)] if proxy_opener else [("direct", direct_opener)]

    payload: dict[str, Any] | None = None
    last_api_err = "tikwm_api_failed"
    for net_label, opener in api_openers:
        assert opener is not None
        req = urllib.request.Request(api_url, headers={"User-Agent": DEFAULT_UA, "Accept": "application/json"})
        try:
            with opener.open(req, timeout=25) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            break
        except Exception as exc:
            last_api_err = f"tikwm_api_{net_label}: {str(exc)[:180]}"

    if payload is None:
        return False, "", last_api_err, {}

    if payload.get("code") != 0:
        return False, "", f"tikwm_code={payload.get('code')} msg={str(payload.get('msg') or '')[:120]}", {}

    data = payload.get("data") or {}
    meta_extra = {
        "title": data.get("title") or "",
        "author": ((data.get("author") or {}).get("unique_id") or "") if isinstance(data.get("author"), dict) else "",
        "video_id": str(data.get("id") or ""),
        "play_count": data.get("play_count"),
        "digg_count": data.get("digg_count"),
    }

    candidates: list[tuple[str, str]] = []
    if data.get("hdplay"):
        candidates.append(("tikwm_hdplay", str(data["hdplay"])))
    if data.get("play"):
        candidates.append(("tikwm_play", str(data["play"])))

    if not candidates:
        return False, "", "tikwm_no_play_url", meta_extra

    dl_openers = [("direct", direct_opener)]
    if proxy_opener:
        dl_openers.append(("proxy", proxy_opener))

    last_err = "tikwm_download_failed"
    for src_label, raw_dl_url in candidates:
        dl_url = "https://www.tikwm.com" + raw_dl_url if raw_dl_url.startswith("/") else raw_dl_url
        for net_label, opener in dl_openers:
            dl_req = urllib.request.Request(
                dl_url,
                headers={"User-Agent": DEFAULT_UA, "Referer": "https://www.tikwm.com/"},
            )
            tmp = dest.with_suffix(".mp4.tmp")
            try:
                with opener.open(dl_req, timeout=timeout_sec) as r, open(tmp, "wb") as fh:
                    shutil.copyfileobj(r, fh, 262144)
                if tmp.is_file() and tmp.stat().st_size >= min_bytes:
                    tmp.replace(dest)
                    return True, f"{src_label}_{net_label}", "", meta_extra
                size_got = tmp.stat().st_size if tmp.exists() else 0
                last_err = f"{src_label}_{net_label}: file_too_small ({size_got} bytes)"
            except Exception as exc:
                last_err = f"{src_label}_{net_label}: {str(exc)[:160]}"
            finally:
                tmp.unlink(missing_ok=True)
    return False, "", last_err, meta_extra


def download_via_ytdlp(
    url: str,
    dest: Path,
    proxy_url: str | None = None,
    ytdlp_exe: str | None = None,
    ffmpeg_exe: str | None = None,
    min_bytes: int = DEFAULT_MIN_BYTES,
) -> tuple[bool, str, str]:
    """Fallback downloader using yt-dlp."""
    exe = ytdlp_exe or find_executable("yt-dlp")
    if not exe:
        return False, "", "yt-dlp not found in PATH"

    cmd = [exe, "--no-playlist", "-f", "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b", "--merge-output-format", "mp4"]
    if proxy_url:
        cmd.extend(["--proxy", proxy_url])
    if ffmpeg_exe:
        cmd.extend(["--ffmpeg-location", str(Path(ffmpeg_exe).parent)])
    cmd.extend(["-o", str(dest), url])

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=150,
        )
    except Exception as exc:
        return False, "", f"ytdlp_exec_err: {exc}"

    if proc.returncode == 0 and dest.is_file() and dest.stat().st_size >= min_bytes:
        return True, "ytdlp", ""
    err = (proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()
    return False, "", f"ytdlp: {err[-200:]}"


def download_videos(
    urls: list[str],
    out_dir: str | Path,
    proxy: str | None = None,
    throttle_sec: float = DEFAULT_THROTTLE_SEC,
    min_bytes: int = DEFAULT_MIN_BYTES,
    overwrite: bool = False,
    prefer_tikwm: bool = True,
) -> dict[str, Any]:
    """Batch download watermark-free videos with ffprobe quality validation."""
    clean_urls: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        u = str(raw or "").strip()
        if not u or u.startswith("#") or u in seen:
            continue
        seen.add(u)
        clean_urls.append(u)

    if not clean_urls:
        return {"ok": False, "error": "No valid URLs provided", "downloaded": 0, "failed": 0, "items": []}

    out_path = Path(out_dir).expanduser().resolve()
    out_path.mkdir(parents=True, exist_ok=True)

    proxy_url = get_proxy_url(proxy)
    ffprobe_exe = find_executable("ffprobe")
    ffmpeg_exe = find_executable("ffmpeg")
    ytdlp_exe = find_executable("yt-dlp")

    items: list[dict[str, Any]] = []
    ok_count = 0
    cached_count = 0
    fail_count = 0
    tikwm_calls = 0

    for idx, url in enumerate(clean_urls, start=1):
        vid = _extract_video_id(url, idx)
        author = _extract_author(url)
        dest = out_path / f"{idx:02d}_{author}_{vid}.mp4"

        if not overwrite:
            existing = next(
                (p for p in out_path.glob(f"*_{vid}.mp4") if p.is_file() and p.stat().st_size >= min_bytes),
                None,
            )
            if existing is not None:
                meta = ffprobe_media(existing, ffprobe_exe)
                if _is_valid_video(meta, min_bytes, require_ffprobe=bool(ffprobe_exe)):
                    cached_count += 1
                    ok_count += 1
                    items.append({
                        "index": idx,
                        "url": url,
                        "video_id": vid,
                        "status": "cached",
                        "source": "cache",
                        "file": str(existing),
                        "width": meta["width"],
                        "height": meta["height"],
                        "duration": meta["duration"],
                        "size_mb": meta["size_mb"],
                        "has_audio": meta["has_audio"],
                    })
                    continue
                existing.unlink(missing_ok=True)

        tikwm_err = ""
        meta_extra: dict[str, Any] = {}
        succeeded = False
        src_used = ""

        if prefer_tikwm and _is_tiktok_url(url):
            if tikwm_calls > 0 and throttle_sec > 0:
                time.sleep(throttle_sec)
            tikwm_calls += 1
            ok, src_label, err, meta_extra = download_via_tikwm(
                url, dest, proxy_url=proxy_url, min_bytes=min_bytes
            )
            if ok:
                meta = ffprobe_media(dest, ffprobe_exe)
                if _is_valid_video(meta, min_bytes, require_ffprobe=bool(ffprobe_exe)):
                    succeeded = True
                    src_used = src_label
                else:
                    tikwm_err = f"invalid_ffprobe ({src_label}): {meta.get('error') or 'no_video_stream'}"
                    dest.unlink(missing_ok=True)
            else:
                tikwm_err = err

        yt_err = ""
        if not succeeded:
            ok2, src2, err2 = download_via_ytdlp(
                url,
                dest,
                proxy_url=proxy_url,
                ytdlp_exe=ytdlp_exe,
                ffmpeg_exe=ffmpeg_exe,
                min_bytes=min_bytes,
            )
            if ok2:
                meta = ffprobe_media(dest, ffprobe_exe)
                if _is_valid_video(meta, min_bytes, require_ffprobe=bool(ffprobe_exe)):
                    succeeded = True
                    src_used = src2
                else:
                    yt_err = f"invalid_ffprobe ({src2}): {meta.get('error') or 'no_video_stream'}"
                    dest.unlink(missing_ok=True)
            else:
                yt_err = err2

        if succeeded:
            final_meta = ffprobe_media(dest, ffprobe_exe)
            ok_count += 1
            items.append({
                "index": idx,
                "url": url,
                "video_id": meta_extra.get("video_id") or vid,
                "author": meta_extra.get("author") or author,
                "title": meta_extra.get("title") or "",
                "status": "ok",
                "source": src_used,
                "file": str(dest),
                "width": final_meta["width"],
                "height": final_meta["height"],
                "duration": final_meta["duration"],
                "size_mb": final_meta["size_mb"],
                "has_audio": final_meta["has_audio"],
            })
        else:
            fail_count += 1
            combined = " | ".join(e for e in (tikwm_err, yt_err) if e)
            items.append({
                "index": idx,
                "url": url,
                "video_id": vid,
                "status": "failed",
                "error": combined or "unknown_download_error",
            })

    manifest_path = out_path / "_download_manifest.json"
    summary = {
        "ok": ok_count > 0 and fail_count == 0,
        "out_dir": str(out_path),
        "manifest": str(manifest_path),
        "total": len(clean_urls),
        "downloaded": ok_count,
        "cached": cached_count,
        "failed": fail_count,
        "ffprobe_verified": bool(ffprobe_exe),
        "items": items,
    }
    manifest_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
