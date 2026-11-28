import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Tuple
import cv2
import numpy as np
from PIL import Image, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import get_ffmpeg_bin, get_ffprobe_bin, load_config


def detect_banner_bounds(input_banner: Path, num_samples: int = 20) -> Tuple[int, int]:
    """
    Samples frames across the video, filters out green background (HSV chroma range),
    and finds the overall y_min and y_max of non-green banner elements.
    """
    cap = cv2.VideoCapture(str(input_banner))
    if not cap.isOpened():
        print(f"⚠️ Could not open {input_banner} for bounds detection, using defaults.")
        return 0, 750

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if total_frames <= 0:
        cap.release()
        return 0, 750

    y_mins = []
    y_maxs = []

    for i in range(num_samples):
        frame_idx = int(total_frames * (i + 0.5) / num_samples)
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ret, frame = cap.read()
        if not ret or frame is None:
            continue

        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        green_mask = cv2.inRange(hsv, (35, 60, 60), (85, 255, 255))
        non_green = (green_mask == 0)
        y_indices = np.where(non_green)[0]

        if len(y_indices) > 50:
            y_mins.append(int(np.min(y_indices)))
            y_maxs.append(int(np.max(y_indices)))

    cap.release()

    if not y_maxs:
        return 0, 750

    return min(y_mins), max(y_maxs)


