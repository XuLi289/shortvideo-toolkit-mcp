#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified CLI for shortvideo-toolkit-mcp (doctor / download / wash / matting)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from toolkit.clip_washer import wash_clips  # noqa: E402
from toolkit.common import check_environment, configure_stdio  # noqa: E402
from toolkit.tiktok_downloader import download_videos  # noqa: E402
from toolkit.video_matting import matte_and_replace_backgrounds  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(
        prog="shortvideo-toolkit",
        description="Watermark-free TikTok downloader, batch clip washer, and video alpha matting CLI.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # 1. doctor
    sub.add_parser("doctor", help="Check local binaries, Python packages, and GPU providers.")

    # 2. download
    p_dl = sub.add_parser("download", help="Batch download watermark-free TikTok/short-video MP4s.")
    p_dl.add_argument("--url", action="append", default=[], help="Video URL (repeatable).")
    p_dl.add_argument("--url-file", default=None, help="Text file containing one URL per line.")
    p_dl.add_argument("--out-dir", required=True, help="Output directory for verified MP4s.")
    p_dl.add_argument("--proxy", default=None, help="Optional HTTP/HTTPS proxy URL.")
    p_dl.add_argument("--throttle", type=float, default=1.5, help="Delay between tikwm calls (seconds).")
    p_dl.add_argument("--overwrite", action="store_true", help="Re-download existing files.")

    # 3. wash
    p_wash = sub.add_parser("wash", help="Batch probe, filter, and organize raw video clips.")
    p_wash.add_argument("--src-dir", required=True, help="Directory with raw video clips.")
    p_wash.add_argument("--out-dir", required=True, help="Output directory for buckets and reports.")
    p_wash.add_argument("--orientation", choices=["vertical", "horizontal", "any"], default="vertical")
    p_wash.add_argument("--min-width", type=int, default=480)
    p_wash.add_argument("--min-height", type=int, default=480)
    p_wash.add_argument("--min-duration", type=float, default=2.0)
    p_wash.add_argument("--max-duration", type=float, default=300.0)
    p_wash.add_argument("--min-size-kb", type=float, default=50.0)
    p_wash.add_argument("--require-audio", action="store_true")
    p_wash.add_argument("--action", choices=["copy", "move", "dry_run"], default="copy")
    p_wash.add_argument("--no-sheet", action="store_true", help="Skip contact sheet generation.")
    p_wash.add_argument("--ai-target", default=None, help="Target subject description for optional Gemini AI sorting.")
    p_wash.add_argument("--ai-roles", default=None, help="Comma-separated bucket roles for AI sorting.")
    p_wash.add_argument("--ai-min-quality", type=int, default=3)
    p_wash.add_argument("--gemini-model", default="gemini-2.5-flash")
    p_wash.add_argument("--proxy", default=None)

    # 4. matting
    p_mat = sub.add_parser("matting", help="AI video alpha matting & multi-background replacement.")
    p_mat.add_argument("--src", required=True, help="Input foreground video file.")
    p_mat.add_argument("--out-dir", required=True, help="Output directory.")
    p_mat.add_argument("--bg", action="append", default=[], help="Replacement background image (repeatable).")
    p_mat.add_argument("--bg-dir", default=None, help="Directory of replacement background images.")
    p_mat.add_argument("--model", default="isnet-general-use", help="rembg segmentation model.")
    p_mat.add_argument("--prores", action="store_true", help="Also export ProRes 4444 .mov with alpha.")
    p_mat.add_argument("--no-webm", action="store_true", help="Skip transparent VP9 .webm export.")
    p_mat.add_argument("--no-shadow", action="store_true", help="Disable floor contact shadow preservation.")
    p_mat.add_argument("--no-audio", action="store_true", help="Do not copy original audio track.")
    p_mat.add_argument("--blur-sigma", type=float, default=1.2)
    p_mat.add_argument("--chroma-boost", choices=["none", "green", "blue", "red"], default="none")
    p_mat.add_argument("--max-frames", type=int, default=0, help="Limit frames for fast preview (0 = all).")

    args = parser.parse_args(argv)

    if args.cmd == "doctor":
        res = check_environment()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "download":
        urls = list(args.url or [])
        if args.url_file:
            urls.extend(Path(args.url_file).read_text(encoding="utf-8").splitlines())
        res = download_videos(
            urls=urls,
            out_dir=args.out_dir,
            proxy=args.proxy,
            throttle_sec=args.throttle,
            overwrite=args.overwrite,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.cmd == "wash":
        roles = [x.strip() for x in args.ai_roles.split(",") if x.strip()] if args.ai_roles else None
        res = wash_clips(
            src_dir=args.src_dir,
            out_dir=args.out_dir,
            orientation=args.orientation,
            min_width=args.min_width,
            min_height=args.min_height,
            min_duration=args.min_duration,
            max_duration=args.max_duration,
            min_size_kb=args.min_size_kb,
            require_audio=args.require_audio,
            action=args.action,
            make_contact_sheet=not args.no_sheet,
            ai_target_desc=args.ai_target,
            ai_roles=roles,
            ai_min_quality=args.ai_min_quality,
            gemini_model=args.gemini_model,
            proxy=args.proxy,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.cmd == "matting":
        res = matte_and_replace_backgrounds(
            src_video=args.src,
            out_dir=args.out_dir,
            backgrounds=args.bg,
            backgrounds_dir=args.bg_dir,
            model=args.model,
            export_prores=args.prores,
            export_webm=not args.no_webm,
            keep_shadow=not args.no_shadow,
            keep_audio=not args.no_audio,
            blur_sigma=args.blur_sigma,
            chroma_boost=args.chroma_boost,
            max_frames=args.max_frames,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
