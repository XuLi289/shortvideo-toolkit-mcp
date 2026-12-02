# -*- coding: utf-8 -*-
"""Tool 2: Batch video clip washer, quality filter, contact-sheet builder, and optional AI visual sorter.

Mode A (default, zero API keys):
  - Concurrently probes all video clips with ffprobe.
  - Filters out broken clips, wrong orientation, low resolution, or out-of-range duration.
  - Organizes passed clips into clean buckets (e.g. 1080p_plus / 720p_hd / standard) and rejected clips.
  - Generates wash_report.json, wash_summary.csv, and optional 4x4 frame-preview contact sheets.

Mode B (optional AI visual classification when GEMINI_API_KEY is supplied):
  - Extracts 2 frames (25% and 72%) per clip and packs them into labeled 4x4 grids (16 clips per API call).
  - Classifies clips against any user-defined target description and custom role buckets,
    rejecting wrong subjects or heavy text overlays/borders.
"""
from __future__ import annotations

import base64
import csv
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from .common import VIDEO_EXTENSIONS, build_opener, ffprobe_media, find_executable, get_proxy_url


def _bucket_by_resolution(w: int, h: int, orientation: str) -> str:
    short_edge = min(w, h)
    orient_tag = "vertical" if h > w else ("horizontal" if w > h else "square")
    if short_edge >= 1080:
        tier = "1080p_plus"
    elif short_edge >= 720:
        tier = "720p_hd"
    else:
        tier = "sd_usable"
    return tier if orientation in ("vertical", "horizontal") else f"{orient_tag}_{tier}"


def _extract_two_frames(
    src: Path,
    stem: str,
    dur: float,
    frame_dir: Path,
    ffmpeg_exe: str,
) -> tuple[str, Path | None, Path | None]:
    f1 = frame_dir / f"{stem}_a.jpg"
    f2 = frame_dir / f"{stem}_b.jpg"
    if f1.is_file() and f2.is_file() and f1.stat().st_size > 400 and f2.stat().st_size > 400:
        return stem, f1, f2
    t1 = max(0.2, min(dur * 0.25, max(0.2, dur - 0.4)))
    t2 = max(0.4, min(dur * 0.72, max(0.4, dur - 0.2)))
    for t, outp in ((t1, f1), (t2, f2)):
        cmd = [
            ffmpeg_exe,
            "-y",
            "-ss",
            f"{t:.2f}",
            "-i",
            str(src),
            "-vframes",
            "1",
            "-q:v",
            "4",
            "-vf",
            "scale=160:284:force_original_aspect_ratio=decrease,pad=160:284:(ow-iw)/2:(oh-ih)/2:black",
            str(outp),
        ]
        try:
            r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            if r.returncode != 0 or not outp.is_file():
                return stem, None, None
        except Exception:
            return stem, None, None
    return stem, f1, f2


def _build_contact_sheet(
    out_path: Path,
    items: list[tuple[str, Path, Path]],
    labels: dict[str, str] | None = None,
    header_color: tuple[int, int, int] = (30, 64, 175),
) -> Path | None:
    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore
    except ImportError:
        return None

    if not items:
        return None

    cols = 4
    rows = (len(items) + cols - 1) // cols
    cell_w, hdr_h = 324, 26
    cell_h = 284 + hdr_h
    canvas = Image.new("RGB", (cols * cell_w, rows * cell_h), (24, 24, 24))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()

    for idx, (stem, f1, f2) in enumerate(items):
        r, c = divmod(idx, cols)
        x0, y0 = c * cell_w, r * cell_h
        draw.rectangle([x0, y0, x0 + cell_w - 2, y0 + hdr_h - 1], fill=header_color)
        title = (labels.get(stem, stem) if labels else stem)[:36]
        draw.text((x0 + 6, y0 + 5), title, fill=(255, 255, 255), font=font)
        try:
            im1 = Image.open(f1).convert("RGB")
            im2 = Image.open(f2).convert("RGB")
            canvas.paste(im1, (x0 + 1, y0 + hdr_h))
            canvas.paste(im2, (x0 + 162, y0 + hdr_h))
        except Exception:
            pass

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, "JPEG", quality=84)
    return out_path


