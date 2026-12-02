---
name: shortvideo-toolkit
description: All-in-one short-video production toolkit (MCP + CLI) for watermark-free TikTok batch downloading with ffprobe validation, automated raw clip washing & visual bucketing, and single-video AI alpha matting & multi-background replacement. Activate when the user asks to download watermark-free TikTok videos, clean/filter a folder of raw video clips, or cut out a video foreground and swap backgrounds.
---

# ShortVideo Toolkit (Skill + MCP)

This skill provides three standalone, zero-production-dependency short-video tools runnable either via **MCP tools** (`mcp_server.py`) or **direct CLI** (`cli.py` inside the installed skill folder):

1. **`tiktok_download` (`cli.py download`)** — Watermark-free HD TikTok / short-video batch downloader (login-free `tikwm` HD API primary + `yt-dlp` fallback + mandatory `ffprobe` video-stream validation).
2. **`clip_wash` (`cli.py wash`)** — Raw video folder cleaner & bucket organizer (concurrent `ffprobe` rule filtering + 4×4 contact-sheet previews + optional Gemini Vision semantic classification).
3. **`video_matting` (`cli.py matting`)** — Single-video AI alpha matting with 3-frame temporal edge smoothing, optional contact-shadow preservation, transparent WebM/ProRes export, and multi-background MP4 fission (preserves original audio).
4. **`check_environment` (`cli.py doctor`)** — Instant runtime readiness check (`ffmpeg`, `ffprobe`, `yt-dlp`, `Pillow`, `rembg`, GPU providers).

## Execution Protocol

1. **Always check environment first** on a new machine:
   - MCP: call `check_environment()`
   - CLI: `python cli.py doctor`
   - Report any missing optional dependency cleanly before running a module that needs it (for example, `ffmpeg`/`ffprobe` for washing/matting, or `rembg`/`opencv-python-headless`/`onnxruntime` for matting).

2. **Tool 1 — Watermark-Free TikTok Download**:
   - MCP: `tiktok_download(urls=[...], out_dir="...")`
   - CLI: `python cli.py download --url "https://www.tiktok.com/@user/video/..." --out-dir "./downloads"`
   - Or pass a list file: `python cli.py download --url-file urls.txt --out-dir "./downloads"`
   - If the user's network requires a proxy, pass `--proxy http://127.0.0.1:7890` or rely on `HTTP_PROXY`/`HTTPS_PROXY`.
   - Every downloaded file is validated by `ffprobe` (positive width, height, duration, and ≥ 50 KB) and indexed in `_download_manifest.json`.

3. **Tool 2 — Raw Clip Washing & Bucketing**:
   - **Rule-based mode (default, zero API key)**:
     - MCP: `clip_wash(src_dir="...", out_dir="...", orientation="vertical", min_width=480, min_duration=2.0, action="copy")`
     - CLI: `python cli.py wash --src-dir "./raw_clips" --out-dir "./washed" --orientation vertical --action copy`
     - Safe default is `action="copy"` (or `dry_run` to preview before touching files).
   - **Optional AI visual classification mode** (requires `GEMINI_API_KEY` environment variable + `Pillow`):
     - Pass `ai_target_desc` (what subject to keep) and `ai_roles` (custom folder names like `["closeup", "demo", "unboxing"]`).
     - Packs 16 clips per 4×4 contact sheet to minimize token usage, rejects off-topic clips or heavy text/border overlays, and saves `wash_report.json`, `wash_summary.csv`, and `preview_passed.jpg` / `preview_rejected.jpg`.

4. **Tool 3 — Single-Video AI Matting & Multi-Background Fission**:
   - MCP: `video_matting(src_video="...", out_dir="...", backgrounds_dir="...", export_webm=True, keep_shadow=True, keep_audio=True)`
   - CLI: `python cli.py matting --src "./clip.mp4" --bg-dir "./backgrounds" --out-dir "./fission_out"`
   - For long clips, do a quick smoke check first using `max_frames=24` and inspect `<stem>_matting_preview.jpg` before rendering the entire video.
   - Use `chroma_boost="green"` (or `blue`/`red`) only when the video contains glowing or semi-transparent props of that color that standard foreground segmentation may partially drop.

## Safety & Guardrails

- Never hardcode or log API keys (`GEMINI_API_KEY`) or proxy credentials.
- Default to `action="copy"` or `action="dry_run"` when washing clips unless the user explicitly asks to `move` originals.
- Never attempt to bypass CAPTCHAs, login gates, or DRM protections; only process publicly accessible URLs or user-supplied local footage.
