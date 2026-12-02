# -*- coding: utf-8 -*-
"""Tool 3: Single-video AI alpha matting & multi-background replacement fission.

Extracts a clean RGBA foreground from a video clip using:
  1. AI foreground segmentation via `rembg` (DirectML / CUDA / CPU auto-selected)
  2. 3-frame temporal edge smoothing to eliminate boundary flicker
  3. Optional translucent bright-chroma boost (e.g. neon green props) + background color decontamination
  4. Optional natural floor contact shadow preservation so subjects stay grounded on new backgrounds
Then exports any combination of:
  - Transparent alpha videos (.mov ProRes 4444 yuva444p10le and/or .webm VP9 yuva420p)
  - Multi-background composite MP4s (automatically preserving original audio track)
  - Visual comparison strip + 6-frame inspection contact sheet
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

from .common import IMAGE_EXTENSIONS, find_executable


def _pick_providers(ort: Any) -> list[str]:
    avail = ort.get_available_providers()
    if "CUDAExecutionProvider" in avail:
        return ["CUDAExecutionProvider", "CPUExecutionProvider"]
    if "DmlExecutionProvider" in avail:
        return ["DmlExecutionProvider", "CPUExecutionProvider"]
    return ["CPUExecutionProvider"]


def _fit_cover(cv2: Any, bg_bgr: Any, w: int, h: int, blur_sigma: float = 1.2) -> Any:
    bh, bw = bg_bgr.shape[:2]
    scale = max(w / bw, h / bh)
    nw, nh = int(round(bw * scale)), int(round(bh * scale))
    resized = cv2.resize(bg_bgr, (nw, nh), interpolation=cv2.INTER_LANCZOS4)
    x0 = (nw - w) // 2
    y0 = (nh - h) // 2
    cropped = resized[y0 : y0 + h, x0 : x0 + w]
    if blur_sigma > 0:
        cropped = cv2.GaussianBlur(cropped, (0, 0), blur_sigma)
    return cropped


def _estimate_static_bg(np: Any, frames_bgr: list[Any]) -> Any:
    step = max(1, len(frames_bgr) // 25)
    sample = np.stack(frames_bgr[::step], axis=0)
    return np.median(sample, axis=0).astype(np.uint8)


def _extract_chroma_boost(cv2: Any, np: Any, frame_bgr: Any, mode: str) -> Any:
    """Optional soft alpha rescue for glowing/translucent props of a dominant hue."""
    h, w = frame_bgr.shape[:2]
    if mode == "none":
        return np.zeros((h, w), dtype=np.float32)

    b = frame_bgr[:, :, 0].astype(np.float32)
    g = frame_bgr[:, :, 1].astype(np.float32)
    r = frame_bgr[:, :, 2].astype(np.float32)

    if mode == "green":
        excess = g - np.maximum(r * 0.92, b * 1.05)
        luma = np.clip((g - 65.0) / 55.0, 0.0, 1.0)
    elif mode == "blue":
        excess = b - np.maximum(r * 0.95, g * 0.95)
        luma = np.clip((b - 65.0) / 55.0, 0.0, 1.0)
    elif mode == "red":
        excess = r - np.maximum(g * 0.95, b * 0.95)
        luma = np.clip((r - 65.0) / 55.0, 0.0, 1.0)
    else:
        return np.zeros((h, w), dtype=np.float32)

    a_chroma = np.clip((excess - 12.0) / 38.0, 0.0, 1.0)
    alpha = cv2.GaussianBlur(a_chroma * luma, (3, 3), 0.7)
    return np.clip(alpha, 0.0, 1.0)


def _extract_floor_shadow(cv2: Any, np: Any, frame_bgr: Any, bg_bgr: Any, person_alpha: Any) -> Any:
    h, w = person_alpha.shape
    f_luma = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    b_luma = cv2.cvtColor(bg_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    darken = np.clip((b_luma - f_luma) / np.maximum(b_luma, 35.0), 0.0, 0.45)

    ys = np.where(person_alpha > 0.5)[0]
    shadow_roi = np.zeros((h, w), dtype=np.float32)
    if len(ys) > 0:
        y_bot = int(ys.max())
        y_top = max(0, y_bot - int(h * 0.09))
        y_end = min(h, y_bot + int(h * 0.06))
        xs = np.where(person_alpha[y_top:y_end, :] > 0.4)[1]
        if len(xs) > 0:
            x0 = max(0, int(xs.min()) - 45)
            x1 = min(w, int(xs.max()) + 45)
            shadow_roi[y_top:y_end, x0:x1] = 1.0
            shadow_roi = cv2.GaussianBlur(shadow_roi, (31, 31), 10.0)

    shadow = darken * shadow_roi * (1.0 - person_alpha)
    return np.clip(shadow, 0.0, 0.42)


def _mux_original_audio(ffmpeg_exe: str, video_no_audio: Path, src_video: Path, final_out: Path) -> bool:
    """Attach original audio track from src_video if present, without re-encoding video."""
    tmp_out = final_out.with_suffix(".mux.mp4")
    cmd = [
        ffmpeg_exe, "-y", "-v", "error",
        "-i", str(video_no_audio),
        "-i", str(src_video),
        "-map", "0:v:0", "-map", "1:a:0?",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
        "-shortest",
        str(tmp_out),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    if proc.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 1024:
        tmp_out.replace(final_out)
        if video_no_audio.exists() and video_no_audio != final_out:
            video_no_audio.unlink(missing_ok=True)
        return True
    tmp_out.unlink(missing_ok=True)
    return False


def matte_and_replace_backgrounds(
    src_video: str | Path,
    out_dir: str | Path,
    backgrounds: list[str | Path] | None = None,
    backgrounds_dir: str | Path | None = None,
    model: str = "isnet-general-use",
    export_prores: bool = False,
    export_webm: bool = True,
    keep_shadow: bool = True,
    keep_audio: bool = True,
    blur_sigma: float = 1.2,
    chroma_boost: str = "none",
    max_frames: int = 0,
) -> dict[str, Any]:
    """Run AI alpha matting on a single video and composite onto 0..N replacement backgrounds."""
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
        import onnxruntime as ort  # type: ignore
        from PIL import Image  # type: ignore
        from rembg import new_session, remove  # type: ignore
    except ImportError as exc:
        return {
            "ok": False,
            "error": (
                f"Missing matting dependency: {exc}. "
                "Install with: pip install opencv-python-headless numpy pillow rembg onnxruntime"
            ),
        }

    ffmpeg_exe = find_executable("ffmpeg")
    if not ffmpeg_exe:
        return {"ok": False, "error": "ffmpeg not found in PATH. Please install FFmpeg first."}

    src_path = Path(src_video).expanduser().resolve()
    if not src_path.is_file():
        return {"ok": False, "error": f"Source video not found: {src_path}"}

    bg_paths: list[Path] = []
    if backgrounds:
        for bp in backgrounds:
            p = Path(bp).expanduser().resolve()
            if p.is_file():
                bg_paths.append(p)
    if backgrounds_dir:
        bd = Path(backgrounds_dir).expanduser().resolve()
        if bd.is_dir():
            for p in sorted(bd.iterdir()):
                if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS and p not in bg_paths:
                    bg_paths.append(p)

    if not bg_paths and not export_prores and not export_webm:
        return {
            "ok": False,
            "error": "Nothing to export: provide at least one background image or enable export_webm / export_prores.",
        }

    t0 = time.time()
    out_path = Path(out_dir).expanduser().resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    stem = src_path.stem

    cap = cv2.VideoCapture(str(src_path))
    if not cap.isOpened():
        return {"ok": False, "error": f"Cannot open video: {src_path}"}
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    frames_bgr: list[Any] = []
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        frames_bgr.append(fr)
        if max_frames > 0 and len(frames_bgr) >= max_frames:
            break
    cap.release()

    n = len(frames_bgr)
    if n == 0:
        return {"ok": False, "error": "Video has 0 readable frames."}

    bg_est = _estimate_static_bg(np, frames_bgr)
    bg_est_f = bg_est.astype(np.float32)

    loaded_bgs: list[tuple[str, Any]] = []
    for bp in bg_paths:
        img = cv2.imread(str(bp))
        if img is not None:
            loaded_bgs.append((bp.stem, _fit_cover(cv2, img, w, h, blur_sigma=blur_sigma).astype(np.float32)))

    providers = _pick_providers(ort)
    sess = new_session(model, providers=providers)

    # Pass 1: AI foreground segmentation
    person_masks: list[Any] = []
    chroma_masks: list[Any] = []
    for fr in frames_bgr:
        rgb = cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)
        mask_pil = remove(Image.fromarray(rgb), session=sess, only_mask=True)
        pm = np.array(mask_pil, dtype=np.float32) / 255.0
        pm = np.where(pm < 0.06, 0.0, pm)
        person_masks.append(pm)
        chroma_masks.append(_extract_chroma_boost(cv2, np, fr, chroma_boost))

    # Pass 2: 3-frame temporal edge smoothing (reduces flicker without ghosting fast motion)
    smooth_person: list[Any] = []
    for i in range(n):
        p_prev = person_masks[max(0, i - 1)]
        p_curr = person_masks[i]
        p_next = person_masks[min(n - 1, i + 1)]
        edge_zone = (p_curr > 0.02) & (p_curr < 0.98)
        blended = 0.2 * p_prev + 0.6 * p_curr + 0.2 * p_next
        smooth_person.append(np.clip(np.where(edge_zone, blended, p_curr), 0.0, 1.0))

    # Spawn FFmpeg encoders
    procs: list[subprocess.Popen[bytes]] = []
    mov_path = out_path / f"{stem}_alpha_prores4444.mov"
    webm_path = out_path / f"{stem}_alpha_vp9.webm"

    p_mov = None
    if export_prores:
        p_mov = subprocess.Popen(
            [
                ffmpeg_exe, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba",
                "-s", f"{w}x{h}", "-r", f"{fps:.3f}", "-i", "-",
                "-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuva444p10le",
                str(mov_path),
            ],
            stdin=subprocess.PIPE,
        )
        procs.append(p_mov)

    p_webm = None
    if export_webm:
        p_webm = subprocess.Popen(
            [
                ffmpeg_exe, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba",
                "-s", f"{w}x{h}", "-r", f"{fps:.3f}", "-i", "-",
                "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "3M",
                "-deadline", "good", "-cpu-used", "4",
                str(webm_path),
            ],
            stdin=subprocess.PIPE,
        )
        procs.append(p_webm)

    comp_encoders: list[tuple[Path, Path, Any, subprocess.Popen[bytes]]] = []
    for idx, (bg_name, bg_f) in enumerate(loaded_bgs, start=1):
        raw_out = out_path / f"{stem}_bg{idx:02d}_{bg_name}.video_only.mp4"
        final_out = out_path / f"{stem}_bg{idx:02d}_{bg_name}.mp4"
        p_comp = subprocess.Popen(
            [
                ffmpeg_exe, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                "-s", f"{w}x{h}", "-r", f"{fps:.3f}", "-i", "-",
                "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
                str(raw_out if keep_audio else final_out),
            ],
            stdin=subprocess.PIPE,
        )
        procs.append(p_comp)
        comp_encoders.append((raw_out, final_out, bg_f, p_comp))

    preview_idxs = sorted({int(round(k * (n - 1) / max(1, min(5, n - 1)))) for k in range(min(6, n))})
    preview_rows: list[Any] = []

    checker = np.zeros((h, w, 3), dtype=np.uint8)
    tile = 24
    yy, xx = np.indices((h, w))
    c_mask = ((yy // tile) + (xx // tile)) % 2 == 0
    checker[c_mask] = (210, 210, 210)
    checker[~c_mask] = (155, 155, 155)
    checker_f = checker.astype(np.float32)

    for i, fr in enumerate(frames_bgr):
        fr_f = fr.astype(np.float32)
        pm = smooth_person[i]
        cm = chroma_masks[i]
        alpha = np.maximum(pm, cm)
        a3 = alpha[:, :, None]

        fg_clean = fr_f
        if chroma_boost != "none":
            chroma_edge = (cm > pm) & (alpha > 0.05) & (alpha < 0.96)
            if np.any(chroma_edge):
                a_safe = np.maximum(a3, 0.18)
                decontam = np.clip((fr_f - (1.0 - a3) * bg_est_f) / a_safe, 0.0, 255.0)
                fg_clean = np.where(chroma_edge[:, :, None], decontam, fr_f)

        if p_mov is not None or p_webm is not None:
            rgba = np.empty((h, w, 4), dtype=np.uint8)
            rgba[:, :, 0] = np.clip(fg_clean[:, :, 2], 0, 255).astype(np.uint8)
            rgba[:, :, 1] = np.clip(fg_clean[:, :, 1], 0, 255).astype(np.uint8)
            rgba[:, :, 2] = np.clip(fg_clean[:, :, 0], 0, 255).astype(np.uint8)
            rgba[:, :, 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
            raw_rgba = rgba.tobytes()
            if p_mov is not None and p_mov.stdin is not None:
                p_mov.stdin.write(raw_rgba)
            if p_webm is not None and p_webm.stdin is not None:
                p_webm.stdin.write(raw_rgba)

        shadow = _extract_floor_shadow(cv2, np, fr, bg_est, pm)[:, :, None] if keep_shadow else 0.0

        comp_frames_preview: list[Any] = []
        for _, _, bg_f, p_comp in comp_encoders:
            bg_s = bg_f * (1.0 - shadow)
            comp = np.clip(fg_clean * a3 + bg_s * (1.0 - a3), 0, 255).astype(np.uint8)
            if p_comp.stdin is not None:
                p_comp.stdin.write(comp.tobytes())
            if i in preview_idxs and len(comp_frames_preview) < 2:
                comp_frames_preview.append(comp)

        if i in preview_idxs:
            alpha_vis = np.clip(fg_clean * a3 + checker_f * (1.0 - a3), 0, 255).astype(np.uint8)
            panels = [fr, alpha_vis] + comp_frames_preview
            strip = np.concatenate(panels, axis=1)
            target_h = max(120, min(360, h // 2))
            target_w = max(160, int(round(strip.shape[1] * (target_h / strip.shape[0]))))
            preview_rows.append(cv2.resize(strip, (target_w, target_h), interpolation=cv2.INTER_AREA))

    for proc in procs:
        if proc.stdin is not None:
            proc.stdin.close()
        proc.wait()
        if proc.returncode != 0:
            return {"ok": False, "error": f"FFmpeg encoder failed with exit code {proc.returncode}"}

    outputs: list[dict[str, Any]] = []
    if export_prores and mov_path.is_file():
        outputs.append({"type": "alpha_prores4444", "path": str(mov_path), "size_mb": round(mov_path.stat().st_size / 1048576, 2)})
    if export_webm and webm_path.is_file():
        outputs.append({"type": "alpha_vp9_webm", "path": str(webm_path), "size_mb": round(webm_path.stat().st_size / 1048576, 2)})

    for raw_out, final_out, _, _ in comp_encoders:
        if keep_audio and raw_out.is_file():
            if not _mux_original_audio(ffmpeg_exe, raw_out, src_path, final_out):
                raw_out.replace(final_out)
        if final_out.is_file():
            outputs.append({"type": "composite_mp4", "path": str(final_out), "size_mb": round(final_out.stat().st_size / 1048576, 2)})

    preview_path = out_path / f"{stem}_matting_preview.jpg"
    if preview_rows:
        sheet = np.concatenate(preview_rows, axis=0)
        cv2.imwrite(str(preview_path), sheet, [cv2.IMWRITE_JPEG_QUALITY, 88])
        outputs.append({"type": "preview_sheet", "path": str(preview_path), "size_mb": round(preview_path.stat().st_size / 1048576, 2)})

    return {
        "ok": True,
        "src_video": str(src_path),
        "out_dir": str(out_path),
        "frames": n,
        "resolution": f"{w}x{h}",
        "fps": round(fps, 2),
        "model": model,
        "providers": providers,
        "elapsed_sec": round(time.time() - t0, 2),
        "outputs": outputs,
    }