def _call_gemini_vision_sheet(
    sheet_path: Path,
    ids: list[str],
    target_desc: str,
    roles: list[str],
    api_key: str,
    model: str = "gemini-2.5-flash",
    proxy_url: str | None = None,
) -> list[dict[str, Any]]:
    b64 = base64.b64encode(sheet_path.read_bytes()).decode("ascii")
    opener = build_opener(proxy_url)

    roles_list = " | ".join(f'"{r}"' for r in roles + ["reject"])
    prompt = (
        "You are a senior short-video footage quality inspector.\n"
        "This 4x4 contact sheet shows multiple clips. Each cell's top bar shows its clip ID, "
        "and the left/right thumbnails are frames at 25% and 72% of the clip.\n\n"
        f"Target subject to KEEP: {target_desc}\n"
        "Reject clips that do not match the target subject, are blurry/dark/cropped badly, "
        "or contain heavy subtitles/banners/fake phone frames.\n\n"
        "Return a strict JSON array with one object per clip ID:\n"
        "{\n"
        '  "id": "<clip_id>",\n'
        '  "is_target": true or false,\n'
        '  "has_overlay": "none" | "small_logo" | "heavy_text_or_border",\n'
        f'  "role": {roles_list},\n'
        '  "quality": 1 to 5 integer,\n'
        '  "reason": "brief explanation (<= 15 words)"\n'
        "}\n"
        f"Clip IDs in this sheet ({len(ids)}): {', '.join(ids)}.\n"
        "Output ONLY a valid JSON array."
    )

    body = {
        "contents": [{
            "role": "user",
            "parts": [
                {"inlineData": {"mimeType": "image/jpeg", "data": b64}},
                {"text": prompt},
            ],
        }],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    payload = json.dumps(body).encode("utf-8")

    # Supports standard Google AI Studio Gemini API key by default
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model, safe='')}"
        f":generateContent?key={urllib.parse.quote(api_key, safe='')}"
    )

    last_err = ""
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
            with opener.open(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            txt = ""
            for cand in data.get("candidates") or []:
                for part in (cand.get("content") or {}).get("parts") or []:
                    if "text" in part:
                        txt += part["text"]
            m = re.search(r"\[.*\]", txt.strip(), re.S)
            if not m:
                raise ValueError(f"Non-array response: {txt[:180]}")
            arr = json.loads(m.group(0))
            if isinstance(arr, list) and arr:
                return arr
            raise ValueError("Empty JSON array from vision model")
        except urllib.error.HTTPError as e:
            last_err = f"HTTP {e.code}: {e.reason}"
            time.sleep(min(20, 3 * (2 ** attempt)) if e.code == 429 else 2 * (attempt + 1))
        except Exception as exc:
            last_err = str(exc).replace(api_key, "[REDACTED]")
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Vision API failed on {sheet_path.name}: {last_err}")


def wash_clips(
    src_dir: str | Path,
    out_dir: str | Path,
    orientation: str = "vertical",
    min_width: int = 480,
    min_height: int = 480,
    min_duration: float = 2.0,
    max_duration: float = 300.0,
    min_size_kb: float = 50.0,
    require_audio: bool = False,
    action: str = "copy",
    make_contact_sheet: bool = True,
    ai_target_desc: str | None = None,
    ai_roles: list[str] | None = None,
    ai_min_quality: int = 3,
    ai_allow_small_logo: bool = True,
    gemini_api_key: str | None = None,
    gemini_model: str = "gemini-2.5-flash",
    proxy: str | None = None,
    max_workers: int = 8,
) -> dict[str, Any]:
    """Probe, filter, optionally AI-classify, and bucket video clips."""
    t0 = time.time()
    src_path = Path(src_dir).expanduser().resolve()
    out_path = Path(out_dir).expanduser().resolve()

    if not src_path.is_dir():
        return {"ok": False, "error": f"Source directory not found: {src_path}"}

    ffprobe_exe = find_executable("ffprobe")
    if not ffprobe_exe:
        return {"ok": False, "error": "ffprobe not found in PATH. Please install FFmpeg first."}
    ffmpeg_exe = find_executable("ffmpeg")

    video_files = sorted(
        p for p in src_path.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
    )
    if not video_files:
        return {"ok": False, "error": f"No video files found in {src_path}", "total": 0}

    out_path.mkdir(parents=True, exist_ok=True)
    report_dir = out_path / "_wash_reports"
    report_dir.mkdir(parents=True, exist_ok=True)

    # Step 1: Concurrent ffprobe
    probed: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 16))) as ex:
        fut_map = {ex.submit(ffprobe_media, fp, ffprobe_exe): fp for fp in video_files}
        for fut in as_completed(fut_map):
            probed.append(fut.result())
    probed.sort(key=lambda r: r["path"])

    # Step 2: Deterministic technical rule filter
    records: list[dict[str, Any]] = []
    tech_passed: list[dict[str, Any]] = []

    for idx, r in enumerate(probed):
        rel = str(Path(r["path"]).relative_to(src_path)).replace("\\", "/")
        clip_id = f"c{idx:04d}_{Path(r['file']).stem}"
        w, h, dur = int(r["width"]), int(r["height"]), float(r["duration"])
        size_kb = round(int(r["size_bytes"]) / 1024.0, 1)

        reasons: list[str] = []
        if not r["ok"]:
            reasons.append(f"corrupt_or_unreadable({r.get('error') or 'no_video'})")
        else:
            if orientation == "vertical" and not (h > w):
                reasons.append(f"not_vertical({w}x{h})")
            elif orientation == "horizontal" and not (w > h):
                reasons.append(f"not_horizontal({w}x{h})")
            if w < min_width or h < min_height:
                reasons.append(f"low_res({w}x{h})")
            if dur < min_duration:
                reasons.append(f"too_short({dur}s)")
            if max_duration > 0 and dur > max_duration:
                reasons.append(f"too_long({dur}s)")
            if size_kb < min_size_kb:
                reasons.append(f"too_small({size_kb}KB)")
            if require_audio and not r["has_audio"]:
                reasons.append("no_audio")

        tech_ok = len(reasons) == 0
        bucket = _bucket_by_resolution(w, h, orientation) if tech_ok else "rejected"
        rec = {
            "id": clip_id,
            "file": r["file"],
            "rel_path": rel,
            "src_path": r["path"],
            "width": w,
            "height": h,
            "duration": dur,
            "fps": r["fps"],
            "size_mb": r["size_mb"],
            "has_audio": r["has_audio"],
            "passed": tech_ok,
            "bucket": bucket,
            "quality": 0,
            "has_overlay": "unchecked",
            "reason": "; ".join(reasons) if reasons else "tech_ok",
        }
        records.append(rec)
        if tech_ok:
            tech_passed.append(rec)

    # Step 3: Optional frame extraction (for contact sheets and/or AI visual classification)
    use_ai = bool(ai_target_desc and ai_target_desc.strip())
    api_key = (gemini_api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
    if use_ai and not api_key:
        return {"ok": False, "error": "ai_target_desc was set but GEMINI_API_KEY is missing."}

    extracted: dict[str, tuple[Path, Path]] = {}
    contact_sheets: list[str] = []

    if (make_contact_sheet or use_ai) and ffmpeg_exe and tech_passed:
        frame_dir = report_dir / "_frames"
        frame_dir.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 12))) as ex:
            futs = [
                ex.submit(_extract_two_frames, Path(rec["src_path"]), rec["id"], rec["duration"], frame_dir, ffmpeg_exe)
                for rec in tech_passed
            ]
            for fut in as_completed(futs):
                cid, f1, f2 = fut.result()
                if f1 and f2:
                    extracted[cid] = (f1, f2)

    # Step 4: Optional AI visual batch classification (16 clips per sheet)
    if use_ai and extracted:
        roles = [r.strip() for r in (ai_roles or ["closeup", "demo", "showcase", "lifestyle"]) if r.strip()]
        proxy_url = get_proxy_url(proxy)
        sheet_dir = report_dir / "_ai_sheets"
        sheet_dir.mkdir(parents=True, exist_ok=True)

        items_for_ai = [(rec["id"], *extracted[rec["id"]]) for rec in tech_passed if rec["id"] in extracted]
        ai_results: dict[str, dict[str, Any]] = {}

        for i in range(0, len(items_for_ai), 16):
            chunk = items_for_ai[i : i + 16]
            sp = _build_contact_sheet(
                sheet_dir / f"sheet_{i // 16:02d}.jpg",
                chunk,
                header_color=(185, 28, 28),
            )
            if sp is None:
                return {"ok": False, "error": "Pillow is required for AI visual sheet classification (`pip install pillow`)."}
            ids = [c[0] for c in chunk]
            arr = _call_gemini_vision_sheet(
                sp,
                ids=ids,
                target_desc=ai_target_desc or "",
                roles=roles,
                api_key=api_key,
                model=gemini_model,
                proxy_url=proxy_url,
            )
            for item in arr:
                cid = str(item.get("id") or "").strip()
                if cid:
                    ai_results[cid] = item

        allowed_overlays = {"none", "small_logo"} if ai_allow_small_logo else {"none"}
        for rec in tech_passed:
            g = ai_results.get(rec["id"])
            if not g:
                continue
            is_target = bool(g.get("is_target", False))
            overlay = str(g.get("has_overlay") or "heavy_text_or_border")
            role = str(g.get("role") or "reject")
            qual = int(g.get("quality") or 0)
            reason = str(g.get("reason") or "")
            if role not in roles:
                role = roles[0] if is_target else "reject"
            passed_ai = is_target and (overlay in allowed_overlays) and (qual >= ai_min_quality) and (role != "reject")
            rec["passed"] = passed_ai
            rec["bucket"] = role if passed_ai else "rejected"
            rec["quality"] = qual
            rec["has_overlay"] = overlay
            rec["reason"] = reason or ("ai_passed" if passed_ai else "ai_rejected")

    # Step 5: Organize files according to action (copy / move / dry_run)
    action_clean = action.lower().strip()
    if action_clean not in ("copy", "move", "dry_run"):
        action_clean = "copy"

    copied_count = 0
    if action_clean in ("copy", "move"):
        for rec in records:
            target_dir = out_path / ("passed" if rec["passed"] else "rejected") / rec["bucket"]
            if not rec["passed"]:
                target_dir = out_path / "rejected"
            target_dir.mkdir(parents=True, exist_ok=True)
            dst = target_dir / rec["file"]
            if dst.exists() and dst.resolve() != Path(rec["src_path"]).resolve():
                dst = target_dir / f"{rec['id']}{Path(rec['file']).suffix}"
            if action_clean == "copy":
                shutil.copy2(rec["src_path"], dst)
            else:
                shutil.move(rec["src_path"], dst)
            rec["dest_path"] = str(dst)
            copied_count += 1

    # Step 6: Build review contact sheets (up to 16 passed + 16 rejected)
    if make_contact_sheet and extracted:
        passed_items = [(r["id"], *extracted[r["id"]]) for r in records if r["passed"] and r["id"] in extracted][:16]
        rejected_items = [(r["id"], *extracted[r["id"]]) for r in records if (not r["passed"]) and r["id"] in extracted][:16]
        if passed_items:
            p_labels = {r["id"]: f"{r['file'][:16]}|{r['bucket']}" for r in records if r["passed"]}
            p_sheet = _build_contact_sheet(report_dir / "preview_passed.jpg", passed_items, labels=p_labels, header_color=(22, 101, 52))
            if p_sheet:
                contact_sheets.append(str(p_sheet))
        if rejected_items:
            r_labels = {r["id"]: f"{r['file'][:14]}|{r['reason'][:16]}" for r in records if not r["passed"]}
            r_sheet = _build_contact_sheet(report_dir / "preview_rejected.jpg", rejected_items, labels=r_labels, header_color=(185, 28, 28))
            if r_sheet:
                contact_sheets.append(str(r_sheet))

    # Step 7: Write JSON + CSV reports
    report_json = report_dir / "wash_report.json"
    report_csv = report_dir / "wash_summary.csv"
    report_json.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")

    fieldnames = [
        "id", "file", "rel_path", "width", "height", "duration", "fps",
        "size_mb", "has_audio", "passed", "bucket", "quality", "has_overlay", "reason",
    ]
    with open(report_csv, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)

    passed_rows = [r for r in records if r["passed"]]
    rejected_rows = [r for r in records if not r["passed"]]

    return {
        "ok": True,
        "src_dir": str(src_path),
        "out_dir": str(out_path),
        "action": action_clean,
        "ai_enabled": use_ai,
        "elapsed_sec": round(time.time() - t0, 2),
        "total": len(records),
        "passed": len(passed_rows),
        "rejected": len(rejected_rows),
        "files_processed": copied_count,
        "passed_buckets": dict(Counter(r["bucket"] for r in passed_rows)),
        "reject_reasons_top": Counter(r["reason"] for r in rejected_rows).most_common(10),
        "reports": {
            "json": str(report_json),
            "csv": str(report_csv),
            "contact_sheets": contact_sheets,
        },
    }