def detect_green_hex(input_banner: Path, max_y: int = 800, num_samples: int = 6) -> str:
    """
    Samples green background pixels inside the top banner region and returns
    the midpoint RGB hex color (0xRRGGBB) so RGB colorkey removes all green shades cleanly.
    """
    cap = cv2.VideoCapture(str(input_banner))
    if not cap.isOpened():
        return "0x00D800"

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if total_frames <= 0:
        cap.release()
        return "0x00D800"

    samples = []
    for i in range(num_samples):
        frame_idx = int(total_frames * (i + 0.5) / num_samples)
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ret, frame = cap.read()
        if not ret or frame is None:
            continue

        roi = frame[:min(max_y, frame.shape[0]), :]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        green_mask = cv2.inRange(hsv, (35, 80, 80), (85, 255, 255))
        green_bgr = roi[green_mask > 0]
        if len(green_bgr) > 200:
            # Subsample to keep RAM tiny
            step = max(1, len(green_bgr) // 1000)
            samples.append(green_bgr[::step])

    cap.release()

    if not samples:
        return "0x00D800"

    all_bgr = np.vstack(samples)
    # Midpoint between 10th and 90th percentile covers two-tone green evenly
    p10 = np.percentile(all_bgr, 10, axis=0)
    p90 = np.percentile(all_bgr, 90, axis=0)
    mid_bgr = ((p10 + p90) / 2.0).astype(int)
    b, g, r = int(mid_bgr[0]), int(mid_bgr[1]), int(mid_bgr[2])
    return f"0x{r:02X}{g:02X}{b:02X}"


def get_video_duration(file_path: Path) -> float:
    cmd = [
        get_ffprobe_bin(),
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(file_path),
    ]
    return float(subprocess.check_output(cmd, text=True).strip())


def prep_banner(
    input_banner: Path,
    output_alpha: Path,
    color: str = "auto",
    similarity: float = 0.28,
    blend: float = 0.04,
    crop_height: int = 0,
    test_frame: bool = False,
    preview_path: Path = PROJECT_ROOT / "data" / "banner_test_preview.png",
    duration: float = 14.0,
) -> None:
    ffmpeg_bin = get_ffmpeg_bin()

    if not input_banner.exists():
        raise FileNotFoundError(f"Input banner not found: {input_banner}")

    output_alpha.parent.mkdir(parents=True, exist_ok=True)

    # 1. Automatic bounds detection
    if crop_height <= 0:
        print("🔍 Detecting banner bounds across video frames via OpenCV...")
        y_min, y_max = detect_banner_bounds(input_banner, num_samples=20)
        detected_height = y_max + 20
        crop_height = max(750, detected_height)
        if crop_height % 2 != 0:
            crop_height += 1
        print(f"   Detected content: y_min={y_min}, y_max={y_max}. Auto crop_height = {crop_height}px")

    # 2. Automatic exact green detection for crisp RGB colorkey
    if not color or color.lower() == "auto":
        key_color = detect_green_hex(input_banner, max_y=crop_height)
    else:
        key_color = color

    print(f"🎬 Preparing banner (RGB colorkey): {input_banner} -> {output_alpha}")
    print(f"   Color: {key_color}, Similarity: {similarity}, Blend: {blend}, Crop height: {crop_height}px, Duration: {duration}s")

    cmd = [
        ffmpeg_bin, "-y",
        "-threads", "1",
        "-filter_threads", "1",
    ]
    if duration > 0:
        cmd.extend(["-t", f"{duration:.2f}"])

    tmp_alpha = output_alpha.with_name(f".tmp_{output_alpha.stem}.mov")
    cmd.extend([
        "-i", str(input_banner),
        "-vf", (
            f"fps=30,"
            f"scale=1080:1920:force_original_aspect_ratio=decrease,"
            f"pad=1080:1920:(ow-iw)/2:(oh-ih)/2:{key_color},"
            f"format=rgba,"
            f"colorkey={key_color}:{similarity}:{blend},"
            f"despill=green:mix=0.5:expand=0,"
            f"crop=1080:{crop_height}:0:0,"
            f"format=argb"
        ),
        "-c:v", "qtrle",
        "-threads", "1",
        "-r", "30",
        "-an",
        str(tmp_alpha),
    ])

    try:
        subprocess.run(cmd, check=True, timeout=180)
        os.replace(tmp_alpha, output_alpha)
    except Exception:
        if tmp_alpha.exists():
            try:
                tmp_alpha.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    print(f"✅ Transparent banner created: {output_alpha}")

    if test_frame:
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        print(f"🖼 Generating 2x2 preview grid on gray background: {preview_path}")

        dur = get_video_duration(output_alpha)
        sample_ratios = [0.10, 0.35, 0.65, 0.85]
        quadrant_images = []

        temp_dir = preview_path.parent / "temp_banner_frames"
        temp_dir.mkdir(parents=True, exist_ok=True)

        for idx, ratio in enumerate(sample_ratios):
            ts = dur * ratio
            single_frame = temp_dir / f"frame_{idx}.png"

            test_cmd = [
                ffmpeg_bin, "-y",
                "-threads", "1",
                "-f", "lavfi", "-i", "color=c=0x808080:s=1080x1920:d=1",
                "-ss", f"{ts:.2f}",
                "-i", str(output_alpha),
                "-filter_complex", "[0:v][1:v]overlay=x=0:y=0:shortest=1[out]",
                "-map", "[out]",
                "-vframes", "1",
                str(single_frame),
            ]
            subprocess.run(test_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

            img = Image.open(single_frame)
            draw = ImageDraw.Draw(img)
            tag = f"Time: {ts:.1f}s ({int(ratio*100)}%)"
            draw.rectangle([20, 20, 340, 70], fill=(0, 0, 0, 180))
            draw.text((35, 30), tag, fill=(255, 255, 255))

            quadrant_images.append(img.resize((540, 960), Image.Resampling.LANCZOS))

        grid = Image.new("RGB", (1080, 1920), (30, 30, 30))
        grid.paste(quadrant_images[0], (0, 0))
        grid.paste(quadrant_images[1], (540, 0))
        grid.paste(quadrant_images[2], (0, 960))
        grid.paste(quadrant_images[3], (540, 960))

        draw_grid = ImageDraw.Draw(grid)
        draw_grid.line([(540, 0), (540, 1920)], fill=(80, 80, 80), width=4)
        draw_grid.line([(0, 960), (1080, 960)], fill=(80, 80, 80), width=4)

        grid.save(preview_path, "PNG")
        print(f"✅ 2x2 Preview saved: {preview_path}")

        for f in temp_dir.glob("*.png"):
            try:
                f.unlink()
            except Exception:
                pass
        try:
            temp_dir.rmdir()
        except Exception:
            pass


def main():
    parser = argparse.ArgumentParser(description="Extract green screen banner to QuickTime Animation (qtrle) with alpha channel.")
    parser.add_argument("--input", type=str, default=None, help="Path to input banner (green screen)")
    parser.add_argument("--output", type=str, default=None, help="Path to output alpha MOV")
    parser.add_argument("--color", type=str, default="auto", help="RGB key color (hex like 0x00D800 or 'auto')")
    parser.add_argument("--similarity", type=float, default=0.28, help="RGB colorkey similarity threshold")
    parser.add_argument("--blend", type=float, default=0.04, help="RGB colorkey blend threshold")
    parser.add_argument("--crop-height", type=int, default=0, help="Banner crop height (0 for auto-detect, >=750)")
    parser.add_argument("--test-frame", action="store_true", help="Generate 2x2 test preview PNG on gray background")

    args = parser.parse_args()

    cfg = load_config()
    paths = cfg.get("paths", {})

    if args.input:
        in_path = Path(args.input)
    else:
        configured = PROJECT_ROOT / paths.get("banner_raw", "assets/banner_green.mp4")
        if configured.exists():
            in_path = configured
        elif (PROJECT_ROOT / "assets" / "banner_green.mov").exists():
            in_path = PROJECT_ROOT / "assets" / "banner_green.mov"
        elif (PROJECT_ROOT / "Баннер на зеленом фоне.mov").exists():
            in_path = PROJECT_ROOT / "Баннер на зеленом фоне.mov"
        else:
            in_path = configured

    if args.output:
        out_path = Path(args.output)
    else:
        out_path = PROJECT_ROOT / paths.get("banner_alpha", "assets/banner_alpha.mov")

    prep_banner(
        input_banner=in_path,
        output_alpha=out_path,
        color=args.color,
        similarity=args.similarity,
        blend=args.blend,
        crop_height=args.crop_height,
        test_frame=args.test_frame,
    )


if __name__ == "__main__":
    main()
