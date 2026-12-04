import json
import os
import random
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from PIL import Image

from modules.config import get_ffmpeg_bin, get_ffprobe_bin, load_config
from modules.renderer import get_duration, get_video_dimensions


class QAFailureError(Exception):
    pass


def check_technical_quality(video_path: Path) -> Tuple[bool, str]:
    """
    Step 1 (Free / Always On):
    - Resolution 1080x1920
    - File size < 50 MB
    - Duration 3 - 85 seconds
    - Volume > -45 dB (volumedetect)
    - No solid black screen (blackdetect)
    """
    if not video_path.exists():
        return False, f"File does not exist: {video_path}"

    # 1. File size (< 50MB)
    size_mb = video_path.stat().st_size / (1024 * 1024)
    if size_mb > 50.0:
        return False, f"File size too large: {size_mb:.2f} MB (limit 50 MB)"

    # 2. Dimensions (1080x1920)
    try:
        w, h = get_video_dimensions(video_path)
        if (w, h) != (1080, 1920):
            return False, f"Invalid resolution: {w}x{h} (required 1080x1920)"
    except Exception as e:
        return False, f"Failed to probe video dimensions: {e}"

    # 3. Duration (3 - 85 sec for Reels API; production collector enforces 6-58s)
    try:
        dur = get_duration(video_path)
        if not (3.0 <= dur <= 85.0):
            return False, f"Invalid duration: {dur:.2f}s (allowed 3-85s)"
    except Exception as e:
        return False, f"Failed to probe duration: {e}"

    # 4. Volume check (volumedetect)
    ffmpeg_bin = get_ffmpeg_bin()
    cmd_vol = [
        ffmpeg_bin, "-y",
        "-threads", "1",
        "-i", str(video_path),
        "-af", "volumedetect",
        "-vn", "-sn", "-dn",
        "-f", "null", "-",
    ]
    try:
        res = subprocess.run(cmd_vol, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
        if res.returncode != 0:
            return False, f"Volume check ffmpeg error (code {res.returncode})"
        # Parse mean_volume including digital silence (-inf dB)
        match = re.search(r"mean_volume:\s*(-inf|-?[\d\.]+)\s*dB", res.stderr)
        if match:
            val_str = match.group(1)
            if val_str == "-inf":
                return False, "Audio completely silent: mean_volume is -inf dB (limit > -45 dB)"
            mean_vol = float(val_str)
            if mean_vol < -45.0:
                return False, f"Audio too quiet: mean_volume is {mean_vol:.1f} dB (limit > -45 dB)"
    except Exception as e:
        return False, f"Volume check failed: {e}"

    # 5. Black screen check (blackdetect)
    cmd_black = [
        ffmpeg_bin, "-y",
        "-threads", "1",
        "-i", str(video_path),
        "-vf", "blackdetect=d=3:pix_th=0.10",
        "-an",
        "-f", "null", "-",
    ]
    try:
        res = subprocess.run(cmd_black, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
        if res.returncode != 0:
            return False, f"Black screen check ffmpeg error (code {res.returncode})"
        # Look for black_duration
        durations = re.findall(r"black_duration:\s*([\d\.]+)", res.stderr)
        for bd in durations:
            if float(bd) > (dur * 0.5):
                return False, f"Solid black screen detected: duration {bd}s"
    except Exception as e:
        return False, f"Black screen check failed: {e}"

    return True, "Technical QA passed"


def generate_frame_grid_2x2(video_path: Path, output_image_path: Path) -> Path:
    """Extracts 4 frames covering opening hook (0-3s), middle, and ending payoff into a 2x2 grid."""
    import tempfile
    ffmpeg_bin = get_ffmpeg_bin()
    dur = get_duration(video_path)
    safe_max_ts = max(0.0, dur - 0.5)
    raw_ts = (
        min(0.6, dur * 0.10),
        min(2.5, dur * 0.28),
        dur * 0.55,
        max(0.5, dur - 0.8),
    )
    timestamps = [max(0.0, min(t, safe_max_ts)) for t in raw_ts]

    output_image_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp_frames_dir:
        temp_frames = []
        for i, ts in enumerate(timestamps):
            tmp_frame = Path(tmp_frames_dir) / f"frame_{i}.jpg"
            cmd = [
                ffmpeg_bin, "-y",
                "-threads", "1",
                "-ss", f"{ts:.2f}",
                "-i", str(video_path),
                "-vframes", "1",
                "-q:v", "2",
                str(tmp_frame),
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=25)
            if not tmp_frame.exists():
                raise FileNotFoundError(f"FFmpeg produced no frame at {ts:.2f}s for {video_path.name}")
            temp_frames.append(tmp_frame)

        w_half, h_half = 540, 960
        imgs_resized = []
        for f in temp_frames:
            with Image.open(f) as im:
                imgs_resized.append(im.resize((w_half, h_half), Image.Resampling.LANCZOS))

        grid = Image.new("RGB", (1080, 1920))
        grid.paste(imgs_resized[0], (0, 0))
        grid.paste(imgs_resized[1], (w_half, 0))
        grid.paste(imgs_resized[2], (0, h_half))
        grid.paste(imgs_resized[3], (w_half, h_half))
        grid.save(output_image_path, "JPEG", quality=85)

    return output_image_path


def _coerce_bool(val: Any, default: bool) -> bool:
    """Safely converts Gemini JSON bool/string fields without Python 'false' truthiness bugs."""
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
    return default


def run_ai_review(
    video_path: Path,
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Step 2 (Optional Gemini Flash QA):
    Evaluates 2x2 frame grid via google-genai and outputs JSON.
    """
    if cfg is None:
        cfg = load_config()

    ai_cfg = cfg.get("ai_reviewer", {})
    enabled = ai_cfg.get("enabled", False)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()

    if not enabled or not api_key:
        # Fallback to random default caption
        captions = cfg.get("default_captions") or ["Новое видео! 🔥"]
        selected_caption = random.choice(captions)
        return {
            "passed": True,
            "is_ad": False,
            "reason": "AI reviewer disabled or no API key, using default caption",
            "caption": selected_caption,
            "ai_used": False,
        }

    from google import genai
    from google.genai import types

    run_uid = uuid.uuid4().hex[:8]
    grid_path = video_path.parent / f"qa_grid_{run_uid}_{video_path.stem}.jpg"
    audio_sample_path = video_path.parent / f"qa_audio_{run_uid}_{video_path.stem}.mp3"

    prompt = (
        "Ты проверяешь качество смонтированного вертикального ролика (Instagram Reels / VK / YouTube Shorts) "
        "по сетке 2x2 из 4 кадров и аудиодорожке речи (если приложена).\n"
        "Оцени ролик по критериям:\n"
        "1. Чёткость и визуальная привлекательность, отсутствие явных артефактов.\n"
        "2. Является ли контент прямой сторонней рекламой/спамом (is_ad: true/false).\n"
        "3. Напиши SEO-оптимизированное описание (caption) на русском языке:\n"
        "   - Первые 1-2 строки: естественное описание темы ролика с точными ключевыми словами (чтобы алгоритм поиска Reels/Shorts понял тему), без воды.\n"
        "   - Короткий вопрос или призыв поделиться с другом / сохранить (для вовлечения в DM и комментарии).\n"
        "   - 3-4 точных нишевых хештега в конце (НЕ больше 5).\n"
        "Верни результат строго в формате JSON:\n"
        "{\n"
        '  "passed": true,\n'
        '  "is_ad": false,\n'
        '  "reason": "краткое объяснение",\n'
        '  "caption": "текст подписи"\n'
        "}"
    )

    try:
        generate_frame_grid_2x2(video_path, grid_path)

        # Extract lightweight compressed voice snippet (<=45s, 32k mono ~150KB) so Gemini hears topic keywords
        has_audio_clip = False
        try:
            cmd_aud = [
                get_ffmpeg_bin(), "-y",
                "-threads", "1",
                "-t", "45",
                "-i", str(video_path),
                "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k",
                str(audio_sample_path),
            ]
            res_a = subprocess.run(cmd_aud, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            if res_a.returncode == 0 and audio_sample_path.exists() and audio_sample_path.stat().st_size > 1000:
                has_audio_clip = True
        except Exception:
            has_audio_clip = False

        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=35000))
        model_name = ai_cfg.get("model", "gemini-2.5-flash")

        with open(grid_path, "rb") as img_file:
            image_bytes = img_file.read()

        contents_list = [
            types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
        ]
        if has_audio_clip:
            with open(audio_sample_path, "rb") as aud_file:
                contents_list.append(types.Part.from_bytes(data=aud_file.read(), mime_type="audio/mp3"))
        contents_list.append(prompt)

        response = client.models.generate_content(
            model=model_name,
            contents=contents_list,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
            ),
        )

        res_text = (response.text or "").strip()
        data = json.loads(res_text)
        if not isinstance(data, dict):
            raise ValueError("AI review JSON is not an object")
        passed_val = _coerce_bool(data.get("passed", True), True)
        is_ad_val = _coerce_bool(data.get("is_ad", False), False)
        raw_cap = data.get("caption")
        clean_cap = raw_cap.strip() if isinstance(raw_cap, str) else ""
        captions = cfg.get("default_captions") or ["Новое видео! 🔥"]
        if clean_cap:
            data["caption"] = clean_cap
            data["ai_used"] = True
        else:
            data["caption"] = random.choice(captions)
            data["ai_used"] = False
        data["passed"] = passed_val
        data["is_ad"] = is_ad_val
        data["reason"] = str(data.get("reason") or ("Passed QA" if passed_val else "Flagged by AI review"))
        return data
    except Exception as e:
        # Fail closed to NEEDS_REVIEW on Gemini failure instead of pushing unreviewed videos to autopilot
        captions = cfg.get("default_captions") or ["Новое видео! 🔥"]
        return {
            "passed": False,
            "is_ad": False,
            "reason": f"AI review error ({e}) — sent to manual review",
            "caption": random.choice(captions),
            "ai_used": False,
        }
    finally:
        grid_path.unlink(missing_ok=True)
        audio_sample_path.unlink(missing_ok=True)


def generate_hook_title(raw_video_path: Path, cfg: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Generates a short 2-6 word curiosity hook headline from raw speech via Gemini Flash (returns None if unavailable)."""
    if cfg is None:
        cfg = load_config()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or not raw_video_path or not raw_video_path.exists():
        return None
    ai_cfg = cfg.get("ai_reviewer", {}) if isinstance(cfg, dict) else {}
    model_name = ai_cfg.get("model", "gemini-2.5-flash")
    tmp_aud = raw_video_path.parent / f".hook_aud_{uuid.uuid4().hex[:8]}.mp3"
    try:
        cmd_aud = [
            get_ffmpeg_bin(), "-y",
            "-threads", "1",
            "-t", "30",
            "-i", str(raw_video_path),
            "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k",
            str(tmp_aud),
        ]
        res = subprocess.run(cmd_aud, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        if res.returncode != 0 or not tmp_aud.exists() or tmp_aud.stat().st_size < 1000:
            return None
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=20000))
        with open(tmp_aud, "rb") as af:
            aud_bytes = af.read()
        prompt = (
            "Послушай фрагмент речи и придумай ОДИН короткий цепляющий заголовок-хук на русском языке "
            "(строго от 2 до 5 слов, максимум 42 символа, без кавычек и без хэштегов) для первых 3 секунд Reels/Shorts.\n"
            "Верни строго JSON: {\"hook\": \"текст\"}"
        )
        resp = client.models.generate_content(
            model=model_name,
            contents=[types.Part.from_bytes(data=aud_bytes, mime_type="audio/mp3"), prompt],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        parsed = json.loads((resp.text or "").strip())
        hook = str(parsed.get("hook") or "").strip().strip('"\'«»')
        return hook[:48] if hook else None
    except Exception:
        return None
    finally:
        tmp_aud.unlink(missing_ok=True)


def review_video(video_path: Path) -> Dict[str, Any]:
    """
    Complete Review Pipeline:
    1. Technical checks (resolution, file size, duration, volume, black screen)
    2. Optional Gemini Flash QA & Caption generation
    """
    tech_passed, tech_reason = check_technical_quality(video_path)
    if not tech_passed:
        return {
            "status": "REJECTED",
            "passed": False,
            "reason": tech_reason,
            "caption": None,
            "ai_used": False,
        }

    ai_res = run_ai_review(video_path)
    passed_flag = _coerce_bool(ai_res.get("passed", True), True)
    is_ad_flag = _coerce_bool(ai_res.get("is_ad", False), False)
    if not passed_flag or is_ad_flag:
        return {
            "status": "NEEDS_REVIEW",
            "passed": False,
            "reason": str(ai_res.get("reason") or "Flagged by AI review"),
            "caption": ai_res.get("caption"),
            "ai_used": bool(ai_res.get("ai_used", False)),
        }

    return {
        "status": "QA_PASSED",
        "passed": True,
        "reason": ai_res.get("reason", "Passed QA"),
        "caption": ai_res.get("caption"),
        "ai_used": bool(ai_res.get("ai_used", False)),
    }
