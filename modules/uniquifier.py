import gc
import json
import os
import random
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from modules.config import PROJECT_ROOT, get_ffmpeg_bin, get_ffprobe_bin, get_logger
from modules.renderer import get_duration, get_video_dimensions, has_audio_stream

logger = get_logger("uniquifier")

TG_MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024  # Telegram Bot API getFile limit (20 MB)
TG_MAX_UPLOAD_BYTES = 50 * 1024 * 1024    # Telegram Bot API sendVideo limit (50 MB)
UNIQUIFIER_TMP_DIR = PROJECT_ROOT / "data" / "uniquifier_tmp"


def _parse_fps(raw_rate: Optional[str]) -> Optional[float]:
    """Parses ffprobe r_frame_rate/avg_frame_rate strings such as '30000/1001' or '30'."""
    if not raw_rate or not isinstance(raw_rate, str):
        return None
    s = raw_rate.strip()
    if not s or s == "0/0":
        return None
    try:
        if "/" in s:
            num_s, den_s = s.split("/", 1)
            den = float(den_s)
            if den <= 0:
                return None
            val = float(num_s) / den
        else:
            val = float(s)
        if 10.0 <= val <= 120.0:
            return val
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return None


def probe_video_stream_info(file_path: Path) -> Dict[str, Any]:
    """Probes effective display width/height (rotation-aware), duration, FPS, and audio presence."""
    duration = get_duration(file_path)
    has_audio = has_audio_stream(file_path)
    width = 0
    height = 0
    fps_val: Optional[float] = None
    rotation = 0

    cmd = [
        get_ffprobe_bin(),
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate:stream_tags=rotate:stream_side_data=rotation",
        "-of", "json",
        str(file_path),
    ]
    try:
        out = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE, timeout=20)
        payload = json.loads(out or "{}")
        streams = payload.get("streams") or []
        if streams and isinstance(streams[0], dict):
            st = streams[0]
            width = int(st.get("width") or 0)
            height = int(st.get("height") or 0)
            fps_val = _parse_fps(st.get("avg_frame_rate")) or _parse_fps(st.get("r_frame_rate"))
            rot_raw = (st.get("tags") or {}).get("rotate")
            if rot_raw is not None:
                try:
                    rotation = int(float(rot_raw))
                except (TypeError, ValueError):
                    pass
            for sd in st.get("side_data_list") or []:
                if isinstance(sd, dict) and sd.get("rotation") is not None:
                    try:
                        rotation = int(float(sd.get("rotation")))
                        break
                    except (TypeError, ValueError):
                        pass
    except Exception as e:
        logger.debug(f"Extended ffprobe stream info failed for {file_path}: {e}")

    if width <= 0 or height <= 0:
        width, height = get_video_dimensions(file_path)

    if abs(rotation) % 180 == 90 and width > 0 and height > 0:
        width, height = height, width

    width = max(2, int(width))
    height = max(2, int(height))
    even_w = max(2, (width // 2) * 2)
    even_h = max(2, (height // 2) * 2)
    target_fps = max(24, min(60, int(round(fps_val)))) if fps_val else 30

    return {
        "duration": float(duration),
        "width": width,
        "height": height,
        "even_width": even_w,
        "even_height": even_h,
        "has_audio": bool(has_audio),
        "fps": float(target_fps),
    }


def parse_silence_intervals(stderr_text: str, total_duration: float) -> List[Tuple[float, float]]:
    """Parses FFmpeg silencedetect log lines into (start, end) intervals."""
    intervals: List[Tuple[float, float]] = []
    open_start: Optional[float] = None
    for line in (stderr_text or "").splitlines():
        m_start = re.search(r"silence_start:\s*([-+]?\d+(?:\.\d+)?)", line)
        if m_start:
            val = max(0.0, float(m_start.group(1)))
            open_start = val
            continue
        m_end = re.search(r"silence_end:\s*([-+]?\d+(?:\.\d+)?)", line)
        if m_end:
            end_val = min(total_duration, max(0.0, float(m_end.group(1))))
            start_val = open_start if open_start is not None else 0.0
            if end_val > start_val:
                intervals.append((start_val, end_val))
            open_start = None
    if open_start is not None and total_duration > open_start:
        intervals.append((open_start, total_duration))
    return intervals


def detect_edge_trim_bounds(
    file_path: Path,
    duration: float,
    has_audio: bool,
    noise_db: str = "-38dB",
    min_silence_d: float = 0.35,
) -> Tuple[float, float]:
    """
    Detects leading and trailing dead silence without cutting speech.
    Protects short clips (<= 3s) and completely silent videos from over-trimming.
    Returns (trim_start, trim_end).
    """
    if not has_audio or duration <= 3.0:
        return 0.0, float(duration)

    cmd = [
        get_ffmpeg_bin(),
        "-hide_banner",
        "-nostats",
        "-threads", "1",
        "-i", str(file_path),
        "-vn",
        "-af", f"silencedetect=noise={noise_db}:d={min_silence_d:.2f}",
        "-f", "null",
        "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0:
            return 0.0, float(duration)
    except Exception as e:
        logger.warning(f"Silence detection failed for {file_path}: {e}")
        return 0.0, float(duration)

    intervals = parse_silence_intervals(proc.stderr, duration)
    if not intervals:
        return 0.0, float(duration)

    lead_pad = 0.08
    tail_pad = 0.12
    trim_start = 0.0
    trim_end = float(duration)

    first_start, first_end = intervals[0]
    if first_start <= 0.15:
        cand_start = max(0.0, first_end - lead_pad)
        if cand_start >= 0.15:
            trim_start = cand_start

    last_start, last_end = intervals[-1]
    if last_end >= duration - 0.20:
        cand_end = min(float(duration), last_start + tail_pad)
        if (duration - cand_end) >= 0.15:
            trim_end = cand_end

    # Safety guards: never cut down below 2.0s or leave an empty/all-silent slice
    if (trim_end - trim_start) < 2.0:
        return 0.0, float(duration)

    return round(trim_start, 3), round(trim_end, 3)


def build_atempo_chain(factor: float) -> str:
    """Builds a valid chained FFmpeg atempo filter expression supporting values outside 0.5..2.0."""
    val = max(0.1, float(factor))
    parts: List[str] = []
    while val > 2.0:
        parts.append("atempo=2.0")
        val /= 2.0
    while val < 0.5:
        parts.append("atempo=0.5")
        val /= 0.5
    parts.append(f"atempo={val:.5f}")
    return ",".join(parts)


def build_uniquify_params(
    width: int,
    height: int,
    trimmed_duration: float,
    has_audio: bool,
    fps: float = 30.0,
    rng: Optional[random.Random] = None,
) -> Dict[str, Any]:
    """Generates randomized soft visual & audio parameters per video/run."""
    gen = rng if rng is not None else random.Random()
    out_w = max(2, (int(width) // 2) * 2)
    out_h = max(2, (int(height) // 2) * 2)

    # Subtle zoom in 1.015..1.045 cropped smoothly and returned cleanly to exact even target dimensions
    zoom = gen.uniform(1.015, 1.045)
    crop_w = max(2, (int(out_w / zoom) // 2) * 2)
    crop_h = max(2, (int(out_h / zoom) // 2) * 2)
    max_dx = max(0, out_w - crop_w)
    max_dy = max(0, out_h - crop_h)
    crop_x = gen.randint(0, max_dx)
    crop_y = gen.randint(0, max_dy)

    brightness = gen.uniform(-0.025, 0.025)
    contrast = gen.uniform(0.97, 1.03)
    saturation = gen.uniform(0.97, 1.05)
    noise_alls = gen.randint(2, 4)

    # Slight tempo tweak in 0.985..1.015 avoiding neutral 1.000
    low_band, high_band = gen.choice([(0.985, 0.996), (1.004, 1.015)])
    tempo = gen.uniform(low_band, high_band)

    # Subtle pitch shift ±0.4%..±1.2% with compensated atempo so lip-sync matches video setpts
    p_low, p_high = gen.choice([(0.988, 0.996), (1.004, 1.012)])
    pitch_factor = gen.uniform(p_low, p_high) if has_audio else 1.0
    atempo_factor = tempo / pitch_factor if has_audio else tempo
    atempo_chain = build_atempo_chain(atempo_factor)

    target_fps = max(24, min(60, int(round(fps or 30))))

    expected_out_dur = max(1.0, float(trimmed_duration) / tempo)
    # Keep total bitrate under Telegram 50 MB upload cap (45 MB safe budget)
    budget_total_kbps = int((45 * 8 * 1024) / expected_out_dur)
    video_maxrate_kbps = max(500, min(4000, budget_total_kbps - (160 if has_audio else 0)))
    bufsize_kbps = video_maxrate_kbps * 2
    crf = 24 if video_maxrate_kbps >= 2000 else 27

    return {
        "out_w": out_w,
        "out_h": out_h,
        "zoom": round(zoom, 4),
        "crop_w": crop_w,
        "crop_h": crop_h,
        "crop_x": crop_x,
        "crop_y": crop_y,
        "brightness": round(brightness, 4),
        "contrast": round(contrast, 4),
        "saturation": round(saturation, 4),
        "noise_alls": noise_alls,
        "tempo": round(tempo, 5),
        "pitch_factor": round(pitch_factor, 5),
        "atempo_factor": round(atempo_factor, 5),
        "atempo_chain": atempo_chain,
        "target_fps": target_fps,
        "video_maxrate_kbps": video_maxrate_kbps,
        "bufsize_kbps": bufsize_kbps,
        "crf": crf,
    }


def _build_ffmpeg_command(
    input_path: Path,
    output_path: Path,
    has_audio: bool,
    trim_start: float,
    trim_end: float,
    duration: float,
    params: Dict[str, Any],
    crf_override: Optional[int] = None,
    maxrate_override: Optional[int] = None,
) -> List[str]:
    """Constructs the low-RAM FFmpeg command for video uniquification & normalization."""
    needs_trim = trim_start > 0.0 or trim_end < (duration - 0.05)
    v_trim = f"trim=start={trim_start:.3f}:end={trim_end:.3f}," if needs_trim else ""
    a_trim = f"atrim=start={trim_start:.3f}:end={trim_end:.3f}," if needs_trim else ""

    pts_mult = 1.0 / params["tempo"]
    v_filter = (
        f"[0:v]{v_trim}setsar=1,"
        f"crop={params['out_w']}:{params['out_h']}:(iw-ow)/2:(ih-oh)/2,"
        f"crop={params['crop_w']}:{params['crop_h']}:{params['crop_x']}:{params['crop_y']},"
        f"scale={params['out_w']}:{params['out_h']}:flags=lanczos,"
        f"eq=brightness={params['brightness']:.4f}:contrast={params['contrast']:.4f}:saturation={params['saturation']:.4f},"
        f"noise=alls={params['noise_alls']}:allf=t+u,"
        f"setpts={pts_mult:.5f}*(PTS-STARTPTS),"
        f"fps={params['target_fps']},format=yuv420p,setsar=1[vout]"
    )

    map_args = ["-map", "[vout]"]
    audio_enc_args: List[str] = []
    if has_audio:
        a_filter = (
            f"[0:a]{a_trim}asetpts=PTS-STARTPTS,"
            f"aresample=48000,asetrate=48000*{params['pitch_factor']:.5f},aresample=48000,"
            f"{params['atempo_chain']},"
            f"loudnorm=I=-16:TP=-1.5:LRA=11,"
            f"aresample=async=1000:first_pts=0,"
            f"aformat=sample_rates=48000:channel_layouts=stereo[aout]"
        )
        filter_complex = f"{v_filter};{a_filter}"
        map_args.extend(["-map", "[aout]"])
        audio_enc_args = ["-c:a", "aac", "-b:a", "160k", "-ar", "48000"]
    else:
        filter_complex = v_filter
        audio_enc_args = ["-an"]

    enc_threads = os.getenv("FFMPEG_THREADS", "1")
    enc_preset = os.getenv("FFMPEG_PRESET", "ultrafast")
    crf = crf_override if crf_override is not None else params["crf"]
    maxrate_k = maxrate_override if maxrate_override is not None else params["video_maxrate_kbps"]
    bufsize_k = maxrate_k * 2

    return [
        get_ffmpeg_bin(), "-y",
        "-filter_threads", "1",
        "-filter_complex_threads", "1",
        "-threads", "1",
        "-i", str(input_path),
        "-filter_complex", filter_complex,
        *map_args,
        "-c:v", "libx264",
        "-preset", enc_preset,
        "-crf", str(crf),
        "-maxrate", f"{maxrate_k}k",
        "-bufsize", f"{bufsize_k}k",
        "-threads", enc_threads,
        "-x264-params", f"rc-lookahead=0:ref=1:bframes=0:subme=1:me=dia:threads={enc_threads}:lookahead-threads=0",
        "-pix_fmt", "yuv420p",
        "-r", str(params["target_fps"]),
        "-movflags", "+faststart",
        *audio_enc_args,
        "-map_metadata", "-1",
        "-map_chapters", "-1",
        str(output_path),
    ]


def uniquify_video(
    input_path: Path,
    output_path: Path,
    rng: Optional[random.Random] = None,
) -> Dict[str, Any]:
    """
    Runs full single-pass uniquification + edge silence trimming + container normalization.
    Respects low-RAM container limits and returns summary metadata + output path.
    """
    if not input_path.exists() or input_path.stat().st_size == 0:
        raise FileNotFoundError(f"Входной видеофайл не найден или пуст: {input_path}")

    info = probe_video_stream_info(input_path)
    duration = info["duration"]
    if duration <= 0.2:
        raise ValueError(f"Видео слишком короткое для обработки ({duration:.2f}с)")

    trim_start, trim_end = detect_edge_trim_bounds(input_path, duration=duration, has_audio=info["has_audio"])
    trimmed_dur = max(0.2, trim_end - trim_start)
    params = build_uniquify_params(
        width=info["even_width"],
        height=info["even_height"],
        trimmed_duration=trimmed_dur,
        has_audio=info["has_audio"],
        fps=info["fps"],
        rng=rng,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    gc.collect()

    cmd = _build_ffmpeg_command(
        input_path=input_path,
        output_path=output_path,
        has_audio=info["has_audio"],
        trim_start=trim_start,
        trim_end=trim_end,
        duration=duration,
        params=params,
    )

    logger.info(
        f"[uniquify] Start {input_path.name}: {info['even_width']}x{info['even_height']} "
        f"trim=[{trim_start:.2f}..{trim_end:.2f}/{duration:.2f}s] zoom={params['zoom']} "
        f"tempo={params['tempo']} pitch={params['pitch_factor']} noise={params['noise_alls']}"
    )

    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=280)
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg error (code {proc.returncode}): {proc.stderr[-600:]}")
    except Exception:
        output_path.unlink(missing_ok=True)
        raise

    if not output_path.exists() or output_path.stat().st_size < 1024:
        output_path.unlink(missing_ok=True)
        raise RuntimeError("FFmpeg завершил работу, но итоговый MP4 файл пуст или повреждён.")

    # Compact fallback if output somehow exceeded Telegram's 50 MB upload cap
    if output_path.stat().st_size > TG_MAX_UPLOAD_BYTES:
        logger.warning(f"[uniquify] Output {output_path.stat().st_size} bytes exceeds 50MB; running compact re-pass")
        compact_maxrate = max(450, min(1600, int(params["video_maxrate_kbps"] * 0.55)))
        compact_tmp = output_path.with_name(f".tmp_compact_{output_path.name}")
        compact_cmd = _build_ffmpeg_command(
            input_path=input_path,
            output_path=compact_tmp,
            has_audio=info["has_audio"],
            trim_start=trim_start,
            trim_end=trim_end,
            duration=duration,
            params=params,
            crf_override=29,
            maxrate_override=compact_maxrate,
        )
        try:
            proc2 = subprocess.run(compact_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=280)
            if proc2.returncode == 0 and compact_tmp.exists() and 1024 <= compact_tmp.stat().st_size <= TG_MAX_UPLOAD_BYTES:
                os.replace(compact_tmp, output_path)
            else:
                compact_tmp.unlink(missing_ok=True)
                raise ValueError("Готовый файл превышает лимит Telegram 50 МБ — отправьте более короткое видео.")
        except Exception:
            compact_tmp.unlink(missing_ok=True)
            output_path.unlink(missing_ok=True)
            raise

    out_dur = trimmed_dur / params["tempo"]
    try:
        out_dur = get_duration(output_path)
    except Exception:
        pass

    return {
        "output_path": output_path,
        "input_duration": duration,
        "output_duration": round(float(out_dur), 2),
        "trimmed_start": trim_start,
        "trimmed_end": trim_end,
        "width": params["out_w"],
        "height": params["out_h"],
        "has_audio": info["has_audio"],
        "size_bytes": output_path.stat().st_size,
        "params": params,
    }


def cleanup_uniquifier_job_dir(job_dir: Optional[Path]) -> None:
    """Safely removes a per-job uniquifier temporary directory."""
    if job_dir and job_dir.exists():
        shutil.rmtree(job_dir, ignore_errors=True)
