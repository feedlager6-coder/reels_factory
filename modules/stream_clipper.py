"""Ultra-Budget Stream-to-Shorts Pipeline (Stage 1-4 CPU + Groq Whisper + YuNet).

Audit-hardened implementation:
1. DMCA `muted_segments` interval-merged boolean mask BEFORE audio/chat peak scoring.
2. True streaming Twitch `chat.json` -> compact `.jsonl.gz` (ijson) + deterministic blake2b user IDs.
3. Kick low-res (`160p30/360p30`) audio-only Opus extraction with proxy validation.
4. Separate per-candidate lossless `16 kHz mono FLAC` extraction + Pre-Groq silence gate.
5. Groq `whisper-large-v3-turbo` (`verbose_json`, `word` timestamps) + Fireworks fallback.
6. Libass-escaped `.ass` animated karaoke subtitle generator with silent gap sync & `fontsdir`.
7. Single-pass FFmpeg-piped OpenCV YuNet (`cv2.FaceDetectorYN`) speaker box estimation.
8. Telegram 50 MB dynamic bitrate ceiling calculator.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from modules.config import PROJECT_ROOT, get_ffmpeg_bin, get_logger
from modules.v2_security import (
    ALLOWED_HLS_SUFFIXES,
    build_safe_ytdlp_command,
    escape_ass_text,
    redact_secrets,
    validate_proxy_url,
    validate_public_https_url,
)

logger = get_logger("stream_clipper")

BOT_USERNAMES = frozenset({"nightbot", "streamelements", "fossabot", "moobot", "wizebot", "streamlabs", "botisimo"})
EMOTE_HYPE_TOKENS = ("kekw", "lul", "omegalul", "pog", "pepega", "monkaw", "lmao", "ахах", "ахха", "еба", "пизд", "жест", "ого", "wtf", "??", "!!")


def calc_telegram_safe_bitrate_kbps(duration_s: float, target_mb: float = 46.0, audio_kbps: int = 128) -> int:
    """Computes video maxrate_kbps so finished MP4 stays cleanly under Telegram Bot API 50 MB cap."""
    dur = max(1.0, float(duration_s))
    total_kbps = int((target_mb * 8192.0) / dur)
    return max(700, min(4400, total_kbps - int(audio_kbps)))


def _stable_user_hash(username: str) -> int:
    """Deterministic 32-bit unsigned chatter ID safe across Python restarts."""
    digest = hashlib.blake2b(username.encode("utf-8"), digest_size=4).digest()
    return int.from_bytes(digest, "big")


def build_kick_lowres_audio_command(
    ytdlp_bin: str,
    ffmpeg_bin: str,
    kick_vod_url: str,
    output_opus_path: Path,
    proxy_url: Optional[str] = None,
    resolve_dns: bool = True,
) -> List[str]:
    """Builds Kick VOD ingest command forcing lowest muxed rendition piped straight to 24k Opus."""
    extra_args: List[str] = [
        "--ffmpeg-location",
        ffmpeg_bin,
        "-f",
        "160p30/360p30/worst[ext=mp4]/worst",
        "--downloader",
        "ffmpeg",
        "--downloader-args",
        "ffmpeg_o:-vn -ac 1 -ar 16000 -c:a libopus -b:a 24k",
        "-o",
        str(output_opus_path),
    ]
    clean_proxy = validate_proxy_url(proxy_url)
    if clean_proxy:
        extra_args.extend(["--proxy", clean_proxy])
    return build_safe_ytdlp_command(ytdlp_bin, extra_args, kick_vod_url, resolve_dns=resolve_dns)


def build_exact_hls_window_cut_command(
    ffmpeg_bin: str,
    fresh_m3u8_url: str,
    start_s: float,
    duration_s: float,
    output_mp4: Path,
    resolve_dns: bool = True,
) -> List[str]:
    """Builds exact HLS window download command using `-t` duration and strict HTTPS/CDN validation."""
    ok, err = validate_public_https_url(
        fresh_m3u8_url,
        allowed_hosts=(),
        allowed_suffixes=ALLOWED_HLS_SUFFIXES,
        resolve_dns=resolve_dns,
    )
    if not ok:
        raise ValueError(f"Unsafe HLS URL rejected: {err}")
    pad_start = max(0.0, float(start_s) - 5.0)
    pad_dur = max(8.0, float(duration_s) + 10.0)
    return [
        ffmpeg_bin,
        "-y",
        "-protocol_whitelist",
        "https,tls,tcp,crypto",
        "-ss",
        f"{pad_start:.3f}",
        "-i",
        fresh_m3u8_url,
        "-t",
        f"{pad_dur:.3f}",
        "-c",
        "copy",
        "-avoid_negative_ts",
        "make_zero",
        str(output_mp4),
    ]


def build_candidate_flac_command(ffmpeg_bin: str, source_audio_path: Path, start_s: float, duration_s: float, output_flac_path: Path) -> List[str]:
    """Extracts an individual lossless 16 kHz mono FLAC segment so Groq word timestamps stay zero-anchored."""
    return [
        ffmpeg_bin,
        "-y",
        "-ss",
        f"{max(0.0, float(start_s)):.3f}",
        "-i",
        str(source_audio_path),
        "-t",
        f"{max(5.0, float(duration_s)):.3f}",
        "-vn",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "flac",
        str(output_flac_path),
    ]


def is_window_dmca_muted(start_s: float, end_s: float, muted_segments: List[Dict[str, float]], pad_s: float = 5.0, max_overlap_ratio: float = 0.15) -> bool:
    """Returns True if >15% of [start_s, end_s] overlaps merged muted segments (with +-5s pad)."""
    win_dur = max(0.1, end_s - start_s)
    intervals: List[Tuple[float, float]] = []
    for seg in muted_segments or []:
        raw_s = float(seg.get("offset", 0.0))
        dur = max(0.0, float(seg.get("duration", 0.0)))
        if dur <= 0.0:
            continue
        ms = max(0.0, raw_s - pad_s)
        me = raw_s + dur + pad_s
        intervals.append((ms, me))
    if not intervals:
        return False
    intervals.sort()
    merged: List[Tuple[float, float]] = [intervals[0]]
    for s, e in intervals[1:]:
        if s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))

    overlap = sum(max(0.0, min(end_s, e) - max(start_s, s)) for s, e in merged)
    return (overlap / win_dur) > max_overlap_ratio


def _iter_chat_comments_streaming(raw_chat_json_path: Path):
    """Incrementally yields comment objects via ijson (constant RAM even on large chat.json)."""
    first_char = ""
    with open(raw_chat_json_path, "rb") as f_peek:
        while True:
            b = f_peek.read(1)
            if not b:
                break
            ch = chr(b[0]) if b[0] < 128 else ""
            if ch and not ch.isspace():
                first_char = ch
                break

    try:
        import ijson
        item_path = "item" if first_char == "[" else "comments.item"
        with open(raw_chat_json_path, "rb") as f:
            for obj in ijson.items(f, item_path):
                yield obj
        return
    except ImportError:
        pass

    # Safe RAM-capped fallback when optional ijson is absent (e.g. minimal local venv)
    if raw_chat_json_path.stat().st_size > 64 * 1024 * 1024:
        raise RuntimeError("Для разбора chat.json >64 МБ установите ijson")
    data = json.loads(raw_chat_json_path.read_text(encoding="utf-8", errors="ignore"))
    comments = data.get("comments") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    for item in comments or []:
        yield item


def compress_twitch_chat_to_jsonl_gz(raw_chat_json_path: Path, output_gz_path: Path, unlink_raw: bool = True) -> int:
    """Streams TwitchDownloaderCLI chat.json into compact .jsonl.gz and immediately deletes raw JSON."""
    if not raw_chat_json_path.exists():
        raise FileNotFoundError(f"Missing chat file: {raw_chat_json_path}")
    written = 0
    output_gz_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(output_gz_path, "wt", encoding="utf-8") as gz:
        for c in _iter_chat_comments_streaming(raw_chat_json_path):
            if not isinstance(c, dict):
                continue
            raw_commenter = c.get("commenter")
            commenter = raw_commenter if isinstance(raw_commenter, dict) else {}
            uname = str(commenter.get("name") or c.get("author") or "").lower().strip()
            if not uname or uname in BOT_USERNAMES:
                continue
            body = str((c.get("message") or {}).get("body") if isinstance(c.get("message"), dict) else (c.get("body") or ""))
            low = body.lower().strip()
            if low.startswith("!") and not low.startswith("!clip"):
                continue
            ts_s = float(c.get("content_offset_seconds") or c.get("offset") or 0.0)
            emote_score = 1.0 + 0.5 * sum(1 for tok in EMOTE_HYPE_TOKENS if tok in low)
            rec = {"t": round(ts_s, 2), "u": _stable_user_hash(uname), "w": round(emote_score, 2)}
            gz.write(json.dumps(rec) + "\n")
            written += 1
    if unlink_raw:
        try:
            raw_chat_json_path.unlink()
        except Exception as e:
            logger.warning(f"Failed unlinking raw chat JSON {raw_chat_json_path}: {e}")
    return written


def detect_chat_velocity_peaks(
    gz_chat_path: Path,
    vod_duration_s: float,
    muted_segments: Optional[List[Dict[str, float]]] = None,
    bin_s: float = 10.0,
    hls_lag_rewind_s: float = 18.0,
    top_k: int = 8,
) -> List[Dict[str, Any]]:
    """Computes unique-chatter velocity per 10s bin, excludes DMCA mutes, and spaces peaks >=30s apart."""
    dur = float(vod_duration_s or 0.0)
    if dur < 15.0:
        return []
    num_bins = max(1, int(math.ceil(dur / bin_s)))
    unique_users: List[set] = [set() for _ in range(num_bins)]
    weights: List[float] = [0.0] * num_bins
    with gzip.open(gz_chat_path, "rt", encoding="utf-8") as gz:
        for line in gz:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
                t = float(item.get("t", -1.0))
                u = item.get("u")
                w = float(item.get("w", 1.0))
            except Exception:
                continue
            if t < 0.0 or t > dur + 30.0:
                continue
            idx = min(num_bins - 1, int(t // bin_s))
            unique_users[idx].add(u)
            weights[idx] += w

    scores = [
        len(unique_users[i]) * (1.0 + 0.1 * min(10.0, weights[i] / max(1, len(unique_users[i]))))
        for i in range(num_bins)
    ]
    mean_s = sum(scores) / len(scores) if scores else 0.0
    var_s = sum((x - mean_s) ** 2 for x in scores) / max(1, len(scores))
    std_s = max(0.5, math.sqrt(var_s))

    ranked = sorted(range(num_bins), key=lambda i: scores[i], reverse=True)
    candidates: List[Dict[str, Any]] = []
    for idx in ranked:
        if scores[idx] <= 0:
            break
        peak_t = idx * bin_s
        win_start = max(0.0, peak_t - hls_lag_rewind_s)
        win_end = min(dur, win_start + 45.0)
        if win_end - win_start < 15.0:
            continue
        if muted_segments and is_window_dmca_muted(win_start, win_end, muted_segments):
            continue
        if any(not (win_end <= c["start_s"] - 30.0 or win_start >= c["end_s"] + 30.0) for c in candidates):
            continue
        zscore = round((scores[idx] - mean_s) / std_s, 2)
        candidates.append(
            {
                "start_s": round(win_start, 2),
                "end_s": round(win_end, 2),
                "peak_chat_zscore": zscore,
                "unique_chatters_bin": len(unique_users[idx]),
                "peak_chat_cpm": int(len(unique_users[idx]) * (60.0 / bin_s)),
            }
        )
        if len(candidates) >= top_k:
            break
    return candidates


def pre_groq_silence_gate(audio_path: Path, min_mean_dbfs: float = -52.0) -> Tuple[bool, float]:
    """Returns (is_audible, mean_volume_db) via ffmpeg volumedetect so silent clips cost $0 on Groq."""
    if not audio_path.exists():
        return False, -99.0
    ffmpeg = get_ffmpeg_bin()
    cmd = [ffmpeg, "-i", str(audio_path), "-af", "volumedetect", "-f", "null", "-"]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20)
        m = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", res.stderr or "")
        if m:
            mean_db = float(m.group(1))
            return mean_db >= min_mean_dbfs, mean_db
    except Exception:
        pass
    return True, -30.0


def _call_whisper_provider(
    url: str,
    api_key: str,
    model_name: str,
    flac_path: Path,
    initial_prompt: str,
    language: str,
    timeout_s: int,
) -> Tuple[int, Dict[str, Any], str]:
    headers = {"Authorization": f"Bearer {api_key}"}
    data = [
        ("model", model_name),
        ("response_format", "verbose_json"),
        ("timestamp_granularities[]", "segment"),
        ("timestamp_granularities[]", "word"),
        ("language", language),
    ]
    if initial_prompt:
        data.append(("prompt", initial_prompt[:400]))
    with open(flac_path, "rb") as f:
        resp = requests.post(
            url,
            headers=headers,
            data=data,
            files={"file": (flac_path.name, f, "audio/flac")},
            timeout=timeout_s,
        )
    if resp.status_code == 200:
        return 200, resp.json(), ""
    return resp.status_code, {}, redact_secrets(f"HTTP {resp.status_code}: {resp.text[:250]}")


def transcribe_clip_groq(flac_path: Path, initial_prompt: str = "", language: str = "ru", timeout_s: int = 45) -> Dict[str, Any]:
    """Transcribes an individual 16kHz FLAC clip via Groq whisper-large-v3-turbo with Fireworks fallback."""
    if not flac_path.exists():
        return {"ok": False, "error": f"Файл {flac_path.name} не найден", "text": "", "words": [], "segments": []}
    is_audible, mean_db = pre_groq_silence_gate(flac_path)
    if not is_audible:
        return {"ok": False, "error": f"Сработала защита от тишины ({mean_db:.1f} dBFS)", "text": "", "words": [], "segments": []}

    providers = []
    groq_key = (os.getenv("GROQ_API_KEY") or "").strip()
    fw_key = (os.getenv("FIREWORKS_API_KEY") or "").strip()
    if groq_key:
        providers.append(("https://api.groq.com/openai/v1/audio/transcriptions", groq_key, "whisper-large-v3-turbo"))
    if fw_key:
        providers.append(("https://audio-turbo.us-virginia-1.direct.fireworks.ai/v1/audio/transcriptions", fw_key, "whisper-v3-turbo"))
    if not providers:
        return {"ok": False, "error": "Не задан GROQ_API_KEY / FIREWORKS_API_KEY", "text": "", "words": [], "segments": []}

    last_err = ""
    for url, key, model_name in providers:
        try:
            code, payload, err = _call_whisper_provider(url, key, model_name, flac_path, initial_prompt, language, timeout_s)
            if code == 200:
                words = payload.get("words") or []
                prev_end = 0.0
                for w in words:
                    w["start"] = max(prev_end, float(w.get("start", 0.0)))
                    w["end"] = max(w["start"] + 0.05, float(w.get("end", w["start"] + 0.1)))
                    prev_end = w["end"]
                return {
                    "ok": True,
                    "provider": model_name,
                    "text": str(payload.get("text") or "").strip(),
                    "words": words,
                    "segments": payload.get("segments") or [],
                }
            last_err = err
        except Exception as e:
            last_err = redact_secrets(str(e))
    return {"ok": False, "error": last_err, "text": "", "words": [], "segments": []}


def _fmt_ass_ts(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_karaoke_ass_subtitles(
    words: List[Dict[str, Any]],
    output_ass_path: Path,
    words_per_line: int = 3,
    highlight_hex: str = "#FF9F0A",
    font_name: str = "DejaVu Sans",
    speed_scale: float = 1.0,
) -> Path:
    """Generates escaped .ass karaoke subtitles with validated colors/fonts and inter-word gap compensation."""
    raw_hex = str(highlight_hex or "").strip().lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", raw_hex):
        raw_hex = "FF9F0A"
    ass_hi = f"&H00{raw_hex[4:6]}{raw_hex[2:4]}{raw_hex[0:2]}"
    safe_font = re.sub(r"[,;\r\n]", "", str(font_name or "DejaVu Sans")).strip() or "DejaVu Sans"
    scale = max(0.5, float(speed_scale or 1.0))

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{safe_font},72,&H00FFFFFF,{ass_hi},&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,4,2,2,80,80,440,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    clean_words = [w for w in (words or []) if str(w.get("word") or "").strip()]
    try:
        parsed_wpl = int(str(words_per_line or 3).split("-")[-1].strip())
    except ValueError:
        parsed_wpl = 3
    chunk_size = max(1, min(5, parsed_wpl))
    for i in range(0, len(clean_words), chunk_size):
        chunk = clean_words[i : i + chunk_size]
        t0 = float(chunk[0]["start"]) / scale
        t1 = float(chunk[-1]["end"]) / scale
        parts = []
        cursor = t0
        for w in chunk:
            ws = float(w["start"]) / scale
            we = max(ws + 0.05, float(w["end"]) / scale)
            gap_cs = int(round(max(0.0, ws - cursor) * 100))
            gap_tag = f"{{\\k{gap_cs}}}" if gap_cs > 0 else ""
            dur_cs = max(5, int(round((we - ws) * 100)))
            safe_w = escape_ass_text(str(w["word"]).strip().upper())
            parts.append(f"{gap_tag}{{\\kf{dur_cs}}}{safe_w}")
            cursor = we
        t1 = max(t1, cursor)
        lines.append(f"Dialogue: 0,{_fmt_ass_ts(t0)},{_fmt_ass_ts(t1)},Default,,0,0,0,,{' '.join(parts)}\n")

    output_ass_path.parent.mkdir(parents=True, exist_ok=True)
    output_ass_path.write_text("".join(lines), encoding="utf-8")
    return output_ass_path


def extract_2x2_jpeg_grid(video_slice_path: Path, output_jpeg_path: Path, duration_s: float = 40.0) -> Optional[Path]:
    """Generates a single lightweight 768x432 JPEG q=80 (258 Gemini tokens) from a local clip slice."""
    if not video_slice_path.exists():
        return None
    ffmpeg = get_ffmpeg_bin()
    fps_val = max(0.05, 4.0 / max(8.0, float(duration_s)))
    output_jpeg_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(video_slice_path),
        "-vf",
        f"fps={fps_val:.4f},scale=384:-2,tile=2x2",
        "-frames:v",
        "1",
        "-q:v",
        "4",
        str(output_jpeg_path),
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    if res.returncode == 0 and output_jpeg_path.exists():
        return output_jpeg_path
    return None


def estimate_speaker_center_piped(video_slice_path: Path, yunet_onnx_path: Optional[Path] = None) -> Tuple[float, float]:
    """Fast single-pass FFmpeg-piped OpenCV YuNet face center estimator (<1s on CPU, no H.264 seek)."""
    default_center = (0.5, 0.35)
    if not video_slice_path.exists():
        return default_center
    model_path = yunet_onnx_path or (PROJECT_ROOT / "assets" / "models" / "face_detection_yunet_2023mar.onnx")
    if not model_path.exists():
        return default_center
    try:
        import cv2
        import numpy as np

        ffmpeg = get_ffmpeg_bin()
        cmd = [
            ffmpeg,
            "-skip_frame",
            "nokey",
            "-i",
            str(video_slice_path),
            "-vf",
            "fps=0.67,scale=320:180",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "pipe:1",
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        frame_bytes = 320 * 180 * 3
        buf = res.stdout or b""
        if len(buf) < frame_bytes:
            return default_center
        detector = cv2.FaceDetectorYN.create(str(model_path), "", (320, 180), 0.7, 0.3, 5)
        xs: List[float] = []
        ys: List[float] = []
        for offset in range(0, len(buf) - frame_bytes + 1, frame_bytes):
            frame = np.frombuffer(buf[offset : offset + frame_bytes], dtype=np.uint8).reshape((180, 320, 3))
            _, faces = detector.detect(frame)
            if faces is not None and len(faces) > 0:
                x, y, w, h = faces[0][:4]
                xs.append(max(0.15, min(0.85, (x + w * 0.5) / 320.0)))
                ys.append(max(0.15, min(0.85, (y + h * 0.5) / 180.0)))
        if xs:
            return round(sum(xs) / len(xs), 3), round(sum(ys) / len(ys), 3)
    except Exception:
        pass
    return default_center
