#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency Stdio MCP Server for shortvideo-toolkit-mcp.

Exposes 4 tools over standard MCP JSON-RPC 2.0 (newline-delimited stdio):
  1. check_environment  - Verify ffmpeg/ffprobe/yt-dlp/rembg/GPU availability
  2. tiktok_download    - Batch watermark-free TikTok/short-video download + ffprobe validation
  3. clip_wash          - Batch video clip filtering, contact-sheet preview, and optional AI sorting
  4. video_matting      - Single-video AI alpha matting & multi-background replacement fission

All diagnostic logs go to stderr so stdout stays strictly JSON-RPC.
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from toolkit import __version__  # noqa: E402
from toolkit.clip_washer import wash_clips  # noqa: E402
from toolkit.common import check_environment  # noqa: E402
from toolkit.tiktok_downloader import download_videos  # noqa: E402
from toolkit.video_matting import matte_and_replace_backgrounds  # noqa: E402

SERVER_INFO = {
    "name": "shortvideo-toolkit",
    "version": __version__,
}

SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "check_environment",
        "description": (
            "Inspect local runtime readiness for ShortVideo Toolkit: detects ffmpeg, ffprobe, "
            "yt-dlp, Pillow, OpenCV, rembg, and ONNX GPU providers (CUDA/DirectML/CPU) and returns "
            "actionable installation hints for any missing optional component."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "tiktok_download",
        "description": (
            "Batch download watermark-free HD TikTok (and other short-video) MP4s without login or cookies. "
            "Uses tikwm HD API as primary with automatic yt-dlp fallback, and validates every downloaded "
            "file via ffprobe (positive width, height, duration, and file size) to guarantee no audio-only stubs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "urls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of TikTok or short-video URLs to download.",
                },
                "out_dir": {
                    "type": "string",
                    "description": "Output directory where verified MP4s and _download_manifest.json will be saved.",
                },
                "proxy": {
                    "type": "string",
                    "description": "Optional HTTP/HTTPS proxy URL (e.g. http://127.0.0.1:7890). Defaults to system env proxy if set.",
                },
                "throttle_sec": {
                    "type": "number",
                    "default": 1.5,
                    "description": "Delay in seconds between tikwm API calls (default 1.5).",
                },
                "overwrite": {
                    "type": "boolean",
                    "default": False,
                    "description": "Re-download even if a verified local clip with the same ID already exists.",
                },
            },
            "required": ["urls", "out_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "clip_wash",
        "description": (
            "Concurrently inspect, filter, and organize a folder of raw video clips into clean buckets. "
            "Default mode requires zero API keys and filters by orientation, resolution, duration, size, and audio. "
            "Optional AI visual mode (when ai_target_desc and GEMINI_API_KEY are provided) packs 2-frame thumbnails "
            "into 4x4 sheets and classifies clips by target subject, text-overlay cleanliness, role, and quality score."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "src_dir": {
                    "type": "string",
                    "description": "Directory containing raw video clips (scanned recursively).",
                },
                "out_dir": {
                    "type": "string",
                    "description": "Output directory for organized buckets and _wash_reports/ (JSON, CSV, contact sheets).",
                },
                "orientation": {
                    "type": "string",
                    "enum": ["vertical", "horizontal", "any"],
                    "default": "vertical",
                    "description": "Required video orientation (default: vertical).",
                },
                "min_width": {
                    "type": "integer",
                    "default": 480,
                    "description": "Minimum video width in pixels (default: 480).",
                },
                "min_height": {
                    "type": "integer",
                    "default": 480,
                    "description": "Minimum video height in pixels (default: 480).",
                },
                "min_duration": {
                    "type": "number",
                    "default": 2.0,
                    "description": "Minimum duration in seconds (default: 2.0).",
                },
                "max_duration": {
                    "type": "number",
                    "default": 300.0,
                    "description": "Maximum duration in seconds; 0 disables upper limit (default: 300).",
                },
                "min_size_kb": {
                    "type": "number",
                    "default": 50.0,
                    "description": "Minimum file size in KB (default: 50.0).",
                },
                "require_audio": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, reject clips that have no audio stream.",
                },
                "action": {
                    "type": "string",
                    "enum": ["copy", "move", "dry_run"],
                    "default": "copy",
                    "description": "Whether to copy, move, or only audit (dry_run) files.",
                },
                "make_contact_sheet": {
                    "type": "boolean",
                    "default": True,
                    "description": "Generate 4x4 preview contact sheets for passed/rejected clips (requires Pillow).",
                },
                "ai_target_desc": {
                    "type": "string",
                    "description": "Optional subject description to enable Gemini 4x4 visual classification (uses GEMINI_API_KEY env var).",
                },
                "ai_roles": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional custom bucket role names for AI visual sorting (e.g. ['closeup', 'demo', 'unboxing']).",
                },
                "ai_min_quality": {
                    "type": "integer",
                    "default": 3,
                    "description": "Minimum AI visual quality score 1..5 to keep (default: 3).",
                },
                "gemini_model": {
                    "type": "string",
                    "default": "gemini-2.5-flash",
                    "description": "Gemini model name for AI visual mode.",
                },
                "proxy": {
                    "type": "string",
                    "description": "Optional HTTP/HTTPS proxy URL for AI visual API requests.",
                },
            },
            "required": ["src_dir", "out_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "video_matting",
        "description": (
            "Extract a clean AI-matted alpha foreground from a single video clip with 3-frame temporal "
            "edge smoothing and optional contact-shadow preservation, then export transparent alpha video "
            "(VP9 WebM / ProRes 4444 MOV) and/or composite onto 1..N replacement background images while "
            "preserving original audio."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "src_video": {
                    "type": "string",
                    "description": "Path to input foreground video file.",
                },
                "out_dir": {
                    "type": "string",
                    "description": "Output directory for alpha video(s), composited MP4(s), and preview strip.",
                },
                "backgrounds": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of replacement background image paths.",
                },
                "backgrounds_dir": {
                    "type": "string",
                    "description": "Optional directory of background images to batch-composite onto.",
                },
                "model": {
                    "type": "string",
                    "default": "isnet-general-use",
                    "description": "rembg segmentation model (e.g. isnet-general-use, u2net, u2net_human_seg, birefnet-general).",
                },
                "export_webm": {
                    "type": "boolean",
                    "default": True,
                    "description": "Export transparent VP9 WebM (yuva420p).",
                },
                "export_prores": {
                    "type": "boolean",
                    "default": False,
                    "description": "Export transparent ProRes 4444 MOV (yuva444p10le, large file).",
                },
                "keep_shadow": {
                    "type": "boolean",
                    "default": True,
                    "description": "Preserve subtle natural floor contact shadow on replacement backgrounds.",
                },
                "keep_audio": {
                    "type": "boolean",
                    "default": True,
                    "description": "Preserve original audio track in composited MP4 outputs.",
                },
                "blur_sigma": {
                    "type": "number",
                    "default": 1.2,
                    "description": "Slight Gaussian blur applied to replacement backgrounds for natural depth of field.",
                },
                "chroma_boost": {
                    "type": "string",
                    "enum": ["none", "green", "blue", "red"],
                    "default": "none",
                    "description": "Optional soft alpha rescue for glowing/translucent props of a dominant color.",
                },
                "max_frames": {
                    "type": "integer",
                    "default": 0,
                    "description": "Optional frame cap for quick preview runs (0 = process full video).",
                },
            },
            "required": ["src_video", "out_dir"],
            "additionalProperties": False,
        },
    },
]


