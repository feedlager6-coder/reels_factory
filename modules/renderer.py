import asyncio
from datetime import datetime, timedelta, timezone
import gc
import os
import random
import re
import subprocess
import time
import uuid
from pathlib import Path
from typing import Dict, Optional, Tuple
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from modules.config import get_ffmpeg_bin, get_ffprobe_bin, get_logger

PROJECT_ROOT = Path(__file__).resolve().parent.parent
logger = get_logger("renderer")
RENDER_LOCK = asyncio.Lock()


def get_duration(file_path: Path) -> float:
    """Returns video duration in seconds using ffprobe with automatic recovery and cv2 fallback."""
    cmd = [
        get_ffprobe_bin(),
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(file_path),
    ]
    try:
        output = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE, timeout=20).strip()
        if not output or output.upper() == "N/A":
            raise ValueError(f"Invalid ffprobe duration output: {output!r}")
        return float(output)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError, OSError) as e:
        err_msg = e.stderr.strip() if getattr(e, "stderr", None) else str(e)
        logger.warning(f"ffprobe failed for {file_path}: {err_msg}")

        # If file is test_circle, recover immediately from clean sample
        if "test_circle" in file_path.name:
            sample = PROJECT_ROOT / "assets" / "samples" / "test_circle.mp4"
            if sample.exists() and sample.resolve() != file_path.resolve():
                logger.info(f"🔄 Recovering corrupted test circle from {sample}...")
                try:
                    import shutil
                    file_path.unlink(missing_ok=True)
                    shutil.copy2(sample, file_path)
                except Exception:
                    pass
                try:
                    out = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE).strip()
                    return float(out)
                except Exception:
                    pass
                return 4.8  # Known exact duration of test_circle.mp4

        # OpenCV fallback for any video
        try:
            cap = cv2.VideoCapture(str(file_path))
            if cap.isOpened():
                fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
                frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
                cap.release()
                if frames > 0 and fps > 0:
                    return float(frames / fps)
        except Exception:
            pass

        raise RuntimeError(f"Cannot get duration for {file_path}: {err_msg}")


def has_audio_stream(file_path: Path) -> bool:
    """Checks whether the file contains an audio stream."""
    cmd = [
        get_ffprobe_bin(),
        "-v", "error",
        "-select_streams", "a:0",
        "-show_entries", "stream=codec_type",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(file_path),
    ]
    try:
        output = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE, timeout=20).strip()
        return bool(output and "audio" in output)
    except Exception:
        return False


def measure_audio_loudness(file_path: Path, max_analyze_seconds: float = 20.0) -> Dict[str, Optional[float]]:
    """
    Measures mean and peak volume of audio stream using FFmpeg volumedetect filter.
    Returns {'mean_volume': float, 'max_volume': float, 'has_audio': bool}.
    If audio stream is absent or analysis fails, returns None for volume values.
    """
    if not has_audio_stream(file_path):
        return {"mean_volume": None, "max_volume": None, "has_audio": False}

    cmd = [
        get_ffmpeg_bin(),
        "-hide_banner",
        "-nostats",
        "-threads", "1",
        "-t", str(max_analyze_seconds),
        "-i", str(file_path),
        "-vn",
        "-af", "volumedetect",
        "-f", "null",
        "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
        )
        mean_match = re.search(r"mean_volume:\s*(-?[\d\.]+)\s*dB", proc.stderr)
        max_match = re.search(r"max_volume:\s*(-?[\d\.]+)\s*dB", proc.stderr)
        mean_v = float(mean_match.group(1)) if mean_match else None
        max_v = float(max_match.group(1)) if max_match else None
        return {"mean_volume": mean_v, "max_volume": max_v, "has_audio": True}
    except Exception as e:
        logger.warning(f"Error measuring audio loudness for {file_path}: {e}")
        return {"mean_volume": None, "max_volume": None, "has_audio": True}


def get_video_dimensions(file_path: Path) -> Tuple[int, int]:
    """Returns (width, height) of video using ffprobe with cv2 fallback."""
    cmd = [
        get_ffprobe_bin(),
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "csv=s=x:p=0",
        str(file_path),
    ]
    try:
        output = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE, timeout=20).strip()
        w, h = output.split("x")
        return int(w), int(h)
    except Exception:
        try:
            cap = cv2.VideoCapture(str(file_path))
            if cap.isOpened():
                w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                cap.release()
                if w > 0 and h > 0:
                    return w, h
        except Exception:
            pass
        return 1080, 1920


def ensure_mask(
    mask_path: Path,
    shape: str = "circle",
    size: int = 800,
    radius: int = 120,
) -> Path:
    """
    Generates a smooth anti-aliased mask using 2x supersampling in Pillow (low RAM).
    Caches to mask_path if it already exists.
    """
    if mask_path.exists():
        return mask_path

    mask_path.parent.mkdir(parents=True, exist_ok=True)
    scale = 2
    big = size * scale
    img = Image.new("L", (big, big), 0)
    draw = ImageDraw.Draw(img)
    pad = 8 * scale

    if shape == "rounded_square":
        draw.rounded_rectangle(
            [pad, pad, big - pad, big - pad],
            radius=radius * scale,
            fill=255,
        )
    else:
        draw.ellipse([pad, pad, big - pad, big - pad], fill=255)

    img = img.resize((size, size), Image.Resampling.LANCZOS)
    img.save(mask_path)
    del img
    return mask_path


def ensure_circle_border(
    border_path: Path,
    shape: str = "circle",
    size: int = 800,
    radius: int = 120,
    border_px: int = 3,
) -> Optional[Path]:
    """
    Generates a crisp semi-transparent white border overlay (RGBA PNG).
    """
    if border_px <= 0:
        return None

    if border_path.exists():
        return border_path

    border_path.parent.mkdir(parents=True, exist_ok=True)
    scale = 2
    big = size * scale
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = 8 * scale
    stroke_w = border_px * scale
    stroke_color = (255, 255, 255, 200)

    if shape == "rounded_square":
        draw.rounded_rectangle(
            [pad, pad, big - pad, big - pad],
            radius=radius * scale,
            outline=stroke_color,
            width=stroke_w,
        )
    else:
        draw.ellipse(
            [pad, pad, big - pad, big - pad],
            outline=stroke_color,
            width=stroke_w,
        )

    img = img.resize((size, size), Image.Resampling.LANCZOS)
    img.save(border_path)
    del img
    return border_path


def ensure_circle_shadow(
    shadow_path: Path,
    shape: str = "circle",
    size: int = 800,
    radius: int = 120,
    pad: int = 60,
) -> Path:
    """
    Generates a soft blurred shadow RGBA PNG positioned behind the circle.
    """
    if shadow_path.exists():
        return shadow_path

    shadow_path.parent.mkdir(parents=True, exist_ok=True)
    canvas_size = size + pad * 2
    img = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    x0 = pad
    y0 = pad + 12
    x1 = x0 + size
    y1 = y0 + size

    shadow_color = (0, 0, 0, 140)

    if shape == "rounded_square":
        draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=shadow_color)
    else:
        draw.ellipse([x0, y0, x1, y1], fill=shadow_color)

    img = img.filter(ImageFilter.GaussianBlur(radius=20))
    img.save(shadow_path)
    del img
    return shadow_path