def _write_message(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result_response(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error_response(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _handle_tool_call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    try:
        if name == "check_environment":
            data = check_environment()
        elif name == "tiktok_download":
            data = download_videos(
                urls=list(arguments.get("urls") or []),
                out_dir=str(arguments.get("out_dir") or ""),
                proxy=arguments.get("proxy"),
                throttle_sec=float(arguments.get("throttle_sec", 1.5)),
                overwrite=bool(arguments.get("overwrite", False)),
            )
        elif name == "clip_wash":
            data = wash_clips(
                src_dir=str(arguments.get("src_dir") or ""),
                out_dir=str(arguments.get("out_dir") or ""),
                orientation=str(arguments.get("orientation", "vertical")),
                min_width=int(arguments.get("min_width", 480)),
                min_height=int(arguments.get("min_height", 480)),
                min_duration=float(arguments.get("min_duration", 2.0)),
                max_duration=float(arguments.get("max_duration", 300.0)),
                min_size_kb=float(arguments.get("min_size_kb", 50.0)),
                require_audio=bool(arguments.get("require_audio", False)),
                action=str(arguments.get("action", "copy")),
                make_contact_sheet=bool(arguments.get("make_contact_sheet", True)),
                ai_target_desc=arguments.get("ai_target_desc"),
                ai_roles=arguments.get("ai_roles"),
                ai_min_quality=int(arguments.get("ai_min_quality", 3)),
                gemini_model=str(arguments.get("gemini_model", "gemini-2.5-flash")),
                proxy=arguments.get("proxy"),
            )
        elif name == "video_matting":
            data = matte_and_replace_backgrounds(
                src_video=str(arguments.get("src_video") or ""),
                out_dir=str(arguments.get("out_dir") or ""),
                backgrounds=arguments.get("backgrounds"),
                backgrounds_dir=arguments.get("backgrounds_dir"),
                model=str(arguments.get("model", "isnet-general-use")),
                export_webm=bool(arguments.get("export_webm", True)),
                export_prores=bool(arguments.get("export_prores", False)),
                keep_shadow=bool(arguments.get("keep_shadow", True)),
                keep_audio=bool(arguments.get("keep_audio", True)),
                blur_sigma=float(arguments.get("blur_sigma", 1.2)),
                chroma_boost=str(arguments.get("chroma_boost", "none")),
                max_frames=int(arguments.get("max_frames", 0)),
            )
        else:
            return {
                "content": [{"type": "text", "text": f"Unknown tool: {name}"}],
                "isError": True,
            }

        return {
            "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
            "isError": not bool(data.get("ok", True)) if name != "check_environment" else False,
        }
    except Exception as exc:
        return {
            "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)}],
            "isError": True,
        }


def _handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    req_id = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}

    if req_id is None:
        return None

    if method == "initialize":
        client_ver = params.get("protocolVersion")
        negotiated = (
            client_ver
            if client_ver in SUPPORTED_PROTOCOL_VERSIONS
            else SUPPORTED_PROTOCOL_VERSIONS[0]
        )
        return _result_response(
            req_id,
            {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        )

    if method == "ping":
        return _result_response(req_id, {})

    if method == "tools/list":
        return _result_response(req_id, {"tools": TOOLS})

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _error_response(req_id, -32602, "arguments must be an object")
        return _result_response(req_id, _handle_tool_call(tool_name, arguments))

    return _error_response(req_id, -32601, f"Method not found: {method}")


def main() -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as exc:
            _write_message(_error_response(None, -32700, f"Parse error: {exc}"))
            continue
        try:
            resp = _handle_request(req)
            if resp is not None:
                _write_message(resp)
        except Exception as exc:
            sys.stderr.write(f"[shortvideo-toolkit-mcp] internal error: {traceback.format_exc()}\n")
            sys.stderr.flush()
            if req.get("id") is not None:
                _write_message(_error_response(req.get("id"), -32603, f"Internal error: {exc}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