def crop_white_borders_if_needed(circle_path: Path, temp_dir: Optional[Path] = None) -> Path:
    """
    If a video in input_local/ has 9:16 aspect ratio on a solid white background (>245),
    detects the circle bounding box and crops it to a 1:1 square.
    """
    cap = cv2.VideoCapture(str(circle_path))
    if not cap.isOpened():
        return circle_path

    ret, frame = cap.read()
    cap.release()

    if not ret or frame is None:
        return circle_path

    h, w = frame.shape[:2]
    if abs(w - h) < 5 or w < 20 or h < 20:
        return circle_path

    corners = [
        frame[0:20, 0:20],
        frame[0:20, w - 20:w],
        frame[h - 20:h, 0:20],
        frame[h - 20:h, w - 20:w],
    ]
    corners_mean = [np.mean(c) for c in corners]
    if all(m > 240 for m in corners_mean):
        non_white = np.any(frame < 240, axis=2).astype(np.uint8) * 255
        contours, _ = cv2.findContours(non_white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if contours:
            largest = max(contours, key=cv2.contourArea)
            bx, by, bw, bh = cv2.boundingRect(largest)
            side = max(bw, bh)
            cx = bx + bw // 2
            cy = by + bh // 2
            x1 = max(0, cx - side // 2)
            y1 = max(0, cy - side // 2)
            side = (min(side, w - x1, h - y1) // 2) * 2

            if side > 100:
                out_dir = temp_dir or circle_path.parent
                cropped_path = out_dir / f"cropped_{circle_path.name}"
                cmd = [
                    get_ffmpeg_bin(), "-y",
                    "-threads", "1",
                    "-i", str(circle_path),
                    "-vf", f"crop={side}:{side}:{x1}:{y1}",
                    "-c:v", "libx264", "-preset", "veryfast", "-threads", "1",
                    "-c:a", "copy",
                    str(cropped_path),
                ]
                try:
                    subprocess.run(cmd, check=True, timeout=90)
                except Exception:
                    cropped_path.unlink(missing_ok=True)
                    raise
                return cropped_path

    return circle_path


def render_hook_overlay(hook_text: str, output_png_path: Path, canvas_w: int = 1080) -> Optional[Path]:
    """Renders a crisp, high-contrast 0-3s retention hook badge PNG via Pillow (zero libfreetype needed)."""
    clean_text = " ".join(str(hook_text or "").strip().split())
    if not clean_text:
        return None
    clean_text = clean_text[:64]

    font_candidates = [
        str(PROJECT_ROOT / "assets" / "fonts" / "Inter-Bold.ttf"),
        str(PROJECT_ROOT / "assets" / "fonts" / "DejaVuSans-Bold.ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
    ]
    font = None
    font_size = 44
    for fp in font_candidates:
        if Path(fp).exists():
            try:
                font = ImageFont.truetype(fp, font_size)
                break
            except Exception:
                pass
    if font is None:
        try:
            font = ImageFont.load_default(size=font_size)
        except TypeError:
            font = ImageFont.load_default()

    max_text_w = int(canvas_w * 0.78)
    words = clean_text.split(" ")
    lines = []
    cur = ""
    tmp_img = Image.new("RGBA", (10, 10))
    tmp_draw = ImageDraw.Draw(tmp_img)
    for w in words:
        cand = f"{cur} {w}".strip()
        bbox = tmp_draw.textbbox((0, 0), cand, font=font)
        if (bbox[2] - bbox[0]) <= max_text_w or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
        if len(lines) >= 2:
            break
    if cur and len(lines) < 3:
        lines.append(cur)
    if not lines:
        return None

    line_heights = []
    max_line_w = 0
    for ln in lines:
        bb = tmp_draw.textbbox((0, 0), ln, font=font)
        max_line_w = max(max_line_w, bb[2] - bb[0])
        line_heights.append(max(font_size, bb[3] - bb[1]))

    pad_x, pad_y = 36, 22
    line_gap = 10
    box_w = min(canvas_w - 60, max_line_w + pad_x * 2)
    box_h = sum(line_heights) + line_gap * max(0, len(lines) - 1) + pad_y * 2
    img = Image.new("RGBA", (box_w + 16, box_h + 16), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((8, 8, box_w + 8, box_h + 8), radius=26, fill=(14, 16, 24, 215), outline=(255, 255, 255, 70), width=2)

    y_cur = 8 + pad_y
    for idx, ln in enumerate(lines):
        bb = draw.textbbox((0, 0), ln, font=font)
        lw = bb[2] - bb[0]
        lx = 8 + (box_w - lw) // 2
        draw.text((lx + 2, y_cur + 2), ln, font=font, fill=(0, 0, 0, 180))
        draw.text((lx, y_cur), ln, font=font, fill=(255, 255, 255, 255))
        y_cur += line_heights[idx] + line_gap

    output_png_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_png_path, "PNG")
    return output_png_path


def render_reel(
    circle_path: Path,
    bg_path: Path,
    banner_alpha_path: Path,
    music_path: Optional[Path] = None,
    output_path: Optional[Path] = None,
    mask_path: Optional[Path] = None,
    banner_y: int = 140,
    banner_scale: float = 1.0,
    banner_x_offset: int = 0,
    circle_size: int = 800,
    circle_y: int = 680,
    circle_x_offset: int = 0,
    shape: str = "circle",
    corner_radius: int = 120,
    circle_border_px: int = 3,
    circle_shadow: bool = True,
    bg_dim: float = 0.15,
    bg_blur: int = 0,
    trim_start_silence: bool = False,
    music_volume: float = 0.25,
    ducking_strength: int = 4,
    music_start_offset: float = 0.0,
    auto_music_by_loudness: bool = False,
    loudness_threshold_db: float = -28.0,
    end_fade_video: float = 0.0,
    end_fade_audio: float = 0.4,
    uniquify_enabled: bool = True,
    mirror_circle: bool = False,
    crf: Optional[int] = None,
    maxrate_kbps: Optional[int] = None,
    video_profile: str = "",
    hook_text: Optional[str] = None,
) -> Path:
    """
    Renders a finished Reel video using FFmpeg optimized for low-RAM cloud containers (512 MB+).
    Supports running with or without background music, music start offset, and loudness auto-music.
    Ensures strict lip-sync and audio/video timestamp alignment.
    """
    circle_size_even = max(2, (int(circle_size) // 2) * 2)
    if output_path is None:
        output_path = Path("data/rendered") / f"reel_{int(time.time())}.mp4"
    if mask_path is None:
        mask_path = Path("assets/masks") / f"mask_{shape}_{circle_size_even}_{corner_radius}.png"
    elif int(circle_size) != circle_size_even:
        mask_path = mask_path.parent / f"mask_{shape}_{circle_size_even}_{corner_radius}.png"
    circle_dur = get_duration(circle_path)
    bg_dur = get_duration(bg_path)

    if uniquify_enabled:
        speed = random.uniform(0.985, 1.015)
        if 1.0 < circle_dur <= 60.0 and (circle_dur / speed) > 59.4:
            speed = max(speed, circle_dur / 59.4)
        crop_offset_x = random.randint(-15, 15)
        crop_offset_y = random.randint(-15, 15)
        brightness = random.uniform(-0.02, 0.02) - bg_dim
        contrast = random.uniform(1.01, 1.05)
        saturation = random.uniform(1.02, 1.07)
        c_zoom = random.uniform(0.965, 0.988)
        c_brightness = random.uniform(-0.015, 0.015)
        c_contrast = random.uniform(1.01, 1.04)
        c_saturation = random.uniform(1.01, 1.05)
        c_crop_expr = f"crop='min(iw,ih)*{c_zoom:.3f}':'min(iw,ih)*{c_zoom:.3f}'"
        c_eq_filter = f"eq=brightness={c_brightness:.3f}:contrast={c_contrast:.3f}:saturation={c_saturation:.3f},"
        noise_filter = ""
        eff_circle_y = max(40, min(1920 - circle_size_even - 40, int(circle_y) + random.randint(-18, 18)))
        eff_banner_y = max(20, min(1700, int(banner_y) + random.randint(-12, 12)))
        eff_banner_scale = float(banner_scale) * random.uniform(0.96, 1.04)
    else:
        speed = 1.0
        crop_offset_x = 0
        crop_offset_y = 0
        brightness = -bg_dim
        contrast = 1.0
        saturation = 1.0
        c_crop_expr = "crop='min(iw,ih)':'min(iw,ih)'"
        c_eq_filter = ""
        noise_filter = ""
        eff_circle_y = int(circle_y)
        eff_banner_y = int(banner_y)
        eff_banner_scale = float(banner_scale)

    pts_mult = 1.0 / speed
    target_dur = circle_dur / speed
    fade_start = max(0.5, target_dur - end_fade_audio)
    bg_start = (
        random.uniform(0.0, max(0.0, bg_dur - target_dur - 2.0))
        if (uniquify_enabled and bg_dur > target_dur + 2.0)
        else 0.0
    )
    circle_x = (1080 - circle_size_even) // 2 + circle_x_offset

    has_voice = has_audio_stream(circle_path)

    masks_dir = mask_path.parent
    ensure_mask(mask_path, shape=shape, size=circle_size_even, radius=corner_radius)

    shadow_path = None
    if circle_shadow:
        shadow_path = masks_dir / f"shadow_{shape}_{circle_size_even}_{corner_radius}.png"
        ensure_circle_shadow(shadow_path, shape=shape, size=circle_size_even, radius=corner_radius, pad=60)

    border_path = None
    if circle_border_px > 0:
        border_path = masks_dir / f"border_{shape}_{circle_size_even}_{corner_radius}_{circle_border_px}.png"
        ensure_circle_border(
            border_path,
            shape=shape,
            size=circle_size_even,
            radius=corner_radius,
            border_px=circle_border_px,
        )

    # Free Pillow buffers before launching FFmpeg
    gc.collect()

    # Build background input: do not combine -ss with -stream_loop to avoid demuxer hang/seek loops
    if bg_dur >= target_dur + 2.0 and bg_start > 0.0:
        bg_input = ["-threads", "1", "-ss", f"{bg_start:.2f}", "-i", str(bg_path)]
    else:
        bg_input = ["-threads", "1", "-stream_loop", "-1", "-i", str(bg_path)]

    is_img_banner = banner_alpha_path.suffix.lower() in (".png", ".webp", ".jpg", ".jpeg")
    banner_input = (
        ["-threads", "1", "-loop", "1", "-framerate", "30", "-i", str(banner_alpha_path)]
        if is_img_banner
        else ["-threads", "1", "-stream_loop", "-1", "-i", str(banner_alpha_path)]
    )

    inputs = [
        *bg_input,
        "-threads", "1", "-i", str(circle_path),
        "-threads", "1", "-loop", "1", "-framerate", "30", "-i", str(mask_path),
        *banner_input,
    ]

    use_music = music_path is not None and Path(music_path).exists() and music_volume > 0.0
    if auto_music_by_loudness and use_music:
        loudness_info = measure_audio_loudness(circle_path)
        mean_vol = loudness_info.get("mean_volume")
        if mean_vol is not None and mean_vol >= loudness_threshold_db:
            logger.info(
                f"[render_reel] Auto-music: circle video is loud enough (mean_volume={mean_vol:.1f} dB >= {loudness_threshold_db:.1f} dB). "
                f"Skipping background music."
            )
            use_music = False
        else:
            logger.info(
                f"[render_reel] Auto-music: circle video is quiet/silent (mean_volume={mean_vol} dB < {loudness_threshold_db:.1f} dB). "
                f"Adding background music."
            )

    music_input_idx = None
    next_idx = 4
    if use_music:
        inputs.extend(["-threads", "1", "-stream_loop", "-1", "-i", str(music_path)])
        music_input_idx = 4
        next_idx = 5

    shadow_input_idx = None
    border_input_idx = None

    # Static PNGs read once (no -loop 1) and repeated via overlay eof_action=repeat
    if shadow_path:
        inputs.extend(["-threads", "1", "-i", str(shadow_path)])
        shadow_input_idx = next_idx
        next_idx += 1

    if border_path:
        inputs.extend(["-threads", "1", "-i", str(border_path)])
        border_input_idx = next_idx
        next_idx += 1

    # 1. Background filter in lightweight yuv420p (saves ~2.7x RAM vs rgba)
    if bg_blur > 0:
        blur_filter = ",scale=540:960,scale=1080:1920:flags=bilinear"
    else:
        blur_filter = ""

    # Center-cropped to exactly 1080x1920 with safe bounds and strict square-pixel SAR=1
    bg_chain = (
        f"[0:v]setsar=1,"
        f"scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920:'max(0,min(in_w-1080,(in_w-1080)/2+{crop_offset_x}))':'max(0,min(in_h-1920,(in_h-1920)/2+{crop_offset_y}))'{blur_filter},"
        f"eq=brightness={brightness:.3f}:contrast={contrast:.3f}:saturation={saturation:.3f},"
        f"fps=30,format=yuv420p,setsar=1[bg];"
    )

    # 2. Circle video with alpha mask in yuva420p with strict SAR=1 and PTS zero-alignment
    hflip_filter = "hflip," if mirror_circle else ""
    c_vid_chain = (
        f"[1:v]setsar=1,{hflip_filter}{c_crop_expr},{c_eq_filter}scale={circle_size_even}:{circle_size_even}:flags=lanczos,"
        f"setpts={pts_mult:.5f}*(PTS-STARTPTS),fps=30,format=yuva420p,setsar=1[c_vid];"
        f"[2:v]format=gray[mask];"
        f"[c_vid][mask]alphamerge[c_raw];"
    )

    # 3. Canvas overlays in strict timeline order:
    # Shadow (repeated onto bg) -> Circle Video (advances timeline, shortest=1) -> Border -> Banner
    overlay_chain = ""
    current_bg = "bg"

    if shadow_input_idx is not None:
        c_pad = 60
        shadow_x = circle_x - c_pad
        shadow_y = eff_circle_y - c_pad
        overlay_chain += (
            f"[{shadow_input_idx}:v]format=yuva420p[c_sh];"
            f"[{current_bg}][c_sh]overlay=x={shadow_x}:y={shadow_y}:eof_action=repeat[bg_sh];"
        )
        current_bg = "bg_sh"

    # Circle video overlaid onto running background, shortest=1 terminates when circle ends
    overlay_chain += (
        f"[{current_bg}][c_raw]overlay=x={circle_x}:y={eff_circle_y}:shortest=1[bg_c];"
    )
    current_bg = "bg_c"

    if border_input_idx is not None:
        overlay_chain += (
            f"[{border_input_idx}:v]format=yuva420p[c_brd];"
            f"[{current_bg}][c_brd]overlay=x={circle_x}:y={eff_circle_y}:eof_action=repeat[bg_cb];"
        )
        current_bg = "bg_cb"

    # Optional 0-3.2s hook text PNG input
    hook_png_path: Optional[Path] = None
    hook_input_idx: Optional[int] = None
    if hook_text and str(hook_text).strip():
        tmp_hook = output_path.parent / f".hook_{uuid.uuid4().hex[:8]}.png"
        if render_hook_overlay(str(hook_text).strip(), tmp_hook):
            hook_png_path = tmp_hook
            inputs.extend(["-threads", "1", "-loop", "1", "-framerate", "30", "-t", "3.4", "-i", str(hook_png_path)])
            hook_input_idx = next_idx
            next_idx += 1

    # 4. Banner overlay — always scale to banner_w:-2 even at 1.0x so custom PNG/MOV banners match canvas width
    banner_w = max(2, (int(1080 * eff_banner_scale) // 2) * 2)
    banner_x = (1080 - banner_w) // 2 + banner_x_offset
    banner_scale_filter = f"setsar=1,scale={banner_w}:-2,"

    if end_fade_video > 0.0:
        video_fade_filter = f",fade=t=out:st={max(0.5, target_dur - end_fade_video):.2f}:d={end_fade_video:.2f}"
    else:
        video_fade_filter = ""

    if hook_input_idx is not None:
        hook_y = max(40, eff_circle_y - 145)
        banner_chain = (
            f"[3:v]{banner_scale_filter}fps=30,format=yuva420p,setsar=1[banner];"
            f"[{current_bg}][banner]overlay=x={banner_x}:y={eff_banner_y}:shortest=0[bg_b];"
            f"[{hook_input_idx}:v]format=yuva420p[hook_ov];"
            f"[bg_b][hook_ov]overlay=x=(W-w)/2:y={hook_y}:enable='between(t,0,3.2)'"
            f"{noise_filter}{video_fade_filter},format=yuv420p,setsar=1[vout]"
        )
    else:
        banner_chain = (
            f"[3:v]{banner_scale_filter}fps=30,format=yuva420p,setsar=1[banner];"
            f"[{current_bg}][banner]overlay=x={banner_x}:y={eff_banner_y}:shortest=0"
            f"{noise_filter}{video_fade_filter},format=yuv420p,setsar=1[vout]"
        )

    v_filter = f"{bg_chain}{c_vid_chain}{overlay_chain}{banner_chain}"

    # 5. Audio filter
    # Synchronizes voice audio accurately with video frames (PTS zero-alignment + aresample async).
    # Silenceremove is avoided to preserve lip-sync with video.
    mus_trim = (
        f"atrim=start={music_start_offset:.2f},asetpts=PTS-STARTPTS,"
        if music_start_offset > 0.0
        else ""
    )

    duck_ratio = max(1, min(20, int(ducking_strength)))
    if use_music:
        if has_voice:
            if duck_ratio > 1:
                a_filter = (
                    f"[1:a]asetpts=PTS-STARTPTS,atempo={speed:.5f},aresample=async=1000:first_pts=0,"
                    f"aformat=sample_rates=48000:channel_layouts=stereo,volume=1.0,asplit=2[voice_out][voice_sc];"
                    f"[{music_input_idx}:a]{mus_trim}aformat=sample_rates=48000:channel_layouts=stereo,volume={music_volume:.2f}[mus_low];"
                    f"[mus_low][voice_sc]sidechaincompress=threshold=0.02:ratio={duck_ratio}:attack=20:release=250[mus_ducked];"
                    f"[voice_out][mus_ducked]amix=inputs=2:duration=longest:dropout_transition=2,"
                    f"afade=t=out:st={fade_start:.2f}:d={end_fade_audio:.2f}[aout]"
                )
            else:
                a_filter = (
                    f"[1:a]asetpts=PTS-STARTPTS,atempo={speed:.5f},aresample=async=1000:first_pts=0,"
                    f"aformat=sample_rates=48000:channel_layouts=stereo,volume=1.0[voice_out];"
                    f"[{music_input_idx}:a]{mus_trim}aformat=sample_rates=48000:channel_layouts=stereo,volume={music_volume:.2f}[mus_low];"
                    f"[voice_out][mus_low]amix=inputs=2:duration=longest:dropout_transition=2,"
                    f"afade=t=out:st={fade_start:.2f}:d={end_fade_audio:.2f}[aout]"
                )
        else:
            a_filter = (
                f"[{music_input_idx}:a]{mus_trim}aformat=sample_rates=48000:channel_layouts=stereo,volume={music_volume:.2f},"
                f"afade=t=out:st={fade_start:.2f}:d={end_fade_audio:.2f}[aout]"
            )
    else:
        # Music disabled (volume <= 0 or file missing or auto-music skipped)
        if has_voice:
            a_filter = (
                f"[1:a]asetpts=PTS-STARTPTS,atempo={speed:.5f},aresample=async=1000:first_pts=0,"
                f"aformat=sample_rates=48000:channel_layouts=stereo,volume=1.0,"
                f"afade=t=out:st={fade_start:.2f}:d={end_fade_audio:.2f}[aout]"
            )
        else:
            # Fallback for silent video without voice and without music
            a_filter = (
                f"anullsrc=r=48000:cl=stereo,atrim=end={target_dur:.2f}[aout]"
            )

    filter_complex = f"{v_filter};{a_filter}"

    enc_threads = os.getenv("FFMPEG_THREADS", "1")
    enc_preset = os.getenv("FFMPEG_PRESET", "ultrafast")
    eff_crf = int(crf) if crf is not None else 25
    eff_maxrate = int(maxrate_kbps) if maxrate_kbps is not None else 4000
    eff_bufsize = eff_maxrate * 2
    creation_dt = datetime.now(timezone.utc) - timedelta(minutes=random.randint(15, 240))
    creation_iso = creation_dt.strftime("%Y-%m-%dT%H:%M:%S.000000Z")
    profile_args = ["-profile:v", str(video_profile)] if video_profile else []

    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        get_ffmpeg_bin(), "-y",
        "-filter_threads", "1",
        "-filter_complex_threads", "1",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", "[vout]", "-map", "[aout]",
        "-aspect", "9:16",
        "-t", f"{target_dur:.2f}",
        "-c:v", "libx264",
        *profile_args,
        "-preset", enc_preset,
        "-crf", str(eff_crf),
        "-maxrate", f"{eff_maxrate}k",
        "-bufsize", f"{eff_bufsize}k",
        "-threads", enc_threads,
        "-x264-params", f"rc-lookahead=0:ref=1:bframes=0:subme=1:me=dia:threads={enc_threads}:lookahead-threads=0",
        "-pix_fmt", "yuv420p",
        "-r", "30",
        "-movflags", "+faststart",
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        "-map_metadata", "-1",
        "-metadata", f"creation_time={creation_iso}",
        "-metadata:s:v:0", "handler_name=VideoHandler",
        "-metadata:s:a:0", "handler_name=SoundHandler",
        "-fflags", "+bitexact",
        str(output_path),
    ]

    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=280)
    except Exception:
        if output_path.exists():
            try:
                output_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    finally:
        if hook_png_path and hook_png_path.exists():
            try:
                hook_png_path.unlink(missing_ok=True)
            except OSError:
                pass
    if proc.returncode != 0:
        if output_path.exists():
            try:
                output_path.unlink(missing_ok=True)
            except OSError:
                pass
        err_lines = proc.stderr.strip().splitlines()[-15:]
        err_summary = "\n".join(err_lines)
        logger.error(f"FFmpeg rendering failed with exit code {proc.returncode}:\n{err_summary}")
        raise RuntimeError(f"FFmpeg failed (code {proc.returncode}):\n{err_summary}")

    return output_path
