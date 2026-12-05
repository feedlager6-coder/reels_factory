import asyncio
import base64
from collections import deque
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import requests
import uvicorn
import yaml
from pydantic import BaseModel
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

# Project paths
PROJECT_ROOT = Path(__file__).resolve().parent.parent

from modules.config import (
    add_hidden_asset,
    cleanup_temporary_files,
    cleanup_volume_storage,
    ensure_data_dirs,
    get_available_backgrounds,
    get_available_music,
    get_config_path,
    get_data_dir_stats,
    get_ffmpeg_bin,
    get_ffprobe_bin,
    get_logger,
    get_volume_stats,
    is_asset_hidden,
    load_config,
    resolve_project_path,
    save_config,
    unhide_asset,
    update_env_file,
)
from modules.database import (
    DB_WRITE_LOCK,
    count_active_queue,
    delete_video,
    get_account_state,
    get_latest_videos,
    get_stats,
    get_video_by_id,
    init_account,
    init_db,
    update_account_state,
    update_video,
)
from modules.publisher import schedule_video_time
from modules.renderer import crop_white_borders_if_needed, ensure_mask, get_duration, render_reel
from modules.reviewer import review_video
from modules.storage_r2 import is_r2_configured, test_r2_connection

logger = get_logger("studio_ui")
ensure_data_dirs()


def is_valid_video_file(file_path: Path) -> bool:
    """Verifies that a video file exists, is non-empty, and can actually be decoded."""
    try:
        if not file_path.exists() or file_path.stat().st_size < 10000:
            return False
        import cv2
        cap = cv2.VideoCapture(str(file_path))
        if not cap.isOpened():
            return False
        ret, frame = cap.read()
        cap.release()
        return bool(ret and frame is not None)
    except Exception:
        return False


def get_test_circle_path() -> Path:
    """
    Returns path to a valid test circle video.
    Checks data/uploads/preview_circle.mp4 FIRST (if uploaded by user for preview).
    Falls back to assets/samples/test_circle.mp4 without copying to input_local.
    Never pollutes data/input_local to avoid unintended publishing.
    """
    # 1. Custom preview circle uploaded by user in studio
    custom_preview = PROJECT_ROOT / "data" / "uploads" / "preview_circle.mp4"
    if custom_preview.exists() and is_valid_video_file(custom_preview):
        return custom_preview

    sample_file = PROJECT_ROOT / "assets" / "samples" / "test_circle.mp4"
    if sample_file.exists() and is_valid_video_file(sample_file):
        return sample_file

    input_local = PROJECT_ROOT / "data" / "input_local"
    if input_local.exists():
        local_files = [p for p in (list(input_local.glob("*.mp4")) + list(input_local.glob("*.mov"))) if is_valid_video_file(p)]
        if local_files:
            return local_files[0]

    raw_files = [p for p in (PROJECT_ROOT / "data" / "raw").glob("*.mp4") if is_valid_video_file(p)]
    if raw_files:
        return raw_files[0]

    return sample_file


def cleanup_old_test_renders(rendered_dir: Path, keep_count: int = 3) -> None:
    """
    Keeps only the latest keep_count test_reel_*.mp4 files to protect Railway 500 MB volume limit.
    """
    try:
        if not rendered_dir.exists():
            return
        test_renders = sorted(
            rendered_dir.glob("test_reel_*.mp4"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old_file in test_renders[keep_count:]:
            try:
                old_file.unlink()
            except Exception as e:
                logger.warning(f"Failed to delete old test render {old_file}: {e}")
    except Exception as e:
        logger.warning(f"Error during cleanup_old_test_renders: {e}")


# Token registry for direct media serving (/public_media/{token}.mp4)
_PUBLIC_MEDIA_LOCK = threading.RLock()
PUBLIC_MEDIA_TOKENS: Dict[str, Path] = {}
PUBLIC_MEDIA_HITS: Dict[str, deque] = {}


def register_public_media(token: str, path: Path) -> None:
    with _PUBLIC_MEDIA_LOCK:
        PUBLIC_MEDIA_TOKENS[token] = path
        PUBLIC_MEDIA_HITS[token] = deque(maxlen=100)


def unregister_public_media(token: str) -> None:
    with _PUBLIC_MEDIA_LOCK:
        PUBLIC_MEDIA_TOKENS.pop(token, None)
        PUBLIC_MEDIA_HITS.pop(token, None)


def get_public_media_hits(token: str) -> List[Dict[str, Any]]:
    with _PUBLIC_MEDIA_LOCK:
        hits = PUBLIC_MEDIA_HITS.get(token)
        return list(hits) if hits else []


def _safe_filename(name: str) -> str:
    """Strips directory components and rejects path traversal attempts."""
    clean = Path(name or "").name
    if not clean or clean in (".", "..") or "/" in name or "\\" in name or ".." in clean:
        raise HTTPException(status_code=400, detail="Invalid filename")
    return clean


_MIME_EXT_MAP = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/mp4a-latm": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/x-aac": ".aac",
    "audio/3gpp": ".bin",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/ogg": ".ogg",
    "application/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/flac": ".flac",
    "audio/x-flac": ".flac",
    "audio/x-caf": ".caf",
    "audio/caf": ".caf",
    "audio/webm": ".webm",
    "video/webm": ".webm",
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/x-m4v": ".m4v",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


def _sanitize_media_upload_name(
    orig_name: Optional[str],
    fallback_stem: str,
    allowed_exts: tuple[str, ...],
    content_type: Optional[str] = None,
    allow_unknown_ext_fallback: Optional[str] = None,
) -> str:
    """Produces a clean filesystem- and URL-safe filename preserving ASCII characters and allowed extension."""
    raw = Path(orig_name or fallback_stem)
    ext = raw.suffix.lower()
    if ext not in allowed_exts and content_type:
        ct_clean = content_type.split(";", 1)[0].strip().lower()
        inferred = _MIME_EXT_MAP.get(ct_clean)
        if inferred and inferred in allowed_exts:
            ext = inferred
    if ext not in allowed_exts:
        if not ext and allow_unknown_ext_fallback and allow_unknown_ext_fallback in allowed_exts:
            ct_clean = (content_type or "").split(";", 1)[0].strip().lower()
            if (
                not ct_clean
                or ct_clean == "application/octet-stream"
                or ct_clean.startswith("audio/")
                or ct_clean.startswith("video/")
            ):
                ext = allow_unknown_ext_fallback
        if ext not in allowed_exts:
            raise HTTPException(status_code=400, detail=f"Неподдерживаемый формат файла ({ext or 'unknown'}). Разрешены: {', '.join(allowed_exts)}")
    ascii_stem = "".join(c if (c.isascii() and (c.isalnum() or c in ("-", "_"))) else "_" for c in raw.stem)
    ascii_stem = re.sub(r"_+", "_", ascii_stem).strip("_")[:36] or fallback_stem
    return f"{ascii_stem}{ext}"


def _unique_target_path(upload_dir: Path, filename: str) -> Path:
    """Returns upload_dir / filename if free, otherwise appends a short collision-free hex suffix."""
    import uuid
    candidate = upload_dir / filename
    if not candidate.exists():
        return candidate
    p = Path(filename)
    return upload_dir / f"{p.stem}_{uuid.uuid4().hex[:6]}{p.suffix}"


async def _save_upload_stream(upload_file: UploadFile, dest: Path, max_bytes: int, empty_msg: str = "Загруженный файл пуст (0 байт)") -> int:
    """Streams an UploadFile in 1 MB chunks to dest while enforcing a strict max size without buffering in RAM."""
    total = 0
    chunk_size = 1024 * 1024
    try:
        with open(dest, "wb") as out:
            while True:
                chunk = await upload_file.read(chunk_size)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Файл слишком большой (максимум {max_bytes // (1024 * 1024)} МБ)",
                    )
                out.write(chunk)
        if total == 0:
            raise HTTPException(status_code=400, detail=empty_msg)
        return total
    except Exception:
        if dest.exists():
            try:
                dest.unlink(missing_ok=True)
            except Exception:
                pass
        raise


class BasicAuthMiddleware(BaseHTTPMiddleware):
    """
    Protects Studio UI and API endpoints with HTTP Basic Auth.
    Open without password: /health, /ping, /robots.txt, /favicon.ico, and /public_media/* (needed by Meta Reels crawler, including HEAD).
    """
    async def dispatch(self, request: Request, call_next):
        # Allow OPTIONS for CORS preflights
        if request.method == "OPTIONS":
            return await call_next(request)

        path = request.url.path

        # Allow open access strictly to healthcheck, crawler robots.txt, public media, and single-use OAuth state callback
        if (
            path in ("/health", "/ping", "/robots.txt", "/favicon.ico", "/api/youtube/oauth/callback")
            or path.startswith("/public_media/")
        ):
            return await call_next(request)

        expected_user = os.getenv("STUDIO_USER", "admin").strip()
        expected_pass = os.getenv("STUDIO_PASSWORD", "changeme").strip()

        # If STUDIO_PASSWORD is not set or empty, allow access
        if not expected_pass:
            return await call_next(request)

        auth_header = request.headers.get("Authorization")
        if not auth_header or not auth_header.startswith("Basic "):
            return Response(
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Reels Factory Studio"'},
                content="Authentication required\n",
            )

        try:
            auth_bytes = base64.b64decode(auth_header[6:])
            auth_str = auth_bytes.decode("utf-8")
            username, password = auth_str.split(":", 1)
        except Exception:
            return Response(
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Reels Factory Studio"'},
                content="Invalid authentication credentials\n",
            )

        correct_user = secrets.compare_digest(username, expected_user)
        correct_pass = secrets.compare_digest(password, expected_pass)
        if not (correct_user and correct_pass):
            return Response(
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Reels Factory Studio"'},
                content="Invalid username or password\n",
            )

        return await call_next(request)


app = FastAPI(title="Reels Factory Apple Studio & Control Center", version="2.6")

app.add_middleware(BasicAuthMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

from modules.v2_api import router as _v2_api_router
from modules.v2_ui import router as _v2_ui_router

app.include_router(_v2_api_router)
app.include_router(_v2_ui_router)

CONFIG_PATH = get_config_path()
ENV_PATH = PROJECT_ROOT / "data" / ".env"
CACHE_DIR = PROJECT_ROOT / "data" / "studio_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)


@app.api_route("/health", methods=["GET", "HEAD"])
@app.api_route("/ping", methods=["GET", "HEAD"])
def health_check():
    """Healthcheck endpoint for Railway / Docker container checks."""
    return {"status": "ok", "time": datetime.now(timezone.utc).isoformat()}


@app.api_route("/robots.txt", methods=["GET", "HEAD"])
def robots_txt():
    """Explicitly allows Meta/Facebook/Instagram crawlers to fetch /public_media/*."""
    body = (
        "User-agent: facebookexternalhit\n"
        "Allow: /public_media/\n\n"
        "User-agent: Facebot\n"
        "Allow: /public_media/\n\n"
        "User-agent: meta-externalagent\n"
        "Allow: /public_media/\n\n"
        "User-agent: meta-externalfetcher\n"
        "Allow: /public_media/\n\n"
        "User-agent: *\n"
        "Allow: /public_media/\n"
        "Disallow: /api/\n"
    )
    return PlainTextResponse(body, headers={"Cache-Control": "public, max-age=3600"})


@app.api_route("/public_media/{token_name}", methods=["GET", "HEAD"])
def serve_public_media(token_name: str, request: Request = None):
    """
    Publicly serves rendered Reels and covers for Instagram Graph API download
    with full HTTP Range request support, crawler telemetry, and proxy-safe headers.
    """
    token = token_name.split(".")[0]
    method = request.method if request else "GET"
    ua = request.headers.get("user-agent", "") if request else ""
    rng = request.headers.get("range", "") if request else ""

    with _PUBLIC_MEDIA_LOCK:
        file_path = PUBLIC_MEDIA_TOKENS.get(token)
        if file_path is None:
            logger.warning(f"📡 [public_media] 404 {method} /public_media/{token_name} ua={ua!r}")
            raise HTTPException(status_code=404, detail="Media token not found or expired")
        if not file_path.exists():
            PUBLIC_MEDIA_TOKENS.pop(token, None)
            PUBLIC_MEDIA_HITS.pop(token, None)
            logger.warning(f"📡 [public_media] 404 missing file {method} /public_media/{token_name} ua={ua!r}")
            raise HTTPException(status_code=404, detail="Media file missing")

        ext = file_path.suffix.lower()
        media_type = "video/mp4"
        if ext in (".jpg", ".jpeg"):
            media_type = "image/jpeg"
        elif ext == ".png":
            media_type = "image/png"
        elif ext == ".webp":
            media_type = "image/webp"

        try:
            file_size = file_path.stat().st_size
        except Exception:
            file_size = 0

        hits_q = PUBLIC_MEDIA_HITS.get(token)
        if hits_q is None:
            hits_q = deque(maxlen=100)
            PUBLIC_MEDIA_HITS[token] = hits_q
        hits_q.append({
            "ts": time.time(),
            "method": method,
            "ua": ua[:120],
            "range": rng,
        })

    logger.info(f"📡 [public_media] serve {method} /public_media/{token_name} type={media_type} bytes={file_size} range={rng!r} ua={ua!r}")

    safe_filename = f"{token}{ext}" if ext else f"{token}.bin"
    return FileResponse(
        file_path,
        media_type=media_type,
        headers={
            "Accept-Ranges": "bytes",
            "Cache-Control": "public, max-age=3600, no-transform",
            "Access-Control-Allow-Origin": "*",
            "Content-Disposition": f'inline; filename="{safe_filename}"',
        },
    )


def get_cached_frame(source_file: Path, timestamp: float = 1.0, is_alpha: bool = False) -> Path:
    """Extracts a still frame from a video file to PNG/JPG for the studio preview atomically."""
    import math
    if not isinstance(timestamp, (int, float)) or not math.isfinite(float(timestamp)) or timestamp < 0:
        timestamp = 0.0
    else:
        timestamp = min(600.0, float(timestamp))
    parent_hash = hashlib.md5(str(source_file.parent).encode("utf-8")).hexdigest()[:6]
    cache_name = f"{source_file.stem}_{parent_hash}_{int(timestamp * 100)}_{'alpha' if is_alpha else 'rgb'}.png"
    cached_path = CACHE_DIR / cache_name

    # If valid cached file exists (>1000 bytes), return it
    if cached_path.exists():
        if cached_path.stat().st_size > 1000:
            return cached_path
        else:
            try:
                cached_path.unlink()
            except Exception:
                pass

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = CACHE_DIR / f".tmp_{uuid.uuid4().hex[:8]}_{cache_name}"

    # For non-alpha frames (RGB), prioritize OpenCV: instant, in-process, zero subprocess overhead
    if not is_alpha:
        try:
            import cv2
            cap = cv2.VideoCapture(str(source_file))
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_POS_MSEC, timestamp * 1000)
                ret, frame = cap.read()
                if not ret or frame is None:
                    # Retry at beginning of video
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    ret, frame = cap.read()
                cap.release()
                if ret and frame is not None:
                    cv2.imwrite(str(tmp_path), frame)
                    if tmp_path.exists() and tmp_path.stat().st_size > 1000:
                        os.replace(tmp_path, cached_path)
                        return cached_path
        except Exception as cv_err:
            logger.warning(f"OpenCV frame extraction failed for {source_file}: {cv_err}")
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass

    # FFmpeg extraction fallback
    ffmpeg_bin = get_ffmpeg_bin()
    if is_alpha:
        cmd = [
            ffmpeg_bin, "-y",
            "-ss", f"{timestamp:.2f}",
            "-i", str(source_file),
            "-vframes", "1",
            "-pix_fmt", "rgba",
            str(tmp_path),
        ]
    else:
        cmd = [
            ffmpeg_bin, "-y",
            "-ss", f"{timestamp:.2f}",
            "-i", str(source_file),
            "-vframes", "1",
            "-q:v", "2",
            str(tmp_path),
        ]

    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=25)
        if not (tmp_path.exists() and tmp_path.stat().st_size > 1000) and timestamp > 0.0:
            # Retry at t=0 for short banner videos when requested slide timestamp exceeds duration
            retry_cmd = list(cmd)
            ss_idx = retry_cmd.index("-ss")
            retry_cmd[ss_idx + 1] = "0.00"
            subprocess.run(retry_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=25)
        if tmp_path.exists() and tmp_path.stat().st_size > 1000:
            os.replace(tmp_path, cached_path)
            return cached_path
    except Exception as e:
        logger.warning(f"Failed to extract frame with ffmpeg from {source_file}: {e}")
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass

    # Fallback to static sample if it was the circle
    static_sample = PROJECT_ROOT / "assets" / "samples" / "test_circle.jpg"
    if not is_alpha and static_sample.exists():
        return static_sample

    return cached_path


# --- API Endpoints: Configuration & Secrets ---

@app.get("/api/config")
def api_get_config():
    return load_config()


@app.post("/api/config")
async def api_save_config(config_data: Dict[str, Any]):
    try:
        cur_cfg = load_config(get_config_path())
        if not isinstance(cur_cfg, dict):
            cur_cfg = {}
        # Preserve default_cover and paths.default_cover if omitted or empty from frontend
        cur_paths = cur_cfg.get("paths") if isinstance(cur_cfg.get("paths"), dict) else {}
        if not config_data.get("default_cover") and cur_cfg.get("default_cover"):
            config_data["default_cover"] = cur_cfg["default_cover"]
        if cur_paths:
            if not isinstance(config_data.get("paths"), dict):
                config_data["paths"] = dict(cur_paths)
            elif not config_data["paths"].get("default_cover") and cur_paths.get("default_cover"):
                config_data["paths"]["default_cover"] = cur_paths["default_cover"]
        # Preserve server/bot-controlled automation toggles and hidden_assets from concurrent clobbering
        cur_tg = cur_cfg.get("telegram") if isinstance(cur_cfg.get("telegram"), dict) else {}
        if not isinstance(config_data.get("telegram"), dict):
            config_data["telegram"] = {}
        if "autopilot" in cur_cfg or "autopilot" in cur_tg:
            cur_ap = bool(cur_cfg.get("autopilot", False) or cur_tg.get("autopilot", False))
            config_data["autopilot"] = cur_ap
            config_data["telegram"]["autopilot"] = cur_ap
        for tg_flag in ("channel_collection_enabled", "channel_collection_manual_off"):
            if tg_flag in cur_tg:
                config_data["telegram"][tg_flag] = cur_tg[tg_flag]
        for tg_acl in ("allowed_users", "resolved_admin_ids"):
            if tg_acl in cur_tg and tg_acl not in config_data["telegram"]:
                config_data["telegram"][tg_acl] = cur_tg[tg_acl]
        if "hidden_assets" in cur_cfg and "hidden_assets" not in config_data:
            config_data["hidden_assets"] = cur_cfg["hidden_assets"]
        if "distribution_mode" not in config_data and "distribution_mode" in cur_cfg:
            config_data["distribution_mode"] = cur_cfg["distribution_mode"]
        if "distribution_mode" in cur_tg and "distribution_mode" not in config_data["telegram"]:
            config_data["telegram"]["distribution_mode"] = cur_tg["distribution_mode"]

        accounts_dict = config_data.get("accounts") if isinstance(config_data.get("accounts"), dict) else {}
        config_data["accounts"] = accounts_dict
        active_accs = list(accounts_dict.keys())
        save_config(config_data, get_config_path())

        # Synchronize accounts_state in SQLite under DB_WRITE_LOCK
        from modules.database import get_db_connection
        with DB_WRITE_LOCK:
            with get_db_connection() as conn:
                for acc_name in active_accs:
                    try:
                        conn.execute(
                            "INSERT OR IGNORE INTO accounts_state (account_name, is_paused) VALUES (?, 0)",
                            (acc_name,),
                        )
                    except Exception:
                        pass
                if active_accs:
                    placeholders = ",".join(["?"] * len(active_accs))
                    conn.execute(
                        f"DELETE FROM accounts_state WHERE account_name NOT IN ({placeholders})",
                        active_accs,
                    )
                else:
                    conn.execute("DELETE FROM accounts_state")
                conn.commit()

        # Also sync to root config.yaml if present so root config doesn't re-seed deleted accounts
        try:
            root_cfg_path = PROJECT_ROOT / "config.yaml"
            if root_cfg_path.exists():
                root_data = load_config(root_cfg_path)
                if not isinstance(root_data, dict):
                    root_data = {}
                root_data["accounts"] = accounts_dict
                save_config(root_data, root_cfg_path)
        except Exception:
            pass

        return {"status": "ok", "message": "Настройки успешно сохранены в data/config.yaml"}
    except Exception as e:
        logger.error(f"Error saving data/config.yaml: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/api/accounts/{account_name}")
def api_delete_account(account_name: str):
    """Deletes an account from config.yaml, data/config.yaml, and SQLite accounts_state, purging its pending files."""
    from modules.database import delete_account, purge_queue_scope
    cfg_path = get_config_path()
    cfg = load_config(cfg_path)
    try:
        purge_queue_scope(account_name=account_name, cfg=cfg)
    except Exception as purge_err:
        logger.warning(f"Failed purging queue on delete_account({account_name}): {purge_err}")
    accs = cfg.get("accounts") if isinstance(cfg, dict) and isinstance(cfg.get("accounts"), dict) else {}
    if account_name in accs:
        del accs[account_name]
        save_config(cfg, cfg_path)

    try:
        root_path = PROJECT_ROOT / "config.yaml"
        if root_path.exists():
            root_data = load_config(root_path)
            root_accs = root_data.get("accounts") if isinstance(root_data, dict) and isinstance(root_data.get("accounts"), dict) else {}
            if account_name in root_accs:
                del root_accs[account_name]
                save_config(root_data, root_path)
    except Exception as e:
        logger.warning(f"Failed deleting account from root config: {e}")

    delete_account(account_name)
    return {"status": "ok", "deleted": account_name, "accounts": list(accs.keys())}


_COPYABLE_ACCOUNT_KEYS = (
    "banner_y",
    "banner_x_offset",
    "banner_scale",
    "circle_size",
    "circle_y",
    "circle_x_offset",
    "corner_radius",
    "circle_border_px",
    "shape",
    "circle_shadow",
    "bg_dim",
    "bg_blur",
    "music_volume",
    "music_start_offset",
    "auto_music_by_loudness",
    "loudness_threshold_db",
    "ducking_strength",
    "end_fade_video",
    "end_fade_audio",
    "trim_start_silence",
    "uniquify_enabled",
    "mirror_circle",
    "delivery_mode",
    "hook_enabled",
    "hook_texts",
    "trial_fallback_to_feed",
    "high_quality_encode",
    "posts_per_day",
    "active_hours",
    "jitter_minutes",
)


@app.post("/api/accounts/{target_account}/copy-from/{source_account}")
def api_copy_account_settings(target_account: str, source_account: str, data: Optional[Dict[str, Any]] = None):
    """Copies visual, audio, uniquifier and schedule settings (and optionally backgrounds) from source to target without touching tokens/platform."""
    import copy
    import shutil

    safe_target = _safe_filename(target_account)
    safe_source = _safe_filename(source_account)
    if safe_target == safe_source:
        raise HTTPException(status_code=400, detail="Выберите другой профиль в качестве источника")

    payload = data if isinstance(data, dict) else {}
    copy_backgrounds = bool(payload.get("copy_backgrounds", False))
    copy_caption = bool(payload.get("copy_caption", False))

    cfg_path = get_config_path()
    cfg = load_config(cfg_path)
    accs = cfg.get("accounts") if isinstance(cfg, dict) and isinstance(cfg.get("accounts"), dict) else {}
    if safe_source not in accs:
        raise HTTPException(status_code=404, detail=f"Исходный профиль '{safe_source}' не найден")
    if safe_target not in accs:
        raise HTTPException(status_code=404, detail=f"Целевой профиль '{safe_target}' не найден")

    src_cfg = accs[safe_source] if isinstance(accs[safe_source], dict) else {}
    tgt_cfg = accs[safe_target] if isinstance(accs[safe_target], dict) else {}
    for key in _COPYABLE_ACCOUNT_KEYS:
        if key in src_cfg:
            tgt_cfg[key] = copy.deepcopy(src_cfg[key])
    if copy_caption or (not str(tgt_cfg.get("default_caption") or "").strip() and str(src_cfg.get("default_caption") or "").strip()):
        tgt_cfg["default_caption"] = copy.deepcopy(src_cfg.get("default_caption", ""))

    tgt_cfg["name"] = safe_target
    accs[safe_target] = tgt_cfg
    cfg["accounts"] = accs
    save_config(cfg, cfg_path)

    # Keep root config.yaml in sync if present
    try:
        root_cfg_path = PROJECT_ROOT / "config.yaml"
        if root_cfg_path.exists():
            root_data = load_config(root_cfg_path)
            if not isinstance(root_data, dict):
                root_data = {}
            root_data["accounts"] = accs
            save_config(root_data, root_cfg_path)
    except Exception:
        pass

    copied_bg_names: List[str] = []
    if copy_backgrounds:
        src_bgs = get_available_backgrounds(safe_source, cfg)
        target_upload_dir = PROJECT_ROOT / "data" / "uploads" / "backgrounds" / safe_target
        target_upload_dir.mkdir(parents=True, exist_ok=True)
        for bg_file in src_bgs:
            if not bg_file.exists():
                continue
            dst_file = target_upload_dir / bg_file.name
            if not dst_file.exists():
                try:
                    shutil.copy2(bg_file, dst_file)
                    unhide_asset("backgrounds", dst_file.name, account_name=safe_target)
                    copied_bg_names.append(dst_file.name)
                except Exception as copy_err:
                    logger.warning(f"Failed copying background {bg_file} -> {dst_file}: {copy_err}")

    return {
        "status": "ok",
        "source": safe_source,
        "target": safe_target,
        "account_config": tgt_cfg,
        "copied_backgrounds": copied_bg_names,
    }


@app.post("/api/history/clear")
def api_clear_history():
    """Purges historical test video records (REJECTED, FAILED, POSTED) from SQLite and disk."""
    from modules.database import clear_history
    res = clear_history()
    return {"status": "ok", **res}


@app.get("/api/env")
def api_get_env():
    """Reads environment variables from data/.env and .env and falls back to os.environ for known keys."""
    env_vars = {}
    for p in (PROJECT_ROOT / ".env", ENV_PATH):
        if p.exists():
            with open(p, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        env_vars[k.strip()] = v.strip().strip("'\"")

    # Fallback to system environment variables (e.g. injected by Railway / Docker)
    known_keys = [
        "STUDIO_USER", "STUDIO_PASSWORD", "PUBLIC_BASE_URL",
        "TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TG_SESSION_STRING",
        "BOT_TOKEN", "ADMIN_CHAT_ID", "GEMINI_API_KEY",
        "IG_ACC1_USER_ID", "IG_ACC1_ACCESS_TOKEN",
        "IG_ACC2_USER_ID", "IG_ACC2_ACCESS_TOKEN",
        "R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET_NAME", "R2_PUBLIC_BASE_URL",
        "VK_ACCESS_TOKEN", "VK_GROUP_ID",
        "YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN",
    ]
    for k in known_keys:
        if (k not in env_vars or not env_vars[k]) and os.getenv(k):
            env_vars[k] = os.getenv(k)

    for k, v in os.environ.items():
        if k.startswith(("IG_", "VK_", "YT_")) and (k not in env_vars or not env_vars[k]):
            env_vars[k] = v

    return {"env": env_vars}


def _persist_env_updates(raw_updates: Dict[str, Any]) -> Dict[str, str]:
    """Sanitizes and atomically persists key=value pairs into data/.env and os.environ."""
    return update_env_file(raw_updates, env_path=ENV_PATH, strip_values=False)


@app.post("/api/env")
async def api_save_env(data: Dict[str, Any]):
    """Saves updated environment variables to data/.env file and updates os.environ."""
    try:
        raw_env = data.get("env") if isinstance(data, dict) and isinstance(data.get("env"), dict) else {}
        incoming = _persist_env_updates(raw_env)

        # Persist or clear Instagram tokens in accounts_state (VK/YT accounts are synced cleanly by /api/config)
        cfg_accounts = (load_config().get("accounts") or {})
        san_to_acc = {str(a).upper().replace(".", "_").replace("-", "_"): a for a in cfg_accounts.keys()}
        for k, v in incoming.items():
            if k.startswith("IG_") and k.endswith("_ACCESS_TOKEN"):
                raw_san = k[3:-13].upper()
                acc_name = san_to_acc.get(raw_san, raw_san.lower())
                if v:
                    now_str = datetime.now(timezone.utc).isoformat()
                    init_account(acc_name, access_token=v)
                    update_account_state(acc_name, access_token=v, token_updated_at=now_str)
                elif get_account_state(acc_name):
                    update_account_state(acc_name, access_token="", token_updated_at="")

        return {"status": "ok", "message": "Секреты успешно сохранены в data/.env и базе данных"}
    except Exception as e:
        logger.error(f"Error saving data/.env: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/r2/test")
def api_test_r2():
    """Tests connection to Cloudflare R2 bucket with 1-byte read/write."""
    success, message = test_r2_connection()
    return {"status": "ok" if success else "error", "success": success, "message": message}


# --- API Endpoints: Dashboard, Queue & Control ---

@app.get("/api/stats")
def api_get_stats():
    init_db()
    stats = get_stats()
    try:
        vol_stats = get_volume_stats()
        stats["storage"] = vol_stats
        # Automatic background protection: if any volume mount is over 85%, purge heavy files
        for v in vol_stats.values():
            if v.get("used_pct", 0) > 85.0:
                cleanup_volume_storage()
                break
    except Exception:
        pass
    return stats


@app.get("/api/queue")
def api_get_queue(limit: int = 20):
    init_db()
    videos = get_latest_videos(limit=limit)
    return {"videos": videos}


@app.post("/api/queue/{video_id}/approve")
def api_approve_video(video_id: int):
    video = get_video_by_id(video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")

    account = video.get("account_name") or "acc1"
    scheduled_at = schedule_video_time(account)
    update_video(video_id=video_id, status="APPROVED", scheduled_at=scheduled_at)
    logger.info(f"Video {video_id} manually approved via Studio. Scheduled for {scheduled_at}")
    return {"status": "ok", "scheduled_at": scheduled_at}


@app.post("/api/queue/{video_id}/delete")
def api_delete_video(video_id: int):
    video = get_video_by_id(video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")

    # Clean up files if present
    for path_key in ("rendered_path", "raw_path"):
        p_str = video.get(path_key)
        if p_str:
            p = resolve_project_path(p_str)
            if p and p.exists():
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
            if p:
                try:
                    p.with_suffix(".thumb.jpg").unlink(missing_ok=True)
                except Exception:
                    pass

    delete_video(video_id)
    logger.info(f"Video {video_id} deleted via Studio.")
    return {"status": "ok"}


@app.get("/api/video/thumb/{video_id}")
def api_get_video_thumb(video_id: int):
    video = get_video_by_id(video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")

    source_path = None
    for raw_val in (video.get("rendered_path"), video.get("raw_path")):
        if not raw_val or str(raw_val).startswith(("vod_slice://", "shared://")):
            continue
        p = resolve_project_path(raw_val)
        if p and p.exists() and p.is_file():
            source_path = p
            break
        s = str(raw_val).replace("\\", "/")
        for marker in ("/data/", "/assets/"):
            if marker in s:
                cand = PROJECT_ROOT / marker.strip("/") / s.split(marker, 1)[1].lstrip("/")
                if cand.exists() and cand.is_file():
                    source_path = cand
                    break
        if source_path:
            break

    if source_path:
        frame = get_cached_frame(source_path, timestamp=1.5, is_alpha=False)
        if frame and frame.exists() and frame.is_file():
            f_ext = frame.suffix.lower()
            m_type = "image/png" if f_ext == ".png" else ("image/webp" if f_ext == ".webp" else "image/jpeg")
            return FileResponse(frame, media_type=m_type)

    for fallback in (
        PROJECT_ROOT / "assets" / "banner_test_preview.png",
        PROJECT_ROOT / "data" / "banner_test_preview.png",
    ):
        if fallback.exists():
            return FileResponse(fallback, media_type="image/png")
    raise HTTPException(status_code=404, detail="No media available for thumbnail")


@app.post("/api/collector/scan")
def api_collector_scan():
    """Triggers local input folder scanner."""
    from modules.collector import scan_input_local
    count = scan_input_local()
    return {"status": "ok", "count": count, "message": f"Добавлено новых роликов: {count}"}


@app.post("/api/collector/backfill")
async def api_collector_backfill(limit: int = Query(10)):
    """Triggers background backfill from Telegram channels."""
    from modules.collector import run_backfill
    asyncio.create_task(asyncio.to_thread(run_backfill, limit=limit))
    return {"status": "ok", "message": f"Запущен сбор {limit} кружков из каналов в фоновом режиме"}


@app.get("/api/logs")
def api_get_logs(lines: int = 40):
    lines = max(1, min(lines, 1000))
    log_file = PROJECT_ROOT / "data" / "logs" / "farm.log"
    if not log_file.exists():
        return {"logs": ["Лог-файл ещё не создан. Запустите ферму."]}

    try:
        with open(log_file, "r", encoding="utf-8", errors="ignore") as f:
            all_lines = f.readlines()
            return {"logs": [l.rstrip("\r\n") for l in all_lines[-lines:]]}
    except Exception as e:
        return {"logs": [f"Ошибка чтения логов: {e}"]}


@app.get("/api/autopilot")
def api_get_autopilot():
    cfg = load_config(CONFIG_PATH)
    tg_cfg = (cfg.get("telegram") or {}) if isinstance(cfg, dict) and isinstance(cfg.get("telegram"), dict) else {}
    ap = bool((cfg or {}).get("autopilot", False) or tg_cfg.get("autopilot", False))
    col = bool(tg_cfg.get("channel_collection_enabled", False))
    return {"autopilot": ap, "channel_collection_enabled": col}


@app.post("/api/autopilot")
async def api_set_autopilot(data: Dict[str, Any]):
    val = bool(data.get("autopilot", False))
    cfg = load_config(CONFIG_PATH)
    if not isinstance(cfg, dict):
        cfg = {}
    cfg["autopilot"] = val
    if not isinstance(cfg.get("telegram"), dict):
        cfg["telegram"] = {}
    tg_cfg = cfg["telegram"]
    tg_cfg["autopilot"] = val
    if val:
        tg_cfg["channel_collection_enabled"] = True
        tg_cfg["channel_collection_manual_off"] = False
    save_config(cfg, CONFIG_PATH)
    if val:
        try:
            from modules.collector import collect_from_all_channels
            asyncio.create_task(asyncio.to_thread(collect_from_all_channels))
        except Exception:
            pass
    logger.info(f"Autopilot toggled to {val} (channel_collection_enabled={tg_cfg.get('channel_collection_enabled')})")
    from modules.database import get_stats
    st = get_stats()
    return {
        "status": "ok",
        "autopilot": val,
        "channel_collection_enabled": bool(tg_cfg.get("channel_collection_enabled", False)),
        "approved_queue_count": st.get("APPROVED", 0),
        "processing_count": st.get("NEW", 0) + st.get("PROCESSING", 0),
    }


@app.post("/api/collector/toggle")
async def api_toggle_channel_collection(data: Dict[str, Any]):
    val = bool(data.get("enabled", False))
    cfg = load_config(CONFIG_PATH)
    if not isinstance(cfg, dict):
        cfg = {}
    if not isinstance(cfg.get("telegram"), dict):
        cfg["telegram"] = {}
    tg_cfg = cfg["telegram"]
    tg_cfg["channel_collection_enabled"] = val
    tg_cfg["channel_collection_manual_off"] = not val
    save_config(cfg, CONFIG_PATH)
    if val:
        try:
            from modules.collector import collect_from_all_channels
            asyncio.create_task(asyncio.to_thread(collect_from_all_channels))
        except Exception:
            pass
    logger.info(f"Channel collection toggled to {val}")
    return {"status": "ok", "channel_collection_enabled": val}


# --- API Endpoints: Assets & Media Previews ---

@app.get("/api/assets/backgrounds/{account}")
def api_get_backgrounds(account: str):
    """Returns available backgrounds for account, excluding hidden_assets."""
    safe_acc = _safe_filename(account)
    cfg = load_config()
    bg_list = get_available_backgrounds(safe_acc, cfg)
    files = []
    for p in bg_list:
        src_acc = p.parent.name if p.parent else safe_acc
        files.append({
            "name": p.name,
            "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
            "source_account": src_acc,
            "is_fallback": src_acc != safe_acc,
            "url": f"/api/preview/background/{quote(safe_acc)}/{quote(p.name)}",
        })
    return {"backgrounds": files}


@app.post("/api/assets/backgrounds/{account}/upload")
async def api_upload_background(account: str, file: UploadFile = File(...)):
    import uuid
    safe_acc = _safe_filename(account)
    safe_name = _sanitize_media_upload_name(
        file.filename,
        f"bg_{int(time.time())}",
        (".mp4", ".mov"),
        content_type=file.content_type,
    )
    upload_dir = PROJECT_ROOT / "data" / "uploads" / "backgrounds" / safe_acc
    upload_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = upload_dir / f".tmp_bg_{uuid.uuid4().hex[:8]}{Path(safe_name).suffix}"
    try:
        await _save_upload_stream(file, tmp_path, max_bytes=120 * 1024 * 1024, empty_msg="Выбранный видео-фон пуст (0 байт)")

        valid = await asyncio.to_thread(is_valid_video_file, tmp_path)
        if not valid:
            raise HTTPException(status_code=400, detail="Загруженный файл не является валидным видео MP4/MOV")

        target_path = _unique_target_path(upload_dir, safe_name)
        tmp_path.replace(target_path)
        unhide_asset("backgrounds", target_path.name, account_name=safe_acc)
        return {"status": "ok", "filename": target_path.name}
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass


@app.delete("/api/assets/backgrounds/{account}/{filename}")
def api_delete_background(account: str, filename: str):
    """Deletes uploaded background physically, or adds assets/... background to hidden_assets."""
    safe_acc = _safe_filename(account)
    safe_name = _safe_filename(filename)
    upload_file = PROJECT_ROOT / "data" / "uploads" / "backgrounds" / safe_acc / safe_name
    if upload_file.exists():
        try:
            upload_file.unlink()
        except Exception as e:
            logger.warning(f"Failed deleting uploaded background {upload_file}: {e}")

    # Mark as hidden in data/config.yaml for assets/...
    asset_rel = f"assets/backgrounds/{safe_acc}/{safe_name}"
    asset_file = PROJECT_ROOT / asset_rel
    add_hidden_asset("backgrounds", asset_rel)
    add_hidden_asset("backgrounds", safe_name)
    if asset_file.exists():
        try:
            asset_file.unlink()
        except Exception:
            pass

    return {"status": "ok"}


@app.get("/api/assets/music")
def api_get_music():
    """Returns available music audio tracks, excluding hidden_assets."""
    music_list = get_available_music()
    tracks = []
    for p in music_list:
        tracks.append({
            "name": p.name,
            "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
            "url": f"/api/preview/music/{quote(p.name)}",
        })
    return {"tracks": tracks}


def _probe_audio_stream(media_path: Path) -> bool:
    """Checks via ffprobe whether media_path contains at least one valid audio stream."""
    try:
        ffprobe_bin = get_ffprobe_bin()
        res = subprocess.run(
            [
                ffprobe_bin, "-v", "error", "-select_streams", "a:0",
                "-show_entries", "stream=codec_type", "-of", "csv=p=0",
                str(media_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return res.returncode == 0 and "audio" in (res.stdout or "").lower()
    except Exception:
        return False


def _convert_to_mp3_sync(src_path: Path, dst_mp3: Path) -> bool:
    """Extracts / transcodes audio track from audio or video file to clean stereo 44.1 kHz MP3."""
    try:
        ffmpeg_bin = get_ffmpeg_bin()
        res = subprocess.run(
            [
                ffmpeg_bin, "-y", "-threads", "1",
                "-i", str(src_path),
                "-vn", "-ac", "2", "-ar", "44100",
                "-c:a", "libmp3lame", "-q:a", "2",
                str(dst_mp3),
            ],
            capture_output=True,
            timeout=60,
        )
        return res.returncode == 0 and dst_mp3.exists() and dst_mp3.stat().st_size > 100
    except Exception as e:
        logger.warning(f"Audio MP3 conversion failed for {src_path.name}: {e}")
        return False


@app.post("/api/assets/music/upload")
async def api_upload_music(file: UploadFile = File(...)):
    import uuid
    # .ogg is converted to .mp3 so iOS Safari <audio> preview and FFmpeg both work cleanly
    direct_audio_exts = (".mp3", ".wav", ".m4a", ".aac")
    convertible_exts = (".ogg", ".flac", ".opus", ".caf", ".webm", ".mp4", ".mov", ".m4v", ".bin")
    all_exts = direct_audio_exts + convertible_exts

    safe_name = _sanitize_media_upload_name(
        file.filename,
        f"track_{int(time.time())}",
        all_exts,
        content_type=file.content_type,
        allow_unknown_ext_fallback=".bin",
    )
    upload_dir = PROJECT_ROOT / "data" / "uploads" / "music"
    upload_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(safe_name).suffix.lower()
    stem = Path(safe_name).stem

    tmp_src = upload_dir / f".tmp_in_{uuid.uuid4().hex[:8]}{ext}"
    tmp_out = upload_dir / f".tmp_out_{uuid.uuid4().hex[:8]}.mp3"
    try:
        await _save_upload_stream(file, tmp_src, max_bytes=60 * 1024 * 1024, empty_msg="Загруженный аудиофайл пуст (0 байт)")
        has_audio = await asyncio.to_thread(_probe_audio_stream, tmp_src)
        if not has_audio:
            raise HTTPException(
                status_code=400,
                detail="В выбранном файле не найдена аудиодорожка или формат повреждён",
            )

        if ext in convertible_exts:
            ok = await asyncio.to_thread(_convert_to_mp3_sync, tmp_src, tmp_out)
            if not ok:
                raise HTTPException(
                    status_code=400,
                    detail="Не удалось извлечь или сконвертировать аудиодорожку в MP3",
                )
            final_path = _unique_target_path(upload_dir, f"{stem}.mp3")
            tmp_out.replace(final_path)
            unhide_asset("music", final_path.name)
            return {"status": "ok", "filename": final_path.name, "converted": True}

        final_path = _unique_target_path(upload_dir, safe_name)
        tmp_src.replace(final_path)
        unhide_asset("music", final_path.name)
        return {"status": "ok", "filename": final_path.name, "converted": False}
    finally:
        for t in (tmp_src, tmp_out):
            if t.exists():
                try:
                    t.unlink(missing_ok=True)
                except Exception:
                    pass


@app.delete("/api/assets/music/{filename}")
def api_delete_music(filename: str):
    """Deletes uploaded music physically, or adds assets/... music to hidden_assets."""
    safe_name = _safe_filename(filename)
    upload_file = PROJECT_ROOT / "data" / "uploads" / "music" / safe_name
    if upload_file.exists():
        try:
            upload_file.unlink()
        except Exception as e:
            logger.warning(f"Failed deleting uploaded music {upload_file}: {e}")

    # Mark as hidden in data/config.yaml for assets/...
    asset_rel = f"assets/music/{safe_name}"
    asset_file = PROJECT_ROOT / asset_rel
    add_hidden_asset("music", asset_rel)
    add_hidden_asset("music", safe_name)
    if asset_file.exists():
        try:
            asset_file.unlink()
        except Exception:
            pass

    return {"status": "ok"}


@app.post("/api/assets/preview-circle/upload")
async def api_upload_preview_circle(file: UploadFile = File(...)):
    """Uploads a custom preview circle video for real-time interactive preview in studio."""
    import uuid
    safe_name = _sanitize_media_upload_name(
        file.filename,
        f"preview_{int(time.time())}",
        (".mp4", ".mov", ".m4v"),
        content_type=file.content_type,
    )
    if Path(safe_name).suffix.lower() not in (".mp4", ".mov", ".m4v"):
        raise HTTPException(status_code=400, detail="Формат должен быть MP4 или MOV")

    uploads_dir = PROJECT_ROOT / "data" / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    target_path = uploads_dir / "preview_circle.mp4"
    tmp_path = uploads_dir / f".tmp_preview_{uuid.uuid4().hex[:8]}{Path(safe_name).suffix.lower()}"

    try:
        await _save_upload_stream(file, tmp_path, max_bytes=60 * 1024 * 1024, empty_msg="Загруженный видеофайл пуст (0 байт)")
        valid = await asyncio.to_thread(is_valid_video_file, tmp_path)
        if not valid:
            raise HTTPException(status_code=400, detail="Загруженный файл не является валидным видео")

        tmp_path.replace(target_path)

        # Invalidate frame cache
        if CACHE_DIR.exists():
            for cf in CACHE_DIR.glob("preview_circle*"):
                try:
                    cf.unlink(missing_ok=True)
                except Exception:
                    pass
        return {"ok": True, "message": "Тестовый кружок успешно загружен"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error uploading preview circle: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass


@app.delete("/api/assets/preview-circle")
def api_delete_preview_circle():
    """Resets preview circle back to standard assets/samples/test_circle.mp4."""
    target_path = PROJECT_ROOT / "data" / "uploads" / "preview_circle.mp4"
    if target_path.exists():
        try:
            target_path.unlink()
        except Exception as e:
            logger.warning(f"Error removing preview_circle.mp4: {e}")

    # Invalidate frame cache
    if CACHE_DIR.exists():
        for cf in CACHE_DIR.glob("preview_circle*"):
            try:
                cf.unlink(missing_ok=True)
            except Exception:
                pass
    return {"ok": True, "message": "Сброшено к стандартному кружку"}


class SetDefaultCoverRequest(BaseModel):
    cover_path: Optional[str] = ""


class SetVideoCoverRequest(BaseModel):
    cover_path: Optional[str] = None


@app.get("/api/assets/covers")
def api_get_covers():
    """Returns available video cover images and current default cover."""
    covers_dirs = [
        PROJECT_ROOT / "data" / "uploads" / "covers",
        PROJECT_ROOT / "assets" / "covers",
    ]
    covers = []
    seen = set()
    for cdir in covers_dirs:
        if cdir.exists():
            for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
                for p in cdir.glob(ext):
                    if p.name not in seen:
                        seen.add(p.name)
                        rel_path = str(p.relative_to(PROJECT_ROOT)).replace("\\", "/")
                        covers.append({
                            "name": p.name,
                            "rel_path": rel_path,
                            "size_kb": round(p.stat().st_size / 1024, 1),
                            "url": f"/api/preview/cover/{quote(p.name)}",
                        })
    cfg = load_config(CONFIG_PATH)
    default_cover = cfg.get("default_cover") or cfg.get("paths", {}).get("default_cover", "")
    return {
        "covers": covers,
        "default_cover": default_cover,
        "default_cover_url": f"/api/preview/cover/{quote(Path(default_cover).name)}" if default_cover else None,
    }


@app.get("/api/preview/cover/{filename}")
def api_preview_cover(filename: str):
    """Serves a cover image for preview."""
    safe_name = _safe_filename(filename)
    for cdir in [PROJECT_ROOT / "data" / "uploads" / "covers", PROJECT_ROOT / "assets" / "covers"]:
        p = cdir / safe_name
        if p.exists() and p.is_file():
            ext = p.suffix.lower()
            media_type = "image/jpeg" if ext in (".jpg", ".jpeg") else f"image/{ext.lstrip('.')}"
            return FileResponse(p, media_type=media_type)
    raise HTTPException(status_code=404, detail="Cover file not found")


def _ffmpeg_cover_fallback_sync(temp_input: Path, target_path: Path, tmp_recomp: Path) -> bool:
    """Converts fallback cover image to baseline 1080x1920 YUV420p JPEG without EXIF/ICC."""
    try:
        ffmpeg_bin = get_ffmpeg_bin()
        cmd = [
            ffmpeg_bin, "-y", "-threads", "1", "-i", str(temp_input),
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920",
            "-pix_fmt", "yuvj420p", "-map_metadata", "-1",
            "-q:v", "2",
            str(target_path),
        ]
        res = subprocess.run(cmd, capture_output=True, timeout=15)
        if res.returncode == 0 and target_path.exists() and target_path.stat().st_size > 0:
            if target_path.stat().st_size > 8 * 1024 * 1024:
                res2 = subprocess.run([
                    ffmpeg_bin, "-y", "-threads", "1", "-i", str(target_path),
                    "-pix_fmt", "yuvj420p", "-map_metadata", "-1",
                    "-q:v", "5",
                    str(tmp_recomp),
                ], capture_output=True, timeout=15)
                if res2.returncode == 0 and tmp_recomp.exists() and tmp_recomp.stat().st_size > 0:
                    tmp_recomp.replace(target_path)
            return True
    except Exception as fe:
        logger.warning(f"FFmpeg fallback failed for cover: {fe}")
    return False


@app.post("/api/assets/covers/upload")
async def api_upload_cover(file: UploadFile = File(...), set_as_default: bool = Query(True)):
    """
    Uploads a cover image (streamed without RAM spikes), automatically corrects EXIF rotation,
    crops/resizes to standard 9:16 vertical 1080x1920 sRGB 4:2:0 JPEG for Meta Reels API,
    and backs up to assets/covers.
    """
    import uuid
    from modules.publisher import prepare_meta_compliant_cover

    upload_dir = PROJECT_ROOT / "data" / "uploads" / "covers"
    upload_dir.mkdir(parents=True, exist_ok=True)
    assets_dir = PROJECT_ROOT / "assets" / "covers"
    assets_dir.mkdir(parents=True, exist_ok=True)

    orig_stem = Path(file.filename or "cover").stem
    safe_stem = "".join([c for c in orig_stem if c.isascii() and (c.isalnum() or c in ("-", "_"))])[:24] or f"cover_{int(time.time())}"
    target_filename = f"{safe_stem}_{uuid.uuid4().hex[:8]}.jpg"
    target_path = upload_dir / target_filename
    temp_input = upload_dir / f".tmp_in_{uuid.uuid4().hex[:8]}"
    tmp_recomp = upload_dir / f".tmp_recomp_{uuid.uuid4().hex[:8]}.jpg"

    processed = False
    try:
        await _save_upload_stream(file, temp_input, max_bytes=25 * 1024 * 1024, empty_msg="Uploaded file is empty")
        norm = await asyncio.to_thread(prepare_meta_compliant_cover, temp_input, (1080, 1920), target_path)
        if norm and norm.exists() and norm.stat().st_size > 0:
            processed = True
        else:
            logger.warning("PIL cover processing failed or unreadable. Trying FFmpeg fallback...")
            processed = await asyncio.to_thread(_ffmpeg_cover_fallback_sync, temp_input, target_path, tmp_recomp)
    finally:
        for tmpf in (temp_input, tmp_recomp):
            if tmpf.exists():
                try:
                    tmpf.unlink(missing_ok=True)
                except Exception:
                    pass

    if not processed or not target_path.exists() or target_path.stat().st_size == 0:
        if target_path.exists():
            try:
                target_path.unlink(missing_ok=True)
            except Exception:
                pass
        raise HTTPException(status_code=400, detail="Неподдерживаемый формат изображения. Загрузите JPG или PNG.")

    # 6. Also backup copy to assets/covers so the cover survives container redeployments
    try:
        shutil.copy2(target_path, assets_dir / target_filename)
    except Exception:
        pass

    rel_path = str(target_path.relative_to(PROJECT_ROOT)).replace("\\", "/")

    if set_as_default:
        cfg = load_config(CONFIG_PATH)
        if not isinstance(cfg, dict):
            cfg = {}
        cfg["default_cover"] = rel_path
        if not isinstance(cfg.get("paths"), dict):
            cfg["paths"] = {}
        cfg["paths"]["default_cover"] = rel_path
        save_config(cfg, CONFIG_PATH)

        root_cfg = PROJECT_ROOT / "config.yaml"
        if root_cfg.exists() and root_cfg != CONFIG_PATH:
            try:
                rcfg = load_config(root_cfg)
                if not isinstance(rcfg, dict):
                    rcfg = {}
                rcfg["default_cover"] = rel_path
                if not isinstance(rcfg.get("paths"), dict):
                    rcfg["paths"] = {}
                rcfg["paths"]["default_cover"] = rel_path
                save_config(rcfg, root_cfg)
            except Exception:
                pass

    return {
        "status": "ok",
        "filename": target_filename,
        "rel_path": rel_path,
        "url": f"/api/preview/cover/{target_filename}",
        "set_as_default": set_as_default,
    }


def _validate_cover_path_in_project(raw_path: str) -> str:
    """Validates a cover path stays within allowed cover roots and returns normalized relative path or raises 400."""
    raw_clean = raw_path.strip().replace("\\", "/")
    p = Path(raw_clean)
    if ".." in p.parts:
        raise HTTPException(status_code=400, detail="Недопустимый путь обложки")
    resolved = p.resolve() if p.is_absolute() else (PROJECT_ROOT / p).resolve()
    allowed_roots = [
        (PROJECT_ROOT / "data" / "uploads" / "covers").resolve(),
        (PROJECT_ROOT / "assets" / "covers").resolve(),
        (PROJECT_ROOT / "assets").resolve(),
        (PROJECT_ROOT / "data").resolve(),
    ]
    if not resolved.is_relative_to(PROJECT_ROOT.resolve()) or not any(
        resolved.is_relative_to(root) for root in allowed_roots
    ):
        raise HTTPException(status_code=400, detail="Недопустимый путь обложки")
    return str(resolved.relative_to(PROJECT_ROOT.resolve())).replace("\\", "/")


@app.post("/api/settings/default-cover")
def api_set_default_cover(payload: SetDefaultCoverRequest):
    """Sets or clears global default cover for all published Reels."""
    raw_cover = payload.cover_path.strip() if payload.cover_path else ""
    cover_path = _validate_cover_path_in_project(raw_cover) if raw_cover else ""
    cfg = load_config(CONFIG_PATH)
    if not isinstance(cfg, dict):
        cfg = {}
    cfg["default_cover"] = cover_path
    if not isinstance(cfg.get("paths"), dict):
        cfg["paths"] = {}
    cfg["paths"]["default_cover"] = cover_path
    save_config(cfg, CONFIG_PATH)

    root_cfg = PROJECT_ROOT / "config.yaml"
    if root_cfg.exists() and root_cfg != CONFIG_PATH:
        try:
            rcfg = load_config(root_cfg)
            if not isinstance(rcfg, dict):
                rcfg = {}
            rcfg["default_cover"] = cover_path
            if not isinstance(rcfg.get("paths"), dict):
                rcfg["paths"] = {}
            rcfg["paths"]["default_cover"] = cover_path
            save_config(rcfg, root_cfg)
        except Exception:
            pass

    return {"status": "ok", "default_cover": cover_path}


@app.post("/api/debug/test-cover-reachability")
async def api_test_cover_reachability():
    """Diagnoses cover image Meta compliance and external reachability with Meta crawler User-Agent."""
    from modules.config import get_effective_cover_path
    from modules.publisher import async_temp_public_cover_url, prepare_meta_compliant_cover
    from modules.storage_r2 import is_r2_configured
    from PIL import Image, JpegImagePlugin

    cfg = load_config(CONFIG_PATH)
    eff = get_effective_cover_path(None, None, cfg)
    if not eff or not eff.exists():
        return {
            "ok": False,
            "message": "Активная обложка не найдена. Загрузите изображение в настройках.",
        }

    meta_cov = await asyncio.to_thread(prepare_meta_compliant_cover, eff, (1080, 1920))
    if not meta_cov or not meta_cov.exists():
        return {
            "ok": False,
            "message": f"Файл обложки '{eff.name}' повреждён или не декодируется как изображение.",
        }

    try:
        with Image.open(meta_cov) as im:
            info_spec = f"{im.format} {im.mode} {im.size[0]}x{im.size[1]} subsampling={JpegImagePlugin.get_sampling(im)}"
        size_kb = round(meta_cov.stat().st_size / 1024, 1)

        r2_mode = is_r2_configured()
        try:
            async with async_temp_public_cover_url(meta_cov) as test_url:
                headers = {"User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)"}
                is_presigned_get = ("X-Amz-Signature=" in test_url)
                if is_presigned_get:
                    r_head = None
                    r_get = await asyncio.to_thread(
                        requests.get,
                        test_url,
                        headers={**headers, "Range": "bytes=0-1023"},
                        timeout=10,
                        allow_redirects=True,
                    )
                    head_status = None
                    get_ok = r_get.status_code in (200, 206)
                else:
                    r_head = await asyncio.to_thread(requests.head, test_url, headers=headers, timeout=10, allow_redirects=True)
                    r_get = await asyncio.to_thread(requests.get, test_url, headers=headers, timeout=10, allow_redirects=True)
                    head_status = r_head.status_code
                    get_ok = (r_head.status_code == 200 and r_get.status_code == 200)

                hits = 0
                if "/public_media/" in test_url:
                    tok = test_url.rsplit("/public_media/", 1)[-1].split(".")[0]
                    hits = len(get_public_media_hits(tok))

                ct = r_get.headers.get("content-type", "")
                ok = get_ok and ct.startswith("image/")
                mode_label = "Cloudflare R2 (Presigned)" if is_presigned_get else ("Cloudflare R2" if r2_mode else "Direct /public_media/")
                if is_presigned_get and ok:
                    msg = (
                        f"⚠️ {mode_label}: {info_spec} ({size_kb} KB), GET={r_get.status_code}, Content-Type={ct}. "
                        "Внимание: R2_PUBLIC_BASE_URL не задан — presigned S3 URL отклоняет HEAD-запросы (403); задайте R2_PUBLIC_BASE_URL (https://pub-xxx.r2.dev) для 100% совместимости с Meta."
                    )
                elif ok:
                    msg = f"✅ {mode_label}: {info_spec} ({size_kb} KB), HEAD={head_status}, GET={r_get.status_code}, Content-Type={ct}"
                else:
                    msg = f"❌ {mode_label} вернул HEAD={head_status} / GET={r_get.status_code}. "
                    if (head_status == 403 or r_get.status_code == 403) and not r2_mode:
                        msg += "Если используете Railway (.up.railway.app), его Fastly Edge часто блокирует facebookexternalhit с 403 — включите Cloudflare R2."

                return {
                    "ok": ok,
                    "mode": mode_label,
                    "spec": f"{info_spec}, {size_kb} KB",
                    "url": test_url,
                    "head_status": head_status,
                    "get_status": r_get.status_code,
                    "content_type": ct,
                    "hits_recorded": hits,
                    "message": msg,
                }
        except Exception as e:
            return {"ok": False, "spec": f"{info_spec}, {size_kb} KB", "message": f"❌ Ошибка проверки URL: {e}"}
    finally:
        if meta_cov != eff and meta_cov.exists():
            try:
                meta_cov.unlink(missing_ok=True)
            except Exception:
                pass


@app.delete("/api/assets/covers/{filename}")
def api_delete_cover(filename: str):
    """Deletes an uploaded cover image file."""
    safe_name = _safe_filename(filename)
    for cdir in [PROJECT_ROOT / "data" / "uploads" / "covers", PROJECT_ROOT / "assets" / "covers"]:
        p = cdir / safe_name
        if p.exists() and p.is_file():
            try:
                p.unlink()
            except Exception as e:
                logger.warning(f"Failed to delete cover {p}: {e}")

    # If it was default_cover, clear it
    cfg = load_config(CONFIG_PATH)
    if not isinstance(cfg, dict):
        cfg = {}
    default_cover = str(cfg.get("default_cover") or "")
    paths_dict = cfg.get("paths") if isinstance(cfg.get("paths"), dict) else {}
    paths_def_cover = str(paths_dict.get("default_cover") or "")
    if (default_cover and Path(default_cover).name == safe_name) or (
        paths_def_cover and Path(paths_def_cover).name == safe_name
    ):
        cfg["default_cover"] = ""
        if isinstance(cfg.get("paths"), dict) and "default_cover" in cfg["paths"]:
            cfg["paths"]["default_cover"] = ""
        save_config(cfg, CONFIG_PATH)
        root_cfg = PROJECT_ROOT / "config.yaml"
        if root_cfg.exists() and root_cfg != CONFIG_PATH:
            try:
                rcfg = load_config(root_cfg)
                if isinstance(rcfg, dict):
                    rcfg["default_cover"] = ""
                    if isinstance(rcfg.get("paths"), dict) and "default_cover" in rcfg["paths"]:
                        rcfg["paths"]["default_cover"] = ""
                    save_config(rcfg, root_cfg)
            except Exception:
                pass

    return {"status": "ok"}


@app.post("/api/queue/{video_id}/cover")
def api_set_video_cover(video_id: int, payload: SetVideoCoverRequest):
    """Sets or clears custom cover for a specific video in the queue."""
    video = get_video_by_id(video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    raw_cpath = payload.cover_path.strip() if payload.cover_path else ""
    cpath = _validate_cover_path_in_project(raw_cpath) if raw_cpath else None
    update_video(video_id=video_id, cover_path=cpath)
    return {"status": "ok", "video_id": video_id, "cover_path": cpath}


@app.get("/api/volume-disk-usage")
def api_volume_disk_usage():
    """Returns disk statistics for persistent Volume (/app/data, 500 MB limit)."""
    return get_data_dir_stats()


@app.post("/api/cleanup-temp-files")
def api_cleanup_temp_files():
    """Purges temporary test renders and failed/rejected files to free Volume space."""
    res = cleanup_temporary_files()
    return {"status": "ok", **res}


@app.post("/api/collector/run")
def api_collector_run():
    """Triggers one-time Telegram public channel scraper."""
    from modules.collector import collect_from_all_channels
    count = collect_from_all_channels()
    return {"status": "ok", "collected": count, "active_queue": count_active_queue()}


class VerifyTokenRequest(BaseModel):
    account: str = "acc1"
    token: Optional[str] = None
    ig_user_id: Optional[str] = None


@app.post("/api/instagram/verify-token")
def api_verify_instagram_token(payload: VerifyTokenRequest):
    """
    Verifies Instagram Graph API token.
    Supports:
    1. Meta Unified Login / System User permanent tokens (EAA...):
       - Uses graph.facebook.com/v24.0
       - Verifies ig_user_id if provided or auto-discovers via me/assigned_instagram_accounts
       - Marks token as permanent ('Бессрочный (Unified Login)')
    2. Instagram Login tokens (IG...):
       - Uses graph.instagram.com/v24.0
       - Checks user profile and 60-day expiration
    """
    acc = payload.account
    token = payload.token.strip() if payload.token else ""
    ig_user_id = payload.ig_user_id.strip() if payload.ig_user_id else ""

    cfg = load_config(CONFIG_PATH)
    acc_cfg = ((cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}).get(acc) or {}

    if not token:
        # Load from DB or env or config
        acc_state = get_account_state(acc)
        if acc_state and acc_state.get("access_token"):
            token = acc_state["access_token"]
        else:
            token = (
                os.getenv(f"IG_{acc.upper()}_ACCESS_TOKEN", "").strip()
                or os.getenv(f"IG_{acc.upper().replace('.', '_').replace('-', '_')}_ACCESS_TOKEN", "").strip()
                or str(acc_cfg.get("access_token", "")).strip()
            )

    if not token:
        return {"status": "error", "message": "Токен не указан. Введите токен и нажмите «Проверить токен»."}

    try:
        if token.startswith("EAA"):
            # Meta Unified Login / System User token via graph.facebook.com
            fb_base = "https://graph.facebook.com/v24.0"
            discovered_id = None
            discovered_username = None

            # Case A: ig_user_id is provided
            if ig_user_id:
                if not ig_user_id.isdigit():
                    return {"status": "error", "message": "Некорректный Instagram User ID: ожидается числовой ID."}
                resp = requests.get(
                    f"{fb_base}/{ig_user_id}",
                    params={
                        "fields": "id,username,name,followers_count",
                        "access_token": token,
                    },
                    timeout=15,
                )
                data = resp.json()
                if resp.ok and "id" in data:
                    discovered_id = str(data["id"])
                    discovered_username = data.get("username") or data.get("name") or discovered_id
                else:
                    err = data.get("error", {})
                    err_msg = err.get("message") or str(data)
                    err_code = err.get("code")
                    code_str = f" [Code {err_code}]" if err_code else ""
                    return {"status": "error", "message": f"Ошибка Meta API{code_str}: {err_msg}"}
            else:
                # Case B: Auto-discover via me/assigned_instagram_accounts
                resp = requests.get(
                    f"{fb_base}/me/assigned_instagram_accounts",
                    params={"fields": "id,username", "access_token": token},
                    timeout=15,
                )
                data = resp.json()
                if resp.ok and data.get("data"):
                    item = data["data"][0]
                    discovered_id = str(item.get("id"))
                    discovered_username = item.get("username", "")
                else:
                    # Fallback to me/accounts?fields=instagram_business_account{id,username}
                    resp2 = requests.get(
                        f"{fb_base}/me/accounts",
                        params={"fields": "instagram_business_account{id,username}", "access_token": token},
                        timeout=15,
                    )
                    data2 = resp2.json()
                    if resp2.ok and data2.get("data"):
                        for page in data2["data"]:
                            ig_acc = page.get("instagram_business_account")
                            if ig_acc and "id" in ig_acc:
                                discovered_id = str(ig_acc["id"])
                                discovered_username = ig_acc.get("username", "")
                                break

                if not discovered_id:
                    err = data.get("error", {})
                    if err:
                        err_msg = err.get("message") or str(data)
                        err_code = err.get("code")
                        code_str = f" [Code {err_code}]" if err_code else ""
                        return {"status": "error", "message": f"Ошибка Meta API{code_str}: {err_msg}"}
                    return {
                        "status": "error",
                        "message": "Не удалось автоматически найти привязанный Instagram-аккаунт. Укажите числовой Instagram User ID вручную в поле аккаунта.",
                    }

            # Auto-update in DB
            now_str = datetime.now(timezone.utc).isoformat()
            init_account(acc, access_token=token)
            update_account_state(acc, access_token=token, token_updated_at=now_str)

            return {
                "status": "ok",
                "ig_user_id": discovered_id,
                "username": discovered_username or discovered_id,
                "account_type": "UNIFIED_SYSTEM_USER",
                "days_left": "Бессрочный (Unified Login)",
                "warning": None,
                "message": f"Токен валиден! Пользователь: @{discovered_username or discovered_id} (ID: {discovered_id}, Unified Login / System User).",
            }

        else:
            # Standard Instagram Login token via graph.instagram.com
            url = "https://graph.instagram.com/v24.0/me"
            resp = requests.get(
                url,
                params={
                    "fields": "id,username,account_type",
                    "access_token": token,
                },
                timeout=15,
            )
            data = resp.json()
            if not resp.ok or "id" not in data:
                err = data.get("error", {})
                err_msg = err.get("message") or str(data)
                err_code = err.get("code")
                code_str = f" [Code {err_code}]" if err_code else ""
                return {"status": "error", "message": f"Ошибка Meta API{code_str}: {err_msg}"}

            ig_id = str(data.get("id"))
            username = data.get("username", "")
            acc_type = data.get("account_type", "UNKNOWN")

            # Auto-update in DB
            now_str = datetime.now(timezone.utc).isoformat()
            init_account(acc, access_token=token)
            update_account_state(acc, access_token=token, token_updated_at=now_str)

            # Check days remaining
            acc_state = get_account_state(acc)
            updated_at_str = acc_state.get("token_updated_at") if acc_state else None
            days_left = 60
            if updated_at_str:
                try:
                    dt = datetime.fromisoformat(updated_at_str)
                    days_passed = (datetime.now(timezone.utc) - dt).total_seconds() / 86400
                    days_left = max(0, int(60 - days_passed))
                except Exception:
                    pass

            warning = None
            if acc_type.upper() not in ("BUSINESS", "MEDIA_CREATOR"):
                warning = f"Тип аккаунта: {acc_type}. Для публикации Reels через официальный API Meta рекомендует профессиональный аккаунт (Business или Creator)."

            return {
                "status": "ok",
                "ig_user_id": ig_id,
                "username": username,
                "account_type": acc_type,
                "days_left": days_left,
                "warning": warning,
                "message": f"Токен валиден! Пользователь: @{username} (ID: {ig_id}, тип: {acc_type}).",
            }
    except Exception as e:
        return {"status": "error", "message": f"Не удалось подключиться к Meta API: {e}"}


@app.post("/api/vk/verify-token")
def api_verify_vk_token(data: Dict[str, Any]):
    """Verifies a VK User access token (and optional group_id) against VK API v5.199."""
    token = str(data.get("token") or "").strip()
    group_id = str(data.get("group_id") or "").strip()
    if not token:
        return {"status": "error", "message": "Введите VK Access Token для проверки."}

    try:
        resp = requests.post(
            "https://api.vk.ru/method/users.get",
            data={"access_token": token, "v": "5.199"},
            timeout=15,
        )
        res = resp.json()
        if "error" in res:
            err = res["error"]
            err_code = err.get("error_code")
            if err_code == 27:
                return {
                    "status": "error",
                    "message": "Ошибка VK API [27]: передан токен сообщества, но методы VK Видео/Клипов (video.save / shortVideo.create) требуют токен пользователя с правами video, offline, wall, groups.",
                }
            return {
                "status": "error",
                "message": f"Ошибка VK API [{err_code}]: {err.get('error_msg')}",
            }

        users = res.get("response") or []
        owner_label = "Сообщество / токен группы"
        if users:
            u = users[0]
            owner_label = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip() + f" (id{u.get('id')})"

        group_label = ""
        if group_id:
            gid_clean = group_id.lstrip("-")
            gresp = requests.post(
                "https://api.vk.ru/method/groups.getById",
                data={"group_id": gid_clean, "access_token": token, "v": "5.199"},
                timeout=15,
            )
            gres = gresp.json()
            if "error" in gres:
                err = gres["error"]
                return {
                    "status": "error",
                    "message": f"Пользователь проверен ({owner_label}), но ошибка group_id={group_id}: [{err.get('error_code')}] {err.get('error_msg')}",
                }
            resp_obj = gres.get("response")
            if isinstance(resp_obj, dict):
                glist = resp_obj.get("groups") or []
            elif isinstance(resp_obj, list):
                glist = resp_obj
            else:
                glist = []
            if glist and isinstance(glist, list) and isinstance(glist[0], dict):
                group_label = glist[0].get("name") or f"club{gid_clean}"

        msg = f"VK токен валиден! Профиль: {owner_label}."
        if group_label:
            msg += f" Сообщество: {group_label}."
        return {
            "status": "ok",
            "owner": owner_label,
            "group_name": group_label,
            "message": msg,
        }
    except Exception as e:
        return {"status": "error", "message": f"Не удалось подключиться к VK API: {e}"}


@app.post("/api/youtube/verify-token")
def api_verify_youtube_token(data: Dict[str, Any]):
    """Exchanges YouTube OAuth2 refresh_token for access_token and fetches channel info."""
    client_id = str(data.get("client_id") or "").strip()
    client_secret = str(data.get("client_secret") or "").strip()
    refresh_token = str(data.get("refresh_token") or "").strip()
    if not (client_id and client_secret and refresh_token):
        return {
            "status": "error",
            "message": "Заполните Client ID, Client Secret и Refresh Token (можно получить через scripts/make_yt_token.py).",
        }

    try:
        from modules.publisher import get_youtube_access_token
        access_token = get_youtube_access_token(client_id, client_secret, refresh_token)
        resp = requests.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "snippet", "mine": "true"},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15,
        )
        res = resp.json()
        if not resp.ok:
            err_msg = (res.get("error") or {}).get("message") or str(res)
            return {"status": "error", "message": f"Ошибка YouTube Data API: {err_msg}"}

        items = res.get("items") or []
        if not items:
            return {
                "status": "error",
                "message": "Токен обновлён, но на этом Google-аккаунте не найден канал YouTube.",
            }
        ch = items[0]
        title = (ch.get("snippet") or {}).get("title") or ch.get("id")
        return {
            "status": "ok",
            "channel_id": ch.get("id"),
            "channel_title": title,
            "message": f"YouTube OAuth валиден! Канал: {title} (ID: {ch.get('id')}).",
        }
    except Exception as e:
        return {"status": "error", "message": f"Ошибка проверки YouTube OAuth: {e}"}


_YT_OAUTH_STATES: Dict[str, Dict[str, Any]] = {}


def _sanitize_env_prefix(acc_name: str) -> str:
    return re.sub(r"[.-]", "_", str(acc_name or "yt1").strip().upper())


@app.post("/api/youtube/oauth/start")
def api_youtube_oauth_start(data: Dict[str, Any], request: Request):
    """Generates a Google OAuth2 authorization URL directly usable from Studio Web UI."""
    from urllib.parse import urlencode, urlparse
    acc = str(data.get("account") or "yt1").strip()
    client_id = str(data.get("client_id") or "").strip()
    client_secret = str(data.get("client_secret") or "").strip()
    if not (client_id and client_secret):
        return {"status": "error", "message": "Сначала введите OAuth2 Client ID и Client Secret."}

    base_url = str(data.get("origin") or "").strip().rstrip("/")
    parsed_origin = urlparse(base_url) if base_url else None
    req_host = (urlparse(str(request.base_url)).netloc or "").lower()
    if (
        not base_url
        or not parsed_origin
        or parsed_origin.scheme not in ("http", "https")
        or (req_host and parsed_origin.netloc.lower() != req_host)
    ):
        base_url = str(request.base_url).rstrip("/")
    redirect_uri = f"{base_url}/api/youtube/oauth/callback"

    san = _sanitize_env_prefix(acc)
    _persist_env_updates({
        f"YT_{san}_CLIENT_ID": client_id,
        f"YT_{san}_CLIENT_SECRET": client_secret,
    })

    # Clean expired states (>15 min)
    now_ts = time.time()
    for st_k in [k for k, v in _YT_OAUTH_STATES.items() if now_ts - v.get("ts", 0) > 900]:
        _YT_OAUTH_STATES.pop(st_k, None)

    state = secrets.token_urlsafe(24)
    _YT_OAUTH_STATES[state] = {
        "account": acc,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "ts": now_ts,
    }
    params = urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly",
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    })
    return {
        "status": "ok",
        "auth_url": f"https://accounts.google.com/o/oauth2/v2/auth?{params}",
        "redirect_uri": redirect_uri,
    }


@app.get("/api/youtube/oauth/callback", response_class=HTMLResponse)
def api_youtube_oauth_callback(
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
):
    """Handles Google OAuth2 redirect, exchanges code for refresh_token, and stores it in data/.env."""
    import html as _html
    if error:
        return HTMLResponse(
            f"<h2>❌ Google OAuth отклонён: {_html.escape(error)}</h2>"
            f"<p><a href='/?tab=config'>Вернуться в Reels Factory Studio</a></p>",
            status_code=400,
        )
    st_data = _YT_OAUTH_STATES.pop(state or "", None)
    if not code or not st_data or (time.time() - st_data.get("ts", 0) > 900):
        return HTMLResponse(
            "<h2>❌ Сессия OAuth устарела или неверна.</h2>"
            "<p>Откройте вкладку «Площадки и API» и запустите вход через Google заново.</p>"
            "<p><a href='/?tab=config'>Вернуться в Reels Factory Studio</a></p>",
            status_code=400,
        )

    try:
        resp = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": st_data["client_id"],
                "client_secret": st_data["client_secret"],
                "redirect_uri": st_data["redirect_uri"],
                "grant_type": "authorization_code",
            },
            timeout=20,
        )
        tok_data = resp.json()
        refresh_token = tok_data.get("refresh_token")
        if not resp.ok or not refresh_token:
            safe_err = tok_data.get("error_description") or tok_data.get("error") or f"HTTP {resp.status_code} (refresh_token missing)"
            return HTMLResponse(
                f"<h2>❌ Не удалось получить Refresh Token</h2><p><code>{_html.escape(str(safe_err))}</code></p>"
                f"<p>Убедитесь, что в OAuth Consent Screen ваш аккаунт добавлен в Test users и выбран доступ offline.</p>"
                f"<p><a href='/?tab=config'>Вернуться в Studio</a></p>",
                status_code=400,
            )

        acc = st_data["account"]
        san = _sanitize_env_prefix(acc)
        _persist_env_updates({
            f"YT_{san}_CLIENT_ID": st_data["client_id"],
            f"YT_{san}_CLIENT_SECRET": st_data["client_secret"],
            f"YT_{san}_REFRESH_TOKEN": str(refresh_token),
        })
        redirect_target = f"/?tab=config&yt_connected={quote(acc)}"
        return HTMLResponse(
            f"<!doctype html><html><head><meta charset='utf-8'>"
            f"<meta http-equiv='refresh' content='1;url={redirect_target}'></head>"
            f"<body style='font-family:sans-serif;background:#111;color:#fff;padding:32px;'>"
            f"<h2>✅ YouTube канал успешно подключён для профиля <code>{_html.escape(acc)}</code>!</h2>"
            f"<p>Refresh Token сохранён автоматически. Возвращаем в Studio...</p>"
            f"<p><a href='{redirect_target}' style='color:#4da3ff;'>Нажмите сюда, если перенаправление не сработало</a></p>"
            f"</body></html>"
        )
    except Exception as e:
        return HTMLResponse(f"<h2>❌ Ошибка обмена токена: {_html.escape(str(e))}</h2>", status_code=500)


@app.post("/api/youtube/oauth/exchange")
def api_youtube_oauth_exchange(data: Dict[str, Any]):
    """Manual fallback: exchanges a pasted ?code=... (or callback URL) for refresh_token."""
    from urllib.parse import parse_qs, urlparse
    acc = str(data.get("account") or "yt1").strip()
    client_id = str(data.get("client_id") or "").strip()
    client_secret = str(data.get("client_secret") or "").strip()
    redirect_uri = str(data.get("redirect_uri") or "http://localhost:8765/").strip()
    raw_code = str(data.get("code") or "").strip()
    if "code=" in raw_code:
        parsed = urlparse(raw_code)
        extracted = (parse_qs(parsed.query).get("code") or [""])[0].strip()
        if not extracted:
            m_code = re.search(r"(?:^|[?&])code=([^&\s]+)", raw_code)
            extracted = m_code.group(1).strip() if m_code else ""
        raw_code = extracted
    if not (client_id and client_secret and raw_code):
        return {"status": "error", "message": "Укажите Client ID, Client Secret и код авторизации (code)."}

    try:
        resp = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": raw_code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=20,
        )
        tok_data = resp.json()
        rtok = tok_data.get("refresh_token")
        if not resp.ok or not rtok:
            safe_err = tok_data.get("error_description") or tok_data.get("error") or f"HTTP {resp.status_code}"
            return {"status": "error", "message": f"Ошибка Google OAuth: {safe_err}"}
        san = _sanitize_env_prefix(acc)
        _persist_env_updates({
            f"YT_{san}_CLIENT_ID": client_id,
            f"YT_{san}_CLIENT_SECRET": client_secret,
            f"YT_{san}_REFRESH_TOKEN": str(rtok),
        })
        return {"status": "ok", "message": f"Refresh Token получен и сохранён для {acc}!"}
    except Exception as e:
        return {"status": "error", "message": f"Ошибка обмена code: {e}"}


@app.get("/api/preview/circle-frame-static")
def api_preview_circle_frame_static():
    """Guaranteed static circle frame response that never fails."""
    static_sample = PROJECT_ROOT / "assets" / "samples" / "test_circle.jpg"
    if static_sample.exists():
        return FileResponse(
            static_sample,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )
    raise HTTPException(status_code=404, detail="Static sample circle not found")


@app.get("/api/preview/circle-frame")
def api_preview_circle_frame():
    static_sample = PROJECT_ROOT / "assets" / "samples" / "test_circle.jpg"
    try:
        circle_path = get_test_circle_path()
        if circle_path.exists():
            frame = get_cached_frame(circle_path, timestamp=1.5, is_alpha=False)
            if frame.exists() and frame.suffix.lower() in [".jpg", ".jpeg", ".png", ".webp"] and frame.stat().st_size > 1000:
                f_ext = frame.suffix.lower()
                m_type = "image/png" if f_ext == ".png" else ("image/webp" if f_ext == ".webp" else "image/jpeg")
                return FileResponse(
                    frame,
                    media_type=m_type,
                    headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
                )
    except Exception as e:
        logger.warning(f"Error serving circle frame: {e}")

    # Solid, 100% reliable fallback to static committed test circle image
    if static_sample.exists():
        return FileResponse(
            static_sample,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )
    raise HTTPException(status_code=404, detail="No circle video found")


@app.get("/api/preview/banner-frame")
def api_preview_banner_frame(timestamp: float = Query(2.0)):
    import math
    if not math.isfinite(timestamp) or timestamp < 0:
        timestamp = 0.0
    else:
        timestamp = min(600.0, float(timestamp))
    cfg = load_config()
    paths_cfg = cfg.get("paths", {}) if isinstance(cfg, dict) else {}
    proj_root_res = PROJECT_ROOT.resolve()

    def _safe_within_project(raw_path_str: str) -> Optional[Path]:
        if not raw_path_str:
            return None
        cand = Path(raw_path_str) if Path(raw_path_str).is_absolute() else (PROJECT_ROOT / raw_path_str)
        try:
            res = cand.resolve()
            if res.is_relative_to(proj_root_res) and res.exists() and res.is_file():
                return res
        except OSError:
            return None
        return None

    custom_banner = _safe_within_project(str(paths_cfg.get("banner_custom") or "").strip())
    if custom_banner:
        ext = custom_banner.suffix.lower()
        if ext in (".png", ".webp", ".jpg", ".jpeg"):
            m_type = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
            return FileResponse(
                custom_banner,
                media_type=m_type,
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )
        try:
            frame = get_cached_frame(custom_banner, timestamp=timestamp, is_alpha=True)
            if frame.exists() and frame.suffix.lower() == ".png" and frame.stat().st_size > 1000:
                return FileResponse(
                    frame,
                    media_type="image/png",
                    headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
                )
        except Exception as e:
            logger.warning(f"Error extracting custom banner frame: {e}")

    banner_alpha = PROJECT_ROOT / "assets" / "banner_alpha.mov"
    if not banner_alpha.exists():
        banner_alpha_cfg = _safe_within_project(str(paths_cfg.get("banner_alpha") or "assets/banner_alpha.mov"))
        if banner_alpha_cfg:
            banner_alpha = banner_alpha_cfg
        elif (PROJECT_ROOT / "data" / "banner_alpha.mov").exists():
            banner_alpha = PROJECT_ROOT / "data" / "banner_alpha.mov"

    # If banner_alpha.mov is not ready yet, return static banner preview png
    if not banner_alpha.exists():
        for preview_png in (PROJECT_ROOT / "assets" / "banner_test_preview.png", PROJECT_ROOT / "data" / "banner_test_preview.png"):
            if preview_png.exists():
                return FileResponse(
                    preview_png,
                    media_type="image/png",
                    headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
                )
        raise HTTPException(status_code=404, detail="Banner alpha not prepared")

    try:
        frame = get_cached_frame(banner_alpha, timestamp=timestamp, is_alpha=True)
        if frame.exists() and frame.suffix.lower() == ".png" and frame.stat().st_size > 1000:
            return FileResponse(
                frame,
                media_type="image/png",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )
    except Exception as e:
        logger.warning(f"Error extracting banner frame: {e}")

    for preview_png in (PROJECT_ROOT / "assets" / "banner_test_preview.png", PROJECT_ROOT / "data" / "banner_test_preview.png"):
        if preview_png.exists():
            return FileResponse(
                preview_png,
                media_type="image/png",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )
    raise HTTPException(status_code=404, detail="Banner frame not available")


@app.get("/api/debug/volume")
def api_debug_volume(auto_clean: bool = False):
    """
    Volume & Storage Diagnostic Endpoint:
    Checks disk usage across /app/data, /data, and container root.
    Lists largest files on persistent volumes.
    If auto_clean=True, immediately purges any *.mov, temp, or bloated files.
    """
    clean_result = None
    if auto_clean:
        clean_result = cleanup_volume_storage()

    stats = get_volume_stats()

    largest_files = []
    seen = set()
    for root_dir in [PROJECT_ROOT / "data", Path("/app/data"), Path("/data")]:
        try:
            if not root_dir.exists():
                continue
            for f in root_dir.rglob("*"):
                try:
                    if f.is_file() and str(f) not in seen:
                        seen.add(str(f))
                        sz = f.stat().st_size
                        if sz > 100 * 1024:
                            largest_files.append({
                                "path": str(f),
                                "size_mb": round(sz / (1024 * 1024), 2),
                                "size_bytes": sz,
                            })
                except Exception:
                    pass
        except Exception:
            pass

    largest_files.sort(key=lambda x: x["size_bytes"], reverse=True)

    return {
        "status": "ok",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "storage": stats,
        "cleanup": clean_result,
        "top_files": largest_files[:25],
    }


@app.post("/api/debug/volume/clean")
def api_debug_volume_clean():
    """Manual one-click volume purge endpoint."""
    res = cleanup_volume_storage()
    stats = get_volume_stats()
    return {
        "status": "ok",
        "freed_mb": res.get("freed_mb", 0),
        "cleaned_files": res.get("cleaned_files", []),
        "storage": stats,
    }


@app.get("/api/preview/background/{account}/{filename}")
def api_preview_background(account: str, filename: str):
    safe_acc = _safe_filename(account)
    safe_name = _safe_filename(filename)
    cfg = load_config()
    accs_dict = cfg.get("accounts") if isinstance(cfg, dict) and isinstance(cfg.get("accounts"), dict) else {}
    acc_cfg = accs_dict.get(safe_acc) if isinstance(accs_dict.get(safe_acc), dict) else {}
    dirs = [
        PROJECT_ROOT / "data" / "uploads" / "backgrounds" / safe_acc,
        PROJECT_ROOT / (acc_cfg.get("bg_dir") or f"assets/backgrounds/{safe_acc}"),
        PROJECT_ROOT / "assets" / "backgrounds" / safe_acc,
    ]
    bg_path: Optional[Path] = None
    for d in dirs:
        candidate = d / safe_name
        if candidate.exists():
            bg_path = candidate
            break
    if bg_path is None:
        for fallback_p in get_available_backgrounds(safe_acc, cfg):
            if fallback_p.name == safe_name and fallback_p.exists():
                bg_path = fallback_p
                break
    if bg_path is not None and bg_path.exists():
        frame = get_cached_frame(bg_path, timestamp=2.0, is_alpha=False)
        if frame.exists():
            f_ext = frame.suffix.lower()
            m_type = "image/png" if f_ext == ".png" else ("image/webp" if f_ext == ".webp" else "image/jpeg")
            return FileResponse(frame, media_type=m_type)
    raise HTTPException(status_code=404, detail="Background file not found")


@app.get("/api/preview/music/{filename}")
def api_stream_music(filename: str):
    safe_name = _safe_filename(filename)
    dirs = [
        PROJECT_ROOT / "data" / "uploads" / "music",
        PROJECT_ROOT / "assets" / "music",
    ]
    audio_mime_map = {
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".aac": "audio/aac",
        ".ogg": "audio/ogg",
    }
    for d in dirs:
        p = d / safe_name
        if p.exists():
            mime = audio_mime_map.get(p.suffix.lower(), "audio/mpeg")
            return FileResponse(p, media_type=mime)
    raise HTTPException(status_code=404, detail="Music file not found")


@app.get("/api/video/rendered/{filename}")
def api_get_rendered_video(filename: str, download: int = Query(0)):
    safe_name = _safe_filename(filename)
    rendered_dir = PROJECT_ROOT / "data" / "rendered"
    v_path = rendered_dir / safe_name
    if not v_path.exists():
        raise HTTPException(status_code=404, detail="Rendered video not found")
    headers = {}
    if download:
        ascii_name = "".join(c if (c.isascii() and (c.isalnum() or c in ("-", "_", "."))) else "_" for c in safe_name)
        headers["Content-Disposition"] = f'attachment; filename="{ascii_name or "reel.mp4"}"'
    return FileResponse(v_path, media_type="video/mp4", headers=headers)


@app.post("/api/render-preview")
async def api_render_preview(account: str = Query("acc1")):
    """Executes a real test render with the current configuration of the account profile."""
    from scripts.test_render import run_test_render
    from modules.renderer import RENDER_LOCK
    safe_acc = _safe_filename(account)
    rendered_path: Optional[Path] = None
    try:
        cleanup_old_test_renders(PROJECT_ROOT / "data" / "rendered", keep_count=3)
        async with RENDER_LOCK:
            rendered_path = await asyncio.to_thread(run_test_render, safe_acc)
        if not rendered_path or not rendered_path.exists():
            raise HTTPException(status_code=500, detail="Render produced no output file")

        # QA check
        qa = review_video(rendered_path)
        cleanup_old_test_renders(PROJECT_ROOT / "data" / "rendered", keep_count=3)
        return {
            "status": "ok",
            "video_url": f"/api/video/rendered/{rendered_path.name}",
            "filename": rendered_path.name,
            "qa": qa,
        }
    except HTTPException:
        raise
    except Exception as e:
        if rendered_path and rendered_path.exists():
            try:
                rendered_path.unlink(missing_ok=True)
            except Exception:
                pass
        logger.error(f"Render preview error: {e}")
        raise HTTPException(status_code=500, detail=f"Render error: {e}")


# --- HTML / CSS / JS Single Page App Template ---

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">
  <meta name="theme-color" content="#0B0B0F">
  <meta name="apple-mobile-web-app-capable" content="yes">
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
  <title>Reels Factory — Apple Control Center</title>
  <style>
    :root {
      --bg: #0B0B0F;
      --card-bg: rgba(28, 28, 34, 0.78);
      --card-border: rgba(255, 255, 255, 0.08);
      --card-border-focus: rgba(10, 132, 255, 0.5);
      --accent: #0A84FF;
      --accent-hover: #0071E3;
      --accent-glow: rgba(10, 132, 255, 0.35);
      --success: #30D158;
      --warning: #FF9F0A;
      --danger: #FF453A;
      --text: #F5F5F7;
      --text-muted: #86868B;
      --radius: 18px;
      --radius-sm: 10px;
    }

    * {
      box-sizing: border-box;
      margin: 0;
      padding: 0;
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Helvetica Neue", Helvetica, Arial, sans-serif;
      -webkit-font-smoothing: antialiased;
    }

    body {
      background-color: var(--bg);
      color: var(--text);
      min-height: 100vh;
      overflow-x: hidden;
      display: flex;
      flex-direction: column;
    }

    /* Top Navigation Header */
    header {
      height: 64px;
      background: rgba(18, 18, 22, 0.85);
      backdrop-filter: blur(25px);
      -webkit-backdrop-filter: blur(25px);
      border-bottom: 1px solid var(--card-border);
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 28px;
      position: sticky;
      top: 0;
      z-index: 100;
    }

    .brand {
      display: flex;
      align-items: center;
      gap: 12px;
      font-size: 17px;
      font-weight: 700;
      letter-spacing: -0.4px;
    }
    .brand-badge {
      font-size: 11px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.6px;
      padding: 3px 8px;
      border-radius: 6px;
      background: rgba(10, 132, 255, 0.15);
      color: var(--accent);
      border: 1px solid rgba(10, 132, 255, 0.3);
    }

    /* Main Apple Navigation Switcher */
    .nav-tabs {
      display: flex;
      background: rgba(0, 0, 0, 0.35);
      padding: 4px;
      border-radius: 12px;
      border: 1px solid rgba(255, 255, 255, 0.08);
      gap: 4px;
    }
    .nav-tab {
      background: transparent;
      border: none;
      color: var(--text-muted);
      padding: 7px 18px;
      border-radius: 8px;
      font-size: 13px;
      font-weight: 500;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 7px;
      transition: all 0.2s cubic-bezier(0.16, 1, 0.3, 1);
    }
    .nav-tab:hover {
      color: var(--text);
    }
    .nav-tab.active {
      background: #2C2C34;
      color: #FFF;
      font-weight: 600;
      box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);
    }

    .header-actions {
      display: flex;
      align-items: center;
      gap: 14px;
    }
    .status-indicator {
      display: flex;
      align-items: center;
      gap: 7px;
      font-size: 12px;
      color: var(--text-muted);
    }
    .dot-live {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--success);
      box-shadow: 0 0 10px var(--success);
      animation: pulse 2s infinite;
    }
    @keyframes pulse {
      0% { opacity: 1; transform: scale(1); }
      50% { opacity: 0.5; transform: scale(0.9); }
      100% { opacity: 1; transform: scale(1); }
    }

    .btn-save-all {
      background: var(--accent);
      color: #FFF;
      border: none;
      padding: 8px 18px;
      border-radius: 10px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 6px;
      box-shadow: 0 4px 14px var(--accent-glow);
      transition: all 0.2s ease;
    }
    .btn-save-all:hover {
      background: var(--accent-hover);
      transform: scale(1.02);
    }

    /* Tab Pages */
    .tab-page {
      display: none;
      width: 100%;
      height: calc(100vh - 64px);
      overflow-y: auto;
    }
    .tab-page.active {
      display: flex;
    }

    /* --- TAB 1: STUDIO STYLING --- */
    .studio-layout {
      display: flex;
      width: 100%;
      height: 100%;
    }

    .preview-col {
      width: 480px;
      flex-shrink: 0;
      border-right: 1px solid var(--card-border);
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      background: radial-gradient(circle at center, rgba(30, 30, 42, 0.45) 0%, rgba(11, 11, 15, 1) 80%);
      position: relative;
      padding: 20px;
    }

    /* Smartphone Frame */
    .phone-bezel {
      width: 320px;
      height: 568px; /* 9:16 aspect ratio */
      border-radius: 46px;
      padding: 10px;
      background: #1C1C24;
      box-shadow: 0 30px 80px rgba(0, 0, 0, 0.85), 0 0 0 2px rgba(255, 255, 255, 0.12);
      position: relative;
    }
    .phone-screen {
      width: 300px;
      height: 548px;
      border-radius: 36px;
      background: #000;
      overflow: hidden;
      position: relative;
      cursor: default;
      user-select: none;
    }

    .dynamic-island {
      position: absolute;
      top: 10px;
      left: 50%;
      transform: translateX(-50%);
      width: 84px;
      height: 22px;
      background: #000;
      border-radius: 20px;
      z-index: 50;
      pointer-events: none;
    }

    /* Center Guide Line (Magnetic Snap) */
    .guide-line {
      position: absolute;
      top: 0;
      bottom: 0;
      left: 50%;
      width: 1px;
      background: rgba(10, 132, 255, 0.85);
      box-shadow: 0 0 8px rgba(10, 132, 255, 0.9);
      z-index: 45;
      display: none;
      pointer-events: none;
    }
    .guide-line.visible {
      display: block;
    }

    /* Phone Layers */
    .layer-bg {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      object-fit: cover;
      pointer-events: none;
    }

    .layer-shadow {
      position: absolute;
      pointer-events: none;
      z-index: 20;
    }

    .layer-circle {
      position: absolute;
      cursor: grab;
      user-select: none;
      -webkit-user-select: none;
      -webkit-touch-callout: none;
      touch-action: none;
      box-sizing: border-box;
      overflow: hidden;
      display: flex;
      align-items: center;
      justify-content: center;
      z-index: 25;
      left: 50%;
      transform: translateX(-50%);
    }
    .layer-circle:active {
      cursor: grabbing;
    }
    .layer-circle img {
      width: 100%;
      height: 100%;
      object-fit: cover;
      pointer-events: none;
      -webkit-user-drag: none;
      user-select: none;
    }

    .layer-banner {
      position: absolute;
      cursor: grab;
      user-select: none;
      -webkit-user-select: none;
      -webkit-touch-callout: none;
      touch-action: none;
      pointer-events: auto;
      z-index: 30;
      left: 50%;
      transform: translateX(-50%);
    }
    .layer-banner:active {
      cursor: grabbing;
    }
    .layer-banner img {
      width: 100%;
      height: auto;
      display: block;
      pointer-events: none;
      -webkit-user-drag: none;
      user-select: none;
    }

    /* Safe Zone Overlay */
    .safe-zone-overlay {
      position: absolute;
      inset: 0;
      border: 1px dashed rgba(255, 255, 255, 0.25);
      display: none;
      pointer-events: none;
      z-index: 40;
    }
    .safe-zone-overlay.active {
      display: block;
    }
    .sz-right-rail {
      position: absolute;
      right: 12px;
      bottom: 90px;
      display: flex;
      flex-direction: column;
      gap: 14px;
      align-items: center;
    }
    .sz-icon {
      width: 26px;
      height: 26px;
      border-radius: 50%;
      background: rgba(0, 0, 0, 0.4);
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 13px;
    }
    .sz-bottom {
      position: absolute;
      bottom: 16px;
      left: 14px;
      right: 60px;
      height: 70px;
      border-top: 1px dashed rgba(255, 255, 255, 0.25);
      display: flex;
      flex-direction: column;
      justify-content: center;
      font-size: 10px;
      color: rgba(255, 255, 255, 0.8);
      gap: 3px;
    }

    /* In-phone Video Player */
    .rendered-player {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      object-fit: cover;
      z-index: 60;
      display: none;
      background: #000;
    }

    .render-loading {
      position: absolute;
      inset: 0;
      background: rgba(0, 0, 0, 0.85);
      backdrop-filter: blur(10px);
      z-index: 70;
      display: none;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 14px;
    }
    .spinner {
      width: 38px;
      height: 38px;
      border: 3px solid rgba(255, 255, 255, 0.15);
      border-top-color: var(--accent);
      border-radius: 50%;
      animation: spin 0.8s linear infinite;
    }
    @keyframes spin {
      to { transform: rotate(360deg); }
    }

    /* Bottom Preview Actions */
    .preview-bar {
      margin-top: 20px;
      display: flex;
      gap: 10px;
      align-items: center;
    }
    .btn-secondary {
      background: rgba(255, 255, 255, 0.08);
      color: var(--text);
      border: 1px solid var(--card-border);
      padding: 8px 14px;
      border-radius: 10px;
      font-size: 12px;
      font-weight: 500;
      cursor: pointer;
      transition: all 0.2s ease;
    }
    .btn-secondary:hover {
      background: rgba(255, 255, 255, 0.14);
    }
    .btn-primary {
      background: var(--accent);
      color: #fff;
      border: none;
      border-radius: var(--radius-sm);
      padding: 8px 16px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      transition: all 0.2s ease;
    }
    .btn-primary:hover {
      background: var(--accent-hover);
      box-shadow: 0 0 12px var(--accent-glow);
      transform: translateY(-1px);
    }
    .btn-primary:active {
      transform: translateY(0);
    }
    .grid-2col {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 16px;
    }
    .btn-render-action {
      background: linear-gradient(135deg, #0A84FF 0%, #0066CC 100%);
      color: #FFF;
      border: none;
      padding: 9px 18px;
      border-radius: 10px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 7px;
      box-shadow: 0 4px 14px var(--accent-glow);
      transition: all 0.2s ease;
    }
    .btn-render-action:hover {
      transform: scale(1.02);
    }

    /* Right Column: Settings Panel */
    .settings-col {
      flex: 1;
      overflow-y: auto;
      padding: 28px 36px;
      display: flex;
      flex-direction: column;
      gap: 22px;
    }

    /* Account Profile Pills */
    .acc-selector-bar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      border-bottom: 1px solid var(--card-border);
      padding-bottom: 16px;
    }
    .acc-tabs {
      display: flex;
      gap: 8px;
    }
    .acc-tab {
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid var(--card-border);
      color: var(--text-muted);
      padding: 6px 14px;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.2s ease;
    }
    .acc-tab:hover {
      color: var(--text);
    }
    .acc-tab.active {
      background: var(--accent);
      color: #FFF;
      border-color: var(--accent);
      box-shadow: 0 2px 8px var(--accent-glow);
    }
    .acc-tab-add {
      border: 1px dashed rgba(255, 255, 255, 0.2);
      background: transparent;
    }

    /* Section Cards */
    .section-card {
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: var(--radius);
      padding: 22px;
      backdrop-filter: blur(20px);
    }
    .section-title {
      font-size: 15px;
      font-weight: 700;
      letter-spacing: -0.3px;
      margin-bottom: 16px;
      display: flex;
      align-items: center;
      justify-content: space-between;
    }
    .section-badge {
      font-size: 11px;
      font-weight: 500;
      color: var(--text-muted);
      background: rgba(255, 255, 255, 0.06);
      padding: 3px 8px;
      border-radius: 6px;
    }

    /* Form Controls */
    .form-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 10px 0;
      border-bottom: 1px solid rgba(255, 255, 255, 0.05);
    }
    .form-row:last-child {
      border-bottom: none;
    }
    .form-label {
      font-size: 13px;
      font-weight: 500;
      color: var(--text);
    }
    .form-desc {
      font-size: 11px;
      color: var(--text-muted);
      margin-top: 2px;
    }
    .control-wrap {
      display: flex;
      align-items: center;
      gap: 12px;
    }

    /* Sliders */
    input[type="range"] {
      -webkit-appearance: none;
      width: 150px;
      height: 4px;
      background: rgba(255, 255, 255, 0.18);
      border-radius: 2px;
      outline: none;
    }
    input[type="range"]::-webkit-slider-thumb {
      -webkit-appearance: none;
      width: 16px;
      height: 16px;
      background: #FFF;
      border-radius: 50%;
      cursor: pointer;
      box-shadow: 0 1px 4px rgba(0, 0, 0, 0.4);
      transition: transform 0.1s ease;
    }
    input[type="range"]::-webkit-slider-thumb:hover {
      transform: scale(1.15);
    }
    .value-pill {
      font-size: 12px;
      font-weight: 600;
      font-variant-numeric: tabular-nums;
      color: var(--text);
      min-width: 44px;
      text-align: right;
    }

    .btn-center-reset {
      background: rgba(255, 255, 255, 0.08);
      border: 1px solid var(--card-border);
      color: var(--text);
      font-size: 11px;
      font-weight: 600;
      padding: 4px 8px;
      border-radius: 6px;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .btn-center-reset:hover {
      background: rgba(255, 255, 255, 0.15);
      border-color: var(--accent);
    }

    /* Segmented Button Groups */
    .segmented {
      display: flex;
      background: rgba(0, 0, 0, 0.4);
      padding: 3px;
      border-radius: 9px;
      border: 1px solid rgba(255, 255, 255, 0.08);
      gap: 3px;
    }
    .seg-item {
      background: transparent;
      border: none;
      color: var(--text-muted);
      padding: 5px 12px;
      border-radius: 6px;
      font-size: 12px;
      font-weight: 500;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .seg-item.active {
      background: #2C2C34;
      color: #FFF;
      font-weight: 600;
    }

    /* Toggle Switch */
    .switch {
      position: relative;
      display: inline-block;
      width: 42px;
      height: 24px;
    }
    .switch input {
      opacity: 0;
      width: 0;
      height: 0;
    }
    .slider {
      position: absolute;
      cursor: pointer;
      inset: 0;
      background-color: rgba(255, 255, 255, 0.15);
      transition: 0.25s cubic-bezier(0.16, 1, 0.3, 1);
      border-radius: 24px;
    }
    .slider:before {
      position: absolute;
      content: "";
      height: 18px;
      width: 18px;
      left: 3px;
      bottom: 3px;
      background-color: white;
      transition: 0.25s cubic-bezier(0.16, 1, 0.3, 1);
      border-radius: 50%;
      box-shadow: 0 1px 3px rgba(0,0,0,0.3);
    }
    input:checked + .slider {
      background-color: var(--accent);
    }
    input:checked + .slider:before {
      transform: translateX(18px);
    }

    /* Backgrounds Grid */
    .bg-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(100px, 1fr));
      gap: 10px;
      margin-top: 10px;
      margin-bottom: 12px;
    }
    .bg-thumb {
      height: 140px;
      border-radius: 12px;
      border: 2px solid transparent;
      overflow: hidden;
      cursor: pointer;
      position: relative;
      background: #1C1C24;
      transition: all 0.2s ease;
    }
    .bg-thumb:hover {
      transform: translateY(-2px);
      box-shadow: 0 4px 12px rgba(0, 0, 0, 0.5);
    }
    .bg-thumb.active {
      border-color: var(--accent);
      box-shadow: 0 0 12px var(--accent-glow);
    }
    .bg-thumb img {
      width: 100%;
      height: 100%;
      object-fit: cover;
    }
    .bg-thumb-label {
      position: absolute;
      bottom: 0;
      left: 0;
      right: 0;
      padding: 4px;
      background: linear-gradient(transparent, rgba(0, 0, 0, 0.8));
      font-size: 10px;
      text-align: center;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .bg-thumb-del {
      position: absolute;
      top: 4px;
      right: 4px;
      width: 22px;
      height: 22px;
      border-radius: 50%;
      background: rgba(255, 69, 58, 0.85);
      color: #fff;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 11px;
      font-weight: bold;
      border: none;
      cursor: pointer;
      opacity: 0;
      transition: opacity 0.2s ease, transform 0.2s ease;
      z-index: 5;
    }
    .bg-thumb:hover .bg-thumb-del {
      opacity: 1;
    }
    @media (hover: none), (pointer: coarse) {
      .bg-thumb .bg-thumb-del {
        opacity: 0.9;
      }
    }
    .bg-thumb-del:hover {
      transform: scale(1.15);
      background: #ff453a;
    }

    .dropzone {
      border: 1px dashed rgba(255, 255, 255, 0.18);
      border-radius: 12px;
      padding: 12px;
      text-align: center;
      font-size: 12px;
      color: var(--text-muted);
      cursor: pointer;
      transition: all 0.2s ease;
    }
    .dropzone:hover {
      border-color: var(--accent);
      color: var(--accent);
      background: rgba(10, 132, 255, 0.05);
    }
    .file-picker-zone {
      position: relative;
      overflow: hidden;
      cursor: pointer;
    }
    .file-picker-zone > :not(input[type="file"]) {
      pointer-events: none;
    }
    .file-picker-zone input[type="file"] {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      opacity: 0;
      cursor: pointer;
      z-index: 2;
      font-size: 16px;
    }
    .music-item {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      background: rgba(255,255,255,0.05);
      padding: 8px 12px;
      border-radius: 10px;
      gap: 10px;
    }
    .music-item-meta {
      display: flex;
      flex-direction: column;
      overflow: hidden;
      flex: 1 1 140px;
      min-width: 120px;
    }
    .music-item-audio {
      height: 32px;
      max-width: 220px;
      flex: 1 1 160px;
    }

    /* --- TAB 2: ACCOUNTS & API CONFIG --- */
    .config-layout {
      width: 100%;
      max-width: 1100px;
      margin: 0 auto;
      padding: 36px 24px;
      display: flex;
      flex-direction: column;
      gap: 26px;
    }
    .config-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(480px, 1fr));
      gap: 20px;
    }
    .input-group {
      margin-bottom: 14px;
    }
    .input-label {
      font-size: 12px;
      font-weight: 600;
      color: var(--text-muted);
      margin-bottom: 6px;
      display: flex;
      align-items: center;
      justify-content: space-between;
    }
    .text-input-wrap {
      position: relative;
      display: flex;
      align-items: center;
    }
    .text-input {
      width: 100%;
      background: rgba(0, 0, 0, 0.35);
      border: 1px solid var(--card-border);
      border-radius: 10px;
      color: #FFF;
      padding: 10px 14px;
      font-size: 13px;
      font-family: inherit;
      outline: none;
      transition: border-color 0.2s ease;
    }
    .text-input:focus {
      border-color: var(--accent);
      box-shadow: 0 0 0 2px rgba(10, 132, 255, 0.2);
    }
    .btn-toggle-eye {
      position: absolute;
      right: 10px;
      background: transparent;
      border: none;
      color: var(--text-muted);
      cursor: pointer;
      font-size: 14px;
    }

    .ig-acc-card {
      background: rgba(0, 0, 0, 0.25);
      border: 1px solid rgba(255, 255, 255, 0.06);
      border-radius: 12px;
      padding: 16px;
      margin-bottom: 14px;
    }
    .ig-acc-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      margin-bottom: 12px;
    }

    /* --- TAB 3: QUEUE & FARM DASHBOARD --- */
    .farm-layout {
      width: 100%;
      max-width: 1200px;
      margin: 0 auto;
      padding: 32px 24px;
      display: flex;
      flex-direction: column;
      gap: 24px;
    }

    /* Metric Cards */
    .stats-bar {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 16px;
    }
    .stat-card {
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: var(--radius);
      padding: 18px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .stat-label {
      font-size: 12px;
      font-weight: 500;
      color: var(--text-muted);
      display: flex;
      align-items: center;
      gap: 6px;
    }
    .stat-value {
      font-size: 32px;
      font-weight: 700;
      letter-spacing: -0.5px;
      font-variant-numeric: tabular-nums;
    }

    /* Farm Action Bar */
    .farm-actions {
      display: flex;
      align-items: center;
      justify-content: space-between;
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: var(--radius);
      padding: 16px 22px;
    }
    .autopilot-box {
      display: flex;
      align-items: center;
      gap: 14px;
    }

    /* Queue Table */
    .queue-table-wrap {
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: var(--radius);
      overflow: hidden;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }
    th {
      background: rgba(0, 0, 0, 0.4);
      color: var(--text-muted);
      font-weight: 600;
      text-align: left;
      padding: 12px 16px;
      border-bottom: 1px solid var(--card-border);
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.5px;
    }
    td {
      padding: 12px 16px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.05);
      vertical-align: middle;
    }
    tr:last-child td {
      border-bottom: none;
    }
    tr:hover td {
      background: rgba(255, 255, 255, 0.02);
    }
    .thumb-cell {
      width: 48px;
      height: 48px;
      border-radius: 8px;
      overflow: hidden;
      background: #1C1C24;
      display: flex;
      align-items: center;
      justify-content: center;
    }
    .thumb-cell img {
      width: 100%;
      height: 100%;
      object-fit: cover;
    }

    /* Status Badges */
    .status-badge {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 4px 9px;
      border-radius: 6px;
      font-size: 11px;
      font-weight: 600;
    }
    .badge-NEW { background: rgba(255, 255, 255, 0.1); color: #FFF; }
    .badge-NEEDS_REVIEW { background: rgba(255, 159, 10, 0.2); color: var(--warning); border: 1px solid rgba(255, 159, 10, 0.4); }
    .badge-APPROVED { background: rgba(10, 132, 255, 0.2); color: var(--accent); border: 1px solid rgba(10, 132, 255, 0.4); }
    .badge-POSTED { background: rgba(48, 209, 88, 0.2); color: var(--success); border: 1px solid rgba(48, 209, 88, 0.4); }
    .badge-FAILED { background: rgba(255, 69, 58, 0.2); color: var(--danger); border: 1px solid rgba(255, 69, 58, 0.4); }

    /* Live Terminal Console */
    .terminal-card {
      background: #09090D;
      border: 1px solid var(--card-border);
      border-radius: var(--radius);
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .terminal-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      color: var(--text-muted);
      font-size: 12px;
      font-weight: 600;
    }
    .terminal-body {
      height: 180px;
      overflow-y: auto;
      font-family: "SF Mono", Consolas, Menlo, Monaco, monospace;
      font-size: 11px;
      line-height: 1.5;
      color: #A1A1A6;
      background: rgba(0, 0, 0, 0.5);
      padding: 12px;
      border-radius: 8px;
      border: 1px solid rgba(255, 255, 255, 0.05);
      white-space: pre-wrap;
      word-break: break-all;
    }

    /* Toast Notification */
    .toast {
      position: fixed;
      bottom: 30px;
      left: 50%;
      transform: translateX(-50%) translateY(100px);
      background: rgba(40, 40, 48, 0.95);
      border: 1px solid rgba(255, 255, 255, 0.15);
      color: #FFF;
      padding: 10px 22px;
      border-radius: 30px;
      font-size: 13px;
      font-weight: 500;
      box-shadow: 0 10px 30px rgba(0,0,0,0.6);
      backdrop-filter: blur(20px);
      transition: transform 0.3s cubic-bezier(0.16, 1, 0.3, 1);
      z-index: 1000;
      pointer-events: none;
    }
    .toast.show {
      transform: translateX(-50%) translateY(0);
    }

    /* ========================================================= */
    /* --- MOBILE OPTIMIZATION & RESPONSIVE DESIGN (APPLE HIG) --- */
    /* ========================================================= */

    button, input, select, .nav-tab, .seg-item, .acc-tab, .btn-secondary, .btn-center-reset, .mobile-tab-item {
      touch-action: manipulation;
      -webkit-tap-highlight-color: transparent;
    }

    /* Mobile Bottom Tab Bar (hidden on desktop) */
    .mobile-tab-bar {
      display: none;
    }

    /* Tablet & Smartphone Breakpoint (<= 900px) */
    @media (max-width: 900px) {
      .tab-page {
        height: auto !important;
        min-height: calc(100vh - 54px);
        overflow-y: visible !important;
        padding-bottom: 96px;
      }

      body {
        padding-bottom: calc(72px + env(safe-area-inset-bottom, 12px));
      }

      header {
        height: 54px;
        padding: 0 16px;
      }

      .brand {
        font-size: 15px;
        gap: 8px;
      }

      .brand-badge {
        font-size: 9px;
        padding: 2px 6px;
      }

      /* Desktop switcher hidden on mobile */
      .nav-tabs {
        display: none !important;
      }

      .header-actions {
        gap: 8px;
      }

      .status-indicator {
        font-size: 11px;
        padding: 4px 8px;
      }

      .btn-save-all {
        padding: 6px 12px;
        font-size: 12px;
      }

      /* iOS Style Bottom Tab Bar */
      .mobile-tab-bar {
        display: flex;
        position: fixed;
        bottom: 0;
        left: 0;
        right: 0;
        height: calc(56px + env(safe-area-inset-bottom, 10px));
        padding-bottom: env(safe-area-inset-bottom, 10px);
        background: rgba(18, 18, 22, 0.94);
        backdrop-filter: blur(30px);
        -webkit-backdrop-filter: blur(30px);
        border-top: 1px solid var(--card-border);
        z-index: 999;
        justify-content: space-around;
        align-items: center;
      }

      .mobile-tab-item {
        flex: 1;
        height: 100%;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 3px;
        background: transparent;
        border: none;
        color: var(--text-muted);
        cursor: pointer;
        transition: color 0.2s ease, transform 0.15s ease;
      }

      .mobile-tab-item:active {
        transform: scale(0.92);
      }

      .mobile-tab-item.active {
        color: var(--accent);
      }

      .mobile-tab-icon {
        font-size: 19px;
        line-height: 1;
      }

      .mobile-tab-label {
        font-size: 11px;
        font-weight: 500;
        letter-spacing: -0.2px;
      }

      /* --- TAB 1: STUDIO LAYOUT ON MOBILE --- */
      .studio-layout {
        flex-direction: column;
        height: auto;
      }

      .preview-col {
        width: 100%;
        border-right: none;
        border-bottom: 1px solid var(--card-border);
        padding: 20px 12px;
        background: radial-gradient(circle at center, rgba(30, 30, 42, 0.6) 0%, rgba(11, 11, 15, 1) 85%);
      }

      .phone-bezel {
        margin: 0 auto;
        box-shadow: 0 16px 50px rgba(0, 0, 0, 0.8), 0 0 0 1.5px rgba(255, 255, 255, 0.1);
      }

      .preview-bar {
        width: 100%;
        max-width: 320px;
        margin-top: 14px;
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
        justify-content: center;
      }

      .preview-bar .btn-secondary,
      .preview-bar .btn-render-action {
        flex: 1 1 calc(50% - 6px);
        min-height: 42px;
        font-size: 12px;
        padding: 8px 10px;
        justify-content: center;
        text-align: center;
      }

      .preview-bar .btn-render-action {
        flex-basis: 100%;
      }

      .settings-col {
        width: 100%;
        padding: 20px 14px;
        gap: 18px;
        overflow-y: visible;
      }

      .grid-2col {
        grid-template-columns: 1fr;
      }

      #defaultCoverPreviewWrap {
        flex-direction: column !important;
      }

      .section-card {
        padding: 16px 14px;
        border-radius: 16px;
      }

      .acc-selector-bar {
        flex-direction: column;
        align-items: flex-start;
        gap: 10px;
        padding-bottom: 12px;
      }

      .acc-tabs {
        width: 100%;
        overflow-x: auto;
        -webkit-overflow-scrolling: touch;
        padding-bottom: 4px;
      }

      .acc-tab {
        flex-shrink: 0;
        padding: 8px 16px;
        font-size: 13px;
        min-height: 38px;
      }

      .form-row {
        flex-direction: column;
        align-items: stretch;
        gap: 8px;
        padding: 12px 0;
      }

      .control-wrap {
        width: 100%;
        justify-content: space-between;
        gap: 10px;
      }

      input[type="range"] {
        flex: 1;
        width: auto;
        height: 6px;
      }

      input[type="range"]::-webkit-slider-thumb {
        width: 26px;
        height: 26px;
        border-radius: 50%;
        box-shadow: 0 2px 10px rgba(0, 0, 0, 0.5);
      }

      .value-pill {
        min-width: 52px;
        height: 30px;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 12px;
      }

      .btn-center-reset {
        padding: 6px 12px;
        font-size: 12px;
        min-height: 36px;
      }

      .segmented {
        width: 100%;
      }

      .seg-item {
        flex: 1;
        text-align: center;
        padding: 8px 10px;
        font-size: 13px;
        min-height: 40px;
        display: flex;
        align-items: center;
        justify-content: center;
      }

      .bg-grid {
        grid-template-columns: repeat(auto-fill, minmax(72px, 1fr));
        gap: 8px;
      }

      .dropzone {
        padding: 18px 14px;
        font-size: 13px;
        min-height: 54px;
      }
      .file-picker-zone {
        min-height: 44px;
      }
      .music-item-audio {
        height: auto;
        min-height: 40px;
        max-width: 100%;
        flex: 1 1 100%;
      }

      /* --- TAB 2: CONFIG LAYOUT ON MOBILE --- */
      .config-layout {
        padding: 18px 12px;
        gap: 18px;
      }

      .config-grid {
        grid-template-columns: 1fr;
        gap: 16px;
      }

      .text-input {
        font-size: 16px; /* Prevents iOS Safari auto-zoom */
        padding: 12px 14px;
        min-height: 44px;
      }

      .acc-grid-2,
      .acc-grid-3 {
        grid-template-columns: 1fr !important;
      }

      .btn-toggle-eye {
        min-width: 44px;
        min-height: 44px;
        font-size: 16px;
      }

      /* --- TAB 3: FARM LAYOUT ON MOBILE --- */
      .farm-layout {
        padding: 18px 12px;
        gap: 18px;
      }

      .stats-bar {
        grid-template-columns: repeat(2, 1fr);
        gap: 10px;
      }

      .stat-card {
        padding: 14px;
        gap: 4px;
      }

      .stat-value {
        font-size: 26px;
      }

      .farm-actions {
        flex-direction: column;
        align-items: stretch;
        gap: 14px;
        padding: 16px 14px;
      }

      .farm-actions > div:last-child {
        flex-direction: column;
        width: 100%;
        gap: 8px !important;
      }

      .farm-actions .btn-secondary {
        width: 100%;
        min-height: 44px;
        justify-content: center;
      }

      .queue-table-wrap {
        overflow-x: auto;
        -webkit-overflow-scrolling: touch;
        border-radius: 14px;
      }

      table {
        min-width: 650px;
      }

      th, td {
        padding: 10px 12px;
      }

      .terminal-body {
        height: 240px;
        font-size: 11px;
        padding: 12px;
      }

      /* Toast Notification on Mobile */
      .toast {
        bottom: calc(68px + env(safe-area-inset-bottom, 12px));
        left: 16px;
        right: 16px;
        transform: translateY(100px);
        width: auto;
        max-width: calc(100% - 32px);
        text-align: center;
      }
      .toast.show {
        transform: translateY(0);
      }
    }

    /* Ultra-Compact Smartphone Breakpoint (<= 360px) */
    @media (max-width: 360px) {
      .phone-bezel {
        width: 290px;
        height: 516px;
        padding: 8px;
        border-radius: 38px;
      }
      .phone-screen {
        width: 274px;
        height: 500px;
        border-radius: 30px;
      }
      .stats-bar {
        grid-template-columns: 1fr;
      }
    }
  </style>
</head>
<body>

  <!-- Top Navigation Header -->
  <header>
    <div class="brand">
      <span>Reels Factory</span>
      <span class="brand-badge">Control Center</span>
    </div>

    <!-- Apple 3-Tab Segmented Switcher -->
    <div class="nav-tabs">
      <button class="nav-tab active" data-tab="studio" onclick="switchMainTab('studio', this)">
        <span>🎨</span>
        <span>Студия дизайна</span>
      </button>
      <button class="nav-tab" data-tab="config" onclick="switchMainTab('config', this)">
        <span>🌐</span>
        <span>Площадки и API</span>
      </button>
      <button class="nav-tab" data-tab="farm" onclick="switchMainTab('farm', this)">
        <span>📊</span>
        <span>Очередь и ферма</span>
      </button>
    </div>

    <div class="header-actions">
      <a href="/v2" style="background:rgba(10,132,255,0.16);border:1px solid rgba(10,132,255,0.45);color:#60a5fa;padding:7px 14px;border-radius:999px;font-size:12px;font-weight:600;text-decoration:none;white-space:nowrap;">✨ Новая студия v2</a>
      <div class="status-indicator">
        <span class="dot-live"></span>
        <span id="farmLiveState">Ферма активна</span>
      </div>
      <button class="btn-save-all" onclick="saveActiveTabSettings()">
        <span>💾 Сохранить</span>
      </button>
    </div>
  </header>

  <!-- ================= TAB 1: СТУДИЯ ДИЗАЙНА ================= -->
  <div class="tab-page active" id="tab-studio">
    <div class="studio-layout">

      <!-- Left Column: iPhone Preview -->
      <div class="preview-col">
        <div class="phone-bezel">
          <div class="phone-screen" id="phoneScreen">
            <div class="dynamic-island"></div>

            <!-- Magnetic Center Guideline -->
            <div class="guide-line" id="guideLine"></div>

            <!-- Layer 1: Background -->
            <img id="prevBg" class="layer-bg" src="" alt="Background">

            <!-- Layer 2: Circle Shadow -->
            <div id="prevShadow" class="layer-shadow"></div>

            <!-- Layer 3: Circle / Rounded Square -->
            <div id="prevCircle" class="layer-circle">
              <img id="prevCircleImg" src="/api/preview/circle-frame" alt="Circle" onerror="this.onerror=null; this.src='/api/preview/circle-frame-static';">
            </div>

            <!-- Layer 4: Transparent Banner -->
            <div id="prevBanner" class="layer-banner">
              <img id="prevBannerImg" src="/api/preview/banner-frame?timestamp=2.0" alt="Banner">
            </div>

            <!-- Layer 5: Safe Zone Overlay -->
            <div id="safeZone" class="safe-zone-overlay">
              <div class="sz-right-rail">
                <div class="sz-icon">❤️</div>
                <div class="sz-icon">💬</div>
                <div class="sz-icon">↗️</div>
                <div class="sz-icon">•••</div>
              </div>
              <div class="sz-bottom">
                <span style="font-weight: 600;">@username</span>
                <span style="opacity: 0.7;">Зона описания Reels (380px)</span>
              </div>
            </div>

            <!-- Layer 6: Rendered Video Player -->
            <video id="renderedPlayer" class="rendered-player" controls loop playsinline></video>

            <!-- Loading overlay -->
            <div id="renderLoading" class="render-loading">
              <div class="spinner"></div>
              <span style="font-size: 13px; font-weight: 600;">Рендеринг Reels...</span>
              <span style="font-size: 11px; color: var(--text-muted);">FFmpeg + Ducking (~15 сек)</span>
            </div>
          </div>
        </div>

        <div class="preview-bar">
          <button class="btn-secondary" onclick="toggleSafeZone()">
            <span id="szBtnText">📐 Безопасные зоны</span>
          </button>
          <button class="btn-secondary" id="exitVideoBtn" style="display: none;" onclick="exitVideoPreview()">
            <span>✕ Редактор</span>
          </button>
          <a id="downloadVideoBtn" class="btn-secondary" style="display: none; text-decoration: none; justify-content: center; align-items: center; background: rgba(48, 209, 88, 0.15); border-color: rgba(48, 209, 88, 0.4); color: #30D158;" href="#" download="reel_preview.mp4">
            <span>⬇️ Скачать MP4</span>
          </a>
          <button class="btn-render-action" onclick="triggerRenderPreview()">
            <span>▶️ Рендер MP4</span>
          </button>
        </div>
      </div>

      <!-- Right Column: Settings Panels -->
      <div class="settings-col">

        <!-- Account Profile Selector -->
        <div class="acc-selector-bar" style="flex-direction: column; align-items: stretch; gap: 10px;">
          <div style="display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;">
            <div class="acc-tabs" id="accTabs"></div>
            <span class="section-badge" id="bgDirLabel">assets/backgrounds/acc1</span>
          </div>
          <div id="copySettingsBar" style="display: none; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding-top: 8px; border-top: 1px solid rgba(255,255,255,0.06); font-size: 12px;">
            <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
              <span style="color: var(--text-muted);">📋 Перенести дизайн, звук и график в <b id="copyTargetLabel">acc1</b> из:</span>
              <select id="copySourceSelect" class="text-input" style="width: auto; min-width: 150px; padding: 5px 10px; font-size: 12px;"></select>
              <label style="display: inline-flex; align-items: center; gap: 5px; color: var(--text-muted); cursor: pointer;">
                <input type="checkbox" id="copyBgFilesChk">
                <span>+ копировать файлы фонов</span>
              </label>
            </div>
            <button type="button" class="btn-secondary" id="btnCopyFromAccount" onclick="copySettingsFromAccount()" style="font-size: 12px; padding: 6px 12px; font-weight: 600;">
              📋 Перенести всё
            </button>
          </div>
        </div>

        <!-- Section: Backgrounds -->
        <div class="section-card">
          <div class="section-title">
            <span>Фон 9:16</span>
            <span class="section-badge">Видео / MOV</span>
          </div>

          <div class="bg-grid" id="bgGrid"></div>

          <div class="dropzone file-picker-zone" style="display: block;">
            <span>+ Загрузить видео-фон (MP4 / MOV)</span>
            <input type="file" id="bgUploadInput" aria-label="Загрузить видео-фон" accept="video/mp4,video/quicktime,.mp4,.mov" onchange="uploadBackground(this)">
          </div>

          <div style="margin-top: 16px;">
            <div class="form-row">
              <div>
                <div class="form-label">Затемнение фона</div>
                <div class="form-desc">Фокус на баннере и кружке (0.00 – 0.50)</div>
              </div>
              <div class="control-wrap">
                <input type="range" id="bg_dim" min="0" max="0.5" step="0.01" oninput="updateParam('bg_dim', this.value); updatePreview();">
                <span class="value-pill" id="val_bg_dim">0.15</span>
              </div>
            </div>

            <div class="form-row">
              <div>
                <div class="form-label">Размытие фона (Blur)</div>
                <div class="form-desc">Мягкий эффект глубины резкости (0 – 15px)</div>
              </div>
              <div class="control-wrap">
                <input type="range" id="bg_blur" min="0" max="15" step="1" oninput="updateParam('bg_blur', this.value); updatePreview();">
                <span class="value-pill" id="val_bg_blur">0px</span>
              </div>
            </div>
          </div>
        </div>

        <!-- Section: Music (prominent card for mobile & desktop) -->
        <div class="section-card" id="cardMusic">
          <div class="section-title">
            <span>🎵 Фоновая музыка (MP3 / M4A / WAV)</span>
            <span class="section-badge">iOS & Web</span>
          </div>
          <div style="font-size: 12px; color: var(--text-muted); margin-bottom: 8px;">Список доступных треков (воспроизведение и удаление):</div>
          <div id="musicList" style="display: flex; flex-direction: column; gap: 8px; margin-bottom: 12px;"></div>
          <div class="dropzone file-picker-zone" style="display: block; margin-bottom: 8px;">
            <span>🎵 Выбрать аудио (MP3, M4A, WAV, AAC, OGG)</span>
            <input type="file" id="musicUploadInput" aria-label="Выбрать аудио трек" accept=".mp3,.m4a,.wav,.aac,.ogg,.flac,audio/mpeg,audio/mp3,audio/mp4,audio/mp4a-latm,audio/x-m4a,audio/m4a,audio/wav,audio/x-wav,audio/aac,audio/ogg,audio/flac" onchange="uploadMusic(this)">
          </div>
          <div class="btn-secondary file-picker-zone" style="display: flex; justify-content: center; align-items: center; width: 100%; min-height: 44px; font-size: 12px;">
            <span>📂 Выбрать любой файл (Диктофон / MP4 / MOV — извлечёт звук)</span>
            <input type="file" id="musicAnyFileInput" aria-label="Выбрать любой файл для музыки" onchange="uploadMusic(this)">
          </div>
          <div id="musicUploadStatus" style="font-size: 12px; margin-top: 8px; display: none;"></div>
        </div>

        <!-- Section: Banner -->
        <div class="section-card">
          <div class="section-title">
            <span>Баннер (Playerok)</span>
            <span class="section-badge">Сверху</span>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Позиция Y</div>
              <div class="form-desc">Вертикальное положение (тяните на превью)</div>
            </div>
            <div class="control-wrap">
              <input type="range" id="banner_y" min="0" max="400" step="5" oninput="updateParam('banner_y', this.value); updatePreview();">
              <span class="value-pill" id="val_banner_y">0px</span>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Смещение X (Влево / Вправо)</div>
              <div class="form-desc">Горизонтальная юстировка (магнит к центру ±12px)</div>
            </div>
            <div class="control-wrap">
              <input type="range" id="banner_x_offset" min="-250" max="250" step="1" oninput="updateParam('banner_x_offset', this.value); updatePreview();">
              <span class="value-pill" id="val_banner_x_offset">0px</span>
              <button class="btn-center-reset" onclick="resetCenter('banner')">🎯 По центру</button>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Масштаб баннера</div>
              <div class="form-desc">Ширина (0.60x – 1.20x)</div>
            </div>
            <div class="control-wrap">
              <input type="range" id="banner_scale" min="0.6" max="1.2" step="0.02" oninput="updateParam('banner_scale', this.value); updatePreview();">
              <span class="value-pill" id="val_banner_scale">1.00x</span>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Тестовый слайд баннера</div>
              <div class="form-desc">Проверка слайдов «Playerok» и «GTA VI»</div>
            </div>
            <div class="segmented">
              <button class="seg-item active" onclick="setBannerTimestamp(2.0, this)">Слайд 1</button>
              <button class="seg-item" onclick="setBannerTimestamp(28.0, this)">GTA VI</button>
              <button class="seg-item" onclick="setBannerTimestamp(55.0, this)">Финал</button>
            </div>
          </div>
        </div>

        <!-- Section: Circle -->
        <div class="section-card">
          <div class="section-title">
            <span>Кружок с видео</span>
            <span class="section-badge">Центр</span>
          </div>

          <div style="margin-bottom: 14px; padding: 10px 12px; background: rgba(255,255,255,0.03); border-radius: 8px; border: 1px solid var(--card-border);">
            <div style="font-size: 12px; color: var(--text-muted); margin-bottom: 8px;">Тестовый кружок для интерактивного превью:</div>
            <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center;">
              <div class="btn-secondary file-picker-zone" style="font-size: 12px; padding: 10px 14px; min-height: 44px; display: inline-flex; align-items: center; gap: 4px;">
                <span>🎬 Загрузить свой тестовый кружок для превью</span>
                <input type="file" id="previewCircleInput" aria-label="Загрузить тестовый кружок" accept="video/mp4,video/quicktime,.mp4,.mov,.m4v" onchange="uploadPreviewCircle(this)">
              </div>
              <button type="button" class="btn-secondary" style="font-size: 12px; padding: 6px 12px;" onclick="resetPreviewCircle()">
                ↩️ Стандартный
              </button>
            </div>
            <div id="previewCircleStatus" style="font-size: 11px; color: var(--accent); margin-top: 6px; display: none;"></div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Форма</div>
              <div class="form-desc">Круг или скруглённый квадрат</div>
            </div>
            <div class="segmented" id="shapeSelector">
              <button class="seg-item active" onclick="setShape('circle', this)">Круг</button>
              <button class="seg-item" onclick="setShape('rounded_square', this)">Скруглённый квадрат</button>
            </div>
          </div>

          <div class="form-row" id="cornerRow" style="display: none;">
            <div>
              <div class="form-label">Радиус скругления</div>
              <div class="form-desc">Углы прямоугольника (20 – 240px)</div>
            </div>
            <div class="control-wrap">
              <input type="range" id="corner_radius" min="20" max="240" step="5" oninput="updateParam('corner_radius', this.value); updatePreview();">
              <span class="value-pill" id="val_corner_radius">120px</span>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Размер кружка</div>
              <div class="form-desc">Ширина и высота (400 – 1080 px)</div>
            </div>
            <div class="control-wrap">
              <input type="range" id="circle_size" min="400" max="1080" step="10" oninput="updateParam('circle_size', this.value); updatePreview();">
              <span class="value-pill" id="val_circle_size">800px</span>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Позиция Y</div>
              <div class="form-desc">Вертикальное смещение (тяните на превью)</div>
            </div>
            <div class="control-wrap">
              <input type="range" id="circle_y" min="400" max="1000" step="5" oninput="updateParam('circle_y', this.value); updatePreview();">
              <span class="value-pill" id="val_circle_y">680px</span>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Смещение X (Влево / Вправо)</div>
              <div class="form-desc">Горизонтальная юстировка (магнит к центру ±12px)</div>
            </div>
            <div class="control-wrap">
              <input type="range" id="circle_x_offset" min="-250" max="250" step="1" oninput="updateParam('circle_x_offset', this.value); updatePreview();">
              <span class="value-pill" id="val_circle_x_offset">0px</span>
              <button class="btn-center-reset" onclick="resetCenter('circle')">🎯 По центру</button>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Толщина ободка</div>
              <div class="form-desc">Тонкий белый контур (0 – 8px)</div>
            </div>
            <div class="control-wrap">
              <input type="range" id="circle_border_px" min="0" max="8" step="1" oninput="updateParam('circle_border_px', this.value); updatePreview();">
              <span class="value-pill" id="val_circle_border_px">3px</span>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Мягкая тень под кружком</div>
              <div class="form-desc">Создаёт объём над фоном</div>
            </div>
            <label class="switch">
              <input type="checkbox" id="circle_shadow" onchange="updateParam('circle_shadow', this.checked); updatePreview();">
              <span class="slider"></span>
            </label>
          </div>
        </div>

        <!-- Section: Audio & Ducking -->
        <div class="section-card">
          <div class="section-title">
            <span>Звук и Sidechain Ducking</span>
            <span class="section-badge">FFmpeg Audio</span>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Громкость музыки</div>
              <div class="form-desc">Фоновый уровень трека (0.00 – 0.60, 0 = без музыки)</div>
            </div>
            <div class="control-wrap">
              <input type="range" id="music_volume" min="0" max="0.6" step="0.01" oninput="updateParam('music_volume', this.value);">
              <span class="value-pill" id="val_music_volume">0.25</span>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Обрезать начало музыки (сек)</div>
              <div class="form-desc">С какой секунды запускать музыку (пропустить интро)</div>
            </div>
            <div class="control-wrap">
              <input type="range" id="music_start_offset" min="0" max="60" step="0.5" oninput="updateParam('music_start_offset', this.value);">
              <span class="value-pill" id="val_music_start_offset">0.0с</span>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Умная музыка по громкости</div>
              <div class="form-desc">Добавлять музыку только если кружок тихий (если в видео уже громкий звук — без музыки)</div>
            </div>
            <label class="switch">
              <input type="checkbox" id="auto_music_by_loudness" onchange="updateParam('auto_music_by_loudness', this.checked); document.getElementById('loudnessThresholdRow').style.display = this.checked ? 'flex' : 'none';">
              <span class="slider"></span>
            </label>
          </div>

          <div class="form-row" id="loudnessThresholdRow" style="display: none;">
            <div>
              <div class="form-label">Порог громкости (dB)</div>
              <div class="form-desc">Тише этого уровня = добавляется музыка (по умолч. -28 dB)</div>
            </div>
            <div class="control-wrap">
              <input type="range" id="loudness_threshold_db" min="-45" max="-15" step="1" oninput="updateParam('loudness_threshold_db', this.value);">
              <span class="value-pill" id="val_loudness_threshold_db">-28 dB</span>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Сила приглушения (Ducking)</div>
              <div class="form-desc">Насколько музыка тише во время речи</div>
            </div>
            <div class="segmented" id="duckingSelector">
              <button class="seg-item" onclick="setDucking(2, this)">Слабое (x2)</button>
              <button class="seg-item active" onclick="setDucking(4, this)">Норма (x4)</button>
              <button class="seg-item" onclick="setDucking(8, this)">Сильное (x8)</button>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Отрезать тишину в начале</div>
              <div class="form-desc">Экспериментально (может вызывать рассинхрон)</div>
            </div>
            <label class="switch">
              <input type="checkbox" id="trim_start_silence" onchange="updateParam('trim_start_silence', this.checked);">
              <span class="slider"></span>
            </label>
          </div>
        </div>

        <!-- Section: Uniquify -->
        <div class="section-card">
          <div class="section-title">
            <span>Уникализация и анти-дубль</span>
            <span class="section-badge">Цифровой отпечаток</span>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Затухание в конце</div>
              <div class="form-desc">Плавный уход картинки и звука в самом конце ролика</div>
            </div>
            <div class="segmented" id="fadeSelector">
              <button class="seg-item" onclick="setFade(0.0, this)">0.0с</button>
              <button class="seg-item active" onclick="setFade(0.4, this)">0.4с</button>
              <button class="seg-item" onclick="setFade(0.8, this)">0.8с</button>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Генератор уникальности (рекомендуется ВКЛ)</div>
              <div class="form-desc">Для каждого рендера незаметно меняет скорость (±1.5%), микро-зум и оттенок кружка, случайный кусок фона и удаляет все метаданные файла</div>
            </div>
            <label class="switch">
              <input type="checkbox" id="uniquify_enabled" onchange="updateParam('uniquify_enabled', this.checked);">
              <span class="slider"></span>
            </label>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Отзеркалить только кружок (hflip)</div>
              <div class="form-desc">Переворачивает изображение внутри кружка (текст верхнего баннера остаётся ровным). Осторожно: текст внутри самого кружка станет зеркальным</div>
            </div>
            <label class="switch">
              <input type="checkbox" id="mirror_circle" onchange="updateParam('mirror_circle', this.checked); updatePreview();">
              <span class="slider"></span>
            </label>
          </div>
        </div>

      </div>
    </div>
  </div>

  <!-- ================= TAB 2: ПЛОЩАДКИ И API ================= -->
  <div class="tab-page" id="tab-config">
    <div class="config-layout">

      <!-- Section: Multi-Platform Accounts (TOP OF TAB 2) -->
      <div class="section-card">
        <div class="section-title" style="flex-wrap: wrap; gap: 10px;">
          <span>🌐 Площадки и аккаунты (Instagram • VK Видео/Клипы • YouTube Shorts)</span>
          <div style="display: flex; gap: 8px; flex-wrap: wrap;">
            <button class="btn-secondary" onclick="addInstagramAccountUI('instagram')">📸 + Instagram</button>
            <button class="btn-secondary" style="border-color: rgba(77,163,255,0.45); color: #4da3ff;" onclick="addInstagramAccountUI('vk')">💙 + VK Видео / Клипы</button>
            <button class="btn-secondary" style="border-color: rgba(255,105,97,0.45); color: #ff6961;" onclick="addInstagramAccountUI('youtube')">▶️ + YouTube Shorts</button>
          </div>
        </div>

        <div id="platformCountsSummary" style="display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; font-size: 13px;"></div>
        <div style="font-size: 12px; color: var(--text-muted); margin-bottom: 14px; line-height: 1.5; background: rgba(255,255,255,0.03); padding: 10px 12px; border-radius: 10px; border: 1px solid var(--card-border);">
          • <b>📸 Instagram Reels</b> — нужен <code>IG User ID</code> + <code>Access Token</code> (и публичный URL Railway или Cloudflare R2). Внутри карточки можно включить <b>Пробный режим (Trial Reels)</b>.<br>
          • <b>💙 VK Видео / VK Клипы</b> — нужен <b>VK Access Token</b> (прямая загрузка MP4, Cloudflare R2 не требуется).<br>
          • <b>▶️ YouTube Shorts</b> — подключение прямо с сайта в 1 клик через Google OAuth2 (Cloudflare R2 не требуется).
        </div>

        <div id="igAccountsContainer"></div>
      </div>

      <div class="config-grid">

        <!-- Card: Telegram Donor Channels -->
        <div class="section-card">
          <div class="section-title">
            <span>📡 Каналы-доноры Telegram (@channel)</span>
            <span class="section-badge">Парсер t.me/s/ (без ключей)</span>
          </div>

          <div style="font-size: 12px; color: var(--text-muted); margin-bottom: 12px;">
            Кружки автоматически собираются раз в 15 минут через веб-интерфейс без необходимости регистрировать API ID и Hash.
          </div>

          <div id="tgChannelsContainer" style="display: flex; flex-direction: column; gap: 8px; margin-bottom: 12px;"></div>

          <div style="display: flex; gap: 8px; margin-bottom: 16px;">
            <button type="button" class="btn-secondary" style="font-size: 12px; padding: 6px 12px;" onclick="addTelegramChannelUI()">+ Добавить канал</button>
          </div>

          <div class="acc-grid-2" style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
            <div class="input-group">
              <div class="input-label">Буфер очереди (макс. роликов)</div>
              <input type="number" id="cfg_tg_max_queue_buffer" class="text-input" min="1" max="500" value="10" onchange="if(!config.telegram)config.telegram={}; config.telegram.max_queue_buffer = parseInt(this.value)||10;">
              <div style="font-size: 11px; color: var(--text-muted); margin-top: 3px;">Лимит очереди до паузы парсинга (до 500 для больших серверов)</div>
            </div>
            <div class="input-group">
              <div class="input-label">Длительность (мин–макс сек)</div>
              <div style="display: flex; gap: 8px;">
                <input type="number" id="cfg_tg_min_dur" class="text-input" min="3" max="60" value="6" placeholder="Мин: 6" onchange="if(!config.telegram)config.telegram={}; config.telegram.min_duration = parseInt(this.value)||6;">
                <input type="number" id="cfg_tg_max_dur" class="text-input" min="5" max="120" value="58" placeholder="Макс: 58" onchange="if(!config.telegram)config.telegram={}; config.telegram.max_duration = parseInt(this.value)||58;">
              </div>
              <div style="font-size: 11px; color: var(--text-muted); margin-top: 3px;">Фильтрация ДО скачивания видео</div>
            </div>
          </div>

          <div class="input-group" style="margin-top: 12px;">
            <div class="input-label">Режим распределения кружков по площадкам</div>
            <select id="cfg_distribution_mode" class="text-input" onchange="config.distribution_mode = this.value; if (!config.telegram) config.telegram = {}; config.telegram.distribution_mode = this.value; saveConfigSilently();">
              <option value="round_robin">🔄 По очереди (1 кружок → 1 аккаунт)</option>
              <option value="crosspost_platforms">🌐 Кросспост (1 кружок → по 1 аккаунту IG + VK + YT)</option>
            </select>
            <div style="font-size: 11px; color: var(--text-muted); margin-top: 3px;">В режиме кросспоста каждый новый кружок рендерится отдельно под площадки IG, VK Видео/Клипы и YouTube Shorts.</div>
          </div>
        </div>

        <!-- Card: Telegram Bot Control -->
        <div class="section-card">
          <div class="section-title">
            <span>🤖 Управление Telegram-ботом</span>
            <span class="section-badge">aiogram 3.x</span>
          </div>

          <div style="font-size: 12px; color: var(--text-muted); margin-bottom: 12px;">
            Бот отправляет ролики на модерацию и принимает кружки <b>пересылкой из любых закрытых каналов</b>.
          </div>

          <div class="input-group">
            <div class="input-label">BOT_TOKEN (@BotFather)</div>
            <div class="text-input-wrap">
              <input type="password" id="env_BOT_TOKEN" class="text-input" placeholder="7123456789:AAH...">
              <button class="btn-toggle-eye" onclick="toggleSecret('env_BOT_TOKEN')">👁️</button>
            </div>
          </div>

          <div class="input-group">
            <div class="input-label">ADMIN_CHAT_ID (ваш Telegram ID)</div>
            <div class="text-input-wrap">
              <input type="text" id="env_ADMIN_CHAT_ID" class="text-input" placeholder="Например: 582910482">
            </div>
          </div>

          <details style="margin-top: 10px; font-size: 12px; color: var(--text-muted);">
            <summary style="cursor: pointer; padding: 4px 0; color: var(--accent);">⚙️ Дополнительно: Устаревший Telethon API (не требуется)</summary>
            <div style="padding-top: 10px; display: flex; flex-direction: column; gap: 8px;">
              <input type="text" id="env_TELEGRAM_API_ID" class="text-input" placeholder="TELEGRAM_API_ID">
              <input type="password" id="env_TELEGRAM_API_HASH" class="text-input" placeholder="TELEGRAM_API_HASH">
              <input type="password" id="env_TG_SESSION_STRING" class="text-input" placeholder="TG_SESSION_STRING">
            </div>
          </details>
        </div>

        <!-- Card: Security & Railway Direct Hosting -->
        <div class="section-card">
          <div class="section-title">
            <span>🔒 Доступ и Railway</span>
            <span class="section-badge">Basic Auth & Direct MP4</span>
          </div>

          <div class="input-group">
            <div class="input-label">STUDIO_USER (Логин администратора)</div>
            <div class="text-input-wrap">
              <input type="text" id="env_STUDIO_USER" class="text-input" placeholder="admin">
            </div>
          </div>

          <div class="input-group">
            <div class="input-label">STUDIO_PASSWORD (Пароль Студии)</div>
            <div class="text-input-wrap">
              <input type="password" id="env_STUDIO_PASSWORD" class="text-input" placeholder="changeme">
              <button class="btn-toggle-eye" onclick="toggleSecret('env_STUDIO_PASSWORD')">👁️</button>
            </div>
          </div>

          <div class="input-group">
            <div class="input-label">PUBLIC_BASE_URL (Публичный URL Railway)</div>
            <div class="text-input-wrap">
              <input type="text" id="env_PUBLIC_BASE_URL" class="text-input" placeholder="https://xxx.up.railway.app">
            </div>
            <div style="font-size: 11px; color: var(--text-muted); margin-top: 3px;">
              Позволяет публиковать Reels в Instagram напрямую с сервера без Cloudflare R2 (/public_media/...)
            </div>
          </div>
        </div>

        <!-- Card: Cloudflare R2 -->
        <div class="section-card">
          <div class="section-title">
            <span>Cloudflare R2 Storage</span>
            <button class="btn-secondary" style="padding: 4px 10px;" onclick="testR2()">🧪 Проверить R2</button>
          </div>

          <div class="input-group">
            <div class="input-label">R2_ACCOUNT_ID</div>
            <div class="text-input-wrap">
              <input type="text" id="env_R2_ACCOUNT_ID" class="text-input" placeholder="Cloudflare Account ID">
            </div>
          </div>

          <div class="input-group">
            <div class="input-label">R2_ACCESS_KEY_ID</div>
            <div class="text-input-wrap">
              <input type="text" id="env_R2_ACCESS_KEY_ID" class="text-input" placeholder="R2 Access Key">
            </div>
          </div>

          <div class="input-group">
            <div class="input-label">R2_SECRET_ACCESS_KEY</div>
            <div class="text-input-wrap">
              <input type="password" id="env_R2_SECRET_ACCESS_KEY" class="text-input" placeholder="R2 Secret Key">
              <button class="btn-toggle-eye" onclick="toggleSecret('env_R2_SECRET_ACCESS_KEY')">👁️</button>
            </div>
          </div>

          <div class="input-group">
            <div class="input-label">R2_BUCKET_NAME</div>
            <div class="text-input-wrap">
              <input type="text" id="env_R2_BUCKET_NAME" class="text-input" placeholder="reels-temp">
            </div>
          </div>

          <div class="input-group">
            <div class="input-label">R2_PUBLIC_BASE_URL (Публичный URL бакета)</div>
            <div class="text-input-wrap">
              <input type="text" id="env_R2_PUBLIC_BASE_URL" class="text-input" placeholder="https://pub-xxxx.r2.dev">
            </div>
          </div>

          <div id="r2StatusMsg" style="font-size: 12px; margin-top: 6px; display: none;"></div>
        </div>

        <!-- Card: Google Gemini AI -->
        <div class="section-card">
          <div class="section-title">
            <span>Google Gemini Flash AI</span>
            <span class="section-badge">Опционально</span>
          </div>

          <div class="input-group">
            <div class="input-label">GEMINI_API_KEY (aistudio.google.com)</div>
            <div class="text-input-wrap">
              <input type="password" id="env_GEMINI_API_KEY" class="text-input" placeholder="AIzaSy...">
              <button class="btn-toggle-eye" onclick="toggleSecret('env_GEMINI_API_KEY')">👁️</button>
            </div>
          </div>

          <div class="form-row">
            <div>
              <div class="form-label">Включить AI-контроль качества и SEO-подписи</div>
              <div class="form-desc">Слушает речь из кружка и смотрит 4 кадра → пишет 1–2 строки с ключевыми словами для поиска Reels/Shorts, призыв к пересылке и 3–4 точных хештега (без спама)</div>
            </div>
            <label class="switch">
              <input type="checkbox" id="cfg_ai_enabled" onchange="if(!config.ai_reviewer) config.ai_reviewer = {}; config.ai_reviewer.enabled = this.checked;">
              <span class="slider"></span>
            </label>
          </div>
        </div>

      </div>

      <!-- Section: Global Default Captions -->
      <div class="section-card">
        <div class="section-title">
          <span>📝 Шаблоны описаний (ротация default_captions)</span>
          <span class="section-badge">Глобальные</span>
        </div>
        <div style="font-size: 12px; color: var(--text-muted); margin-bottom: 8px;">
          Список общих подписей по умолчанию (по одной на строку). Если у аккаунта не задано индивидуальное описание, ролик случайным образом выберет одну из этих строк:
        </div>
        <div class="input-group">
          <textarea id="cfg_default_captions" class="text-input" rows="5" style="resize: vertical; font-family: inherit;" placeholder="Подписывайся, чтобы не пропустить лучшее! 🔥&#10;Сохраняй себе в закладки, чтобы не потерять 📌&#10;Делись с друзьями прямо сейчас! 🚀" onchange="config.default_captions = this.value.split('\n').map(s => s.trim()).filter(Boolean)"></textarea>
        </div>
      </div>

      <!-- Section: Video Cover for all videos -->
      <div class="section-card">
        <div class="section-title">
          <span>🖼️ Обложка для видео (Reels Cover / Thumbnail)</span>
          <span class="section-badge">Для всех видео</span>
        </div>
        <div style="font-size: 12px; color: var(--text-muted); margin-bottom: 12px;">
          Установите единую обложку для всех публикуемых Reels. При постинге обложка автоматически передаётся в Instagram API (параметр <code>cover_url</code>). Если обложка не задана, Instagram использует стандартный первый кадр видео.
        </div>

        <div id="defaultCoverPreviewWrap" style="display: flex; gap: 20px; align-items: flex-start;">
          <div id="defaultCoverImgContainer" style="width: 120px; height: 213px; background: rgba(0,0,0,0.35); border-radius: 12px; border: 1px dashed var(--card-border); display: flex; align-items: center; justify-content: center; overflow: hidden; flex-shrink: 0; box-shadow: 0 4px 12px rgba(0,0,0,0.2);">
            <span id="defaultCoverEmptyText" style="font-size: 11px; color: var(--text-muted); text-align: center; padding: 10px;">Нет активной обложки</span>
            <img id="defaultCoverImg" src="" style="width: 100%; height: 100%; object-fit: cover; display: none;">
          </div>

          <div style="flex: 1; display: flex; flex-direction: column; gap: 8px;">
            <div id="defaultCoverInfo" style="font-size: 13px; color: var(--text);">
              <b>Статус:</b> <span id="defaultCoverStatusText" style="color: var(--text-muted);">Не установлена (Instagram использует первый кадр)</span>
            </div>
            <div id="defaultCoverPathText" style="font-size: 12px; color: var(--text-muted); font-family: monospace;"></div>

            <div style="display: flex; gap: 10px; margin-top: 10px; flex-wrap: wrap;">
              <div class="btn-primary file-picker-zone" style="padding: 10px 16px; min-height: 44px; font-size: 13px; display: inline-flex; align-items: center;">
                <span>📁 Загрузить обложку для всех видео</span>
                <input type="file" id="coverFileInput" aria-label="Загрузить обложку Reels" accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp" onchange="uploadCoverFile(this)">
              </div>
              <button type="button" class="btn-secondary" style="padding: 7px 14px; font-size: 13px;" onclick="testCoverMetaReachability()">
                🔍 Проверить доступность для Meta
              </button>
              <button type="button" id="btnDeleteCover" class="btn-secondary" style="color: var(--danger); padding: 7px 14px; font-size: 13px; display: none;" onclick="removeDefaultCover()">
                🗑️ Удалить обложку
              </button>
            </div>
            <div id="coverDiagMsg" style="font-size: 12px; margin-top: 6px; display: none; line-height: 1.4;"></div>
            <div style="font-size: 11px; color: var(--text-muted); margin-top: 6px; line-height: 1.5;">
              💡 <b>Рекомендация:</b> Загружайте вертикальное изображение с соотношением сторон <b>9:16 (1080x1920)</b>. Поддерживаются JPG, PNG, WEBP — система автоматически конвертирует и оптимизирует изображение в чистый JPEG для Meta Reels API.
            </div>
          </div>
        </div>

        <!-- Available covers gallery -->
        <div id="coversGalleryWrap" style="margin-top: 14px; border-top: 1px solid var(--card-border); padding-top: 12px; display: none;">
          <div style="font-size: 12px; font-weight: 600; color: var(--text-muted); margin-bottom: 8px;">
            Доступные обложки на сервере (<span id="coversCountText">0</span>):
          </div>
          <div id="coversGalleryList" style="display: flex; gap: 12px; overflow-x: auto; padding-bottom: 8px;"></div>
        </div>
      </div>

    </div>
  </div>

  <!-- ================= TAB 3: ОЧЕРЕДЬ И ФЕРМА ================= -->
  <div class="tab-page" id="tab-farm">
    <div class="farm-layout">

      <!-- Top Metric Cards -->
      <div class="stats-bar">
        <div class="stat-card">
          <div class="stat-label">📥 В очереди</div>
          <div class="stat-value" id="cnt_new" style="color: #FFF;">0</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">⏳ Ждут аппрува</div>
          <div class="stat-value" id="cnt_review" style="color: var(--warning);">0</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">📅 Запланировано</div>
          <div class="stat-value" id="cnt_approved" style="color: var(--accent);">0</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">✅ Опубликовано</div>
          <div class="stat-value" id="cnt_posted" style="color: var(--success);">0</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">⚠️ Ошибки</div>
          <div class="stat-value" id="cnt_failed" style="color: var(--danger);">0</div>
        </div>
        <div class="stat-card" id="card_volume" style="cursor: pointer;" onclick="purgeVolumeAction()" title="Нажмите для принудительной очистки диска">
          <div class="stat-label">💾 Диск Volume</div>
          <div class="stat-value" id="cnt_volume" style="font-size: 15px; color: var(--accent);">-- / 500 MB</div>
          <div style="font-size: 10px; color: var(--text-muted); margin-top: 3px;" id="cnt_volume_action">🧹 Нажмите для очистки</div>
        </div>
      </div>

      <!-- Quick Action & Autopilot Bar -->
      <div class="farm-actions">
        <div style="display: flex; gap: 16px; flex-wrap: wrap; align-items: center;">
          <div class="autopilot-box">
            <label class="switch">
              <input type="checkbox" id="autopilotToggle" onchange="toggleAutopilot(this.checked)">
              <span class="slider"></span>
            </label>
            <div>
              <div style="font-size: 14px; font-weight: 600;">⚡ Режим автопилота</div>
              <div style="font-size: 11px; color: var(--text-muted);">
                Собирает кружки, рендерит и ставит в график публикации без подтверждения
              </div>
            </div>
          </div>

          <div class="autopilot-box">
            <label class="switch">
              <input type="checkbox" id="channelCollectToggle" onchange="toggleChannelCollect(this.checked)">
              <span class="slider"></span>
            </label>
            <div>
              <div style="font-size: 14px; font-weight: 600;">📡 Автосбор из ТГ-каналов</div>
              <div style="font-size: 11px; color: var(--text-muted);">
                Раз в 15 мин скачивает свежие кружки при неполной очереди
              </div>
            </div>
          </div>
        </div>

        <div style="display: flex; gap: 10px; flex-wrap: wrap;">
          <button class="btn-secondary" onclick="triggerCollectorRun()">
            <span>📥 Забрать порцию из ТГ</span>
          </button>
          <button class="btn-secondary" onclick="triggerCleanupTempFiles()">
            <span>🧹 Очистить временные файлы</span>
          </button>
          <button class="btn-secondary" onclick="triggerScanInput()">
            <span>📁 Сканировать input_local</span>
          </button>
          <button class="btn-secondary" onclick="refreshFarmData()">
            <span>🔄 Обновить</span>
          </button>
        </div>
      </div>

      <!-- Queue Table -->
      <div class="queue-table-wrap">
        <table>
          <thead>
            <tr>
              <th>Превью</th>
              <th>ID / Ключ</th>
              <th>Аккаунт</th>
              <th>Статус</th>
              <th>Длительность</th>
              <th>Оценка QA</th>
              <th>Время / Расписание</th>
              <th style="text-align: right;">Действия</th>
            </tr>
          </thead>
          <tbody id="queueTableBody">
            <tr>
              <td colspan="8" style="text-align: center; color: var(--text-muted); padding: 30px;">
                Загрузка очереди видео...
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Live Terminal Console -->
      <div class="terminal-card">
        <div class="terminal-header">
          <span>📟 Консоль логов (data/logs/farm.log)</span>
          <span style="font-size: 11px; color: var(--accent);" id="logAutoUpdateNotice">Автообновление: 5 сек</span>
        </div>
        <div class="terminal-body" id="terminalLogs">Ожидание логов...</div>
      </div>

    </div>
  </div>

  <!-- Toast Notification -->
  <div class="toast" id="toast">Настройки сохранены</div>

  <!-- iOS-Style Mobile Bottom Tab Bar -->
  <nav class="mobile-tab-bar" id="mobileTabBar">
    <button class="mobile-tab-item active" data-tab="studio" onclick="switchMainTab('studio', this)">
      <span class="mobile-tab-icon">🎨</span>
      <span class="mobile-tab-label">Студия</span>
    </button>
    <button class="mobile-tab-item" data-tab="config" onclick="switchMainTab('config', this)">
      <span class="mobile-tab-icon">🌐</span>
      <span class="mobile-tab-label">Площадки</span>
    </button>
    <button class="mobile-tab-item" data-tab="farm" onclick="switchMainTab('farm', this)">
      <span class="mobile-tab-icon">📊</span>
      <span class="mobile-tab-label">Ферма</span>
    </button>
  </nav>

  <!-- JavaScript Application Logic -->
  <script>
    let config = {};
    let envVars = {};
    let currentAccount = "acc1";
    let activeTab = "studio";
    const scale = 300 / 1080; // Exactly 0.27777... canvas coordinate ratio
    let pollTimer = null;
    window._queueVideosMap = {};

    function escapeHtml(str) {
      return String(str ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    // --- Tab Switching (Synchronized between Desktop Header & Mobile Bottom Bar) ---
    function switchMainTab(tabId, clickedEl) {
      if (!["studio", "config", "farm"].includes(tabId)) {
        tabId = "studio";
      }
      activeTab = tabId;

      // Sync Desktop tabs
      document.querySelectorAll(".nav-tab").forEach(t => {
        if (t.getAttribute("data-tab") === tabId) {
          t.classList.add("active");
        } else {
          t.classList.remove("active");
        }
      });

      // Sync Mobile bottom tabs
      document.querySelectorAll(".mobile-tab-item").forEach(t => {
        if (t.getAttribute("data-tab") === tabId) {
          t.classList.add("active");
        } else {
          t.classList.remove("active");
        }
      });

      // Switch active tab page
      document.querySelectorAll(".tab-page").forEach(p => p.classList.remove("active"));
      const targetPage = document.getElementById(`tab-${tabId}`);
      if (targetPage) targetPage.classList.add("active");

      // Smooth scroll to top when changing tabs
      window.scrollTo({ top: 0, behavior: "smooth" });

      if (tabId === "farm") {
        refreshFarmData();
      } else if (tabId === "config") {
        renderTelegramChannelsUI();
        renderInstagramAccountsConfig();
        loadCoversUI();
      }
    }

    // --- Initialization ---
    async function init() {
      await loadAppConfig();
      await loadAppEnv();
      setupDraggables2D();
      renderAccountTabs();
      loadAccount(currentAccount);
      loadBackgrounds();
      loadMusic();
      startPolling();
      try {
        const qs = new URLSearchParams(window.location.search);
        const tabParam = qs.get("tab");
        if (tabParam) {
          switchMainTab(tabParam);
        }
        const ytConn = qs.get("yt_connected");
        if (ytConn) {
          showToast(`✅ YouTube канал для ${ytConn} успешно подключён!`);
          window.history.replaceState({}, "", "/?tab=config");
        }
      } catch (_) {}
    }

    async function loadAppConfig() {
      try {
        const res = await fetch("/api/config", { credentials: "same-origin" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const loaded = await readJsonSafe(res);
        if (!loaded || typeof loaded !== "object" || !loaded.accounts) {
          throw new Error("Некорректный ответ /api/config");
        }
        config = loaded;
        if (!config.accounts || Object.keys(config.accounts).length === 0) {
          config.accounts = { acc1: { name: "acc1" } };
        }
        currentAccount = Object.keys(config.accounts)[0];
        document.getElementById("autopilotToggle").checked = Boolean(config.autopilot || (config.telegram && config.telegram.autopilot));
        const colEl = document.getElementById("channelCollectToggle");
        if (colEl) {
          colEl.checked = Boolean(config.telegram && config.telegram.channel_collection_enabled);
        }
      } catch (e) {
        console.error("Failed to load config:", e);
        showToast("⚠️ Не удалось загрузить config.yaml");
      }
    }

    async function loadAppEnv() {
      try {
        const res = await fetch("/api/env", { credentials: "same-origin" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await readJsonSafe(res);
        envVars = (data && data.env) || {};
        populateEnvFields();
      } catch (e) {
        console.error("Failed to load env:", e);
        showToast("⚠️ Не удалось загрузить переменные .env");
      }
    }

    function populateEnvFields() {
      for (const [k, v] of Object.entries(envVars)) {
        const el = document.getElementById(`env_${k}`);
        if (el) el.value = v;
      }
      if (config.ai_reviewer) {
        document.getElementById("cfg_ai_enabled").checked = !!config.ai_reviewer.enabled;
      }
      const defCapsEl = document.getElementById("cfg_default_captions");
      if (defCapsEl) {
        defCapsEl.value = (config.default_captions || []).join('\n');
      }
      const distEl = document.getElementById("cfg_distribution_mode");
      if (distEl) {
        distEl.value = config.distribution_mode || (config.telegram && config.telegram.distribution_mode) || "round_robin";
      }
      renderTelegramChannelsUI();
      renderInstagramAccountsConfig();
      loadCoversUI();
    }

    async function readJsonSafe(res) {
      try {
        return await res.json();
      } catch (_) {
        return {};
      }
    }

    // --- Video Cover Management ---
    async function loadCoversUI() {
      try {
        const res = await fetch("/api/assets/covers", { credentials: "same-origin" });
        if (!res.ok) return;
        const data = await readJsonSafe(res);
        const defCover = data.default_cover || "";
        const imgEl = document.getElementById("defaultCoverImg");
        const emptyEl = document.getElementById("defaultCoverEmptyText");
        const statusEl = document.getElementById("defaultCoverStatusText");
        const pathEl = document.getElementById("defaultCoverPathText");
        const btnDelete = document.getElementById("btnDeleteCover");

        // Keep config in memory in sync so subsequent saves never wipe default_cover
        if (typeof config !== "undefined" && config) {
          config.default_cover = defCover;
          if (!config.paths) config.paths = {};
          config.paths.default_cover = defCover;
        }

        if (defCover && data.default_cover_url) {
          if (imgEl) {
            imgEl.src = data.default_cover_url + "?t=" + Date.now();
            imgEl.style.display = "block";
          }
          if (emptyEl) emptyEl.style.display = "none";
          if (statusEl) {
            statusEl.innerHTML = `<span style="color: var(--success); font-weight: 600;">✅ Установлена для всех видео</span>`;
          }
          if (pathEl) {
            pathEl.textContent = `Файл: ${defCover}`;
          }
          if (btnDelete) btnDelete.style.display = "inline-flex";
        } else {
          if (imgEl) {
            imgEl.src = "";
            imgEl.style.display = "none";
          }
          if (emptyEl) emptyEl.style.display = "block";
          if (statusEl) {
            statusEl.innerHTML = `<span style="color: var(--text-muted);">Не установлена (Instagram использует первый кадр)</span>`;
          }
          if (pathEl) pathEl.textContent = "";
          if (btnDelete) btnDelete.style.display = "none";
        }

        // Render covers gallery list
        const galleryWrap = document.getElementById("coversGalleryWrap");
        const galleryList = document.getElementById("coversGalleryList");
        const countText = document.getElementById("coversCountText");
        const covers = data.covers || [];

        if (countText) countText.textContent = covers.length;

        if (galleryWrap && galleryList) {
          if (covers.length > 0) {
            galleryWrap.style.display = "block";
            galleryList.innerHTML = "";
            covers.forEach(c => {
              const isActive = (defCover === c.rel_path || defCover.endsWith("/" + c.name) || defCover === c.name);
              const card = document.createElement("div");
              card.style.cssText = `width: 100px; flex-shrink: 0; background: rgba(0,0,0,0.3); border-radius: 8px; border: 1px solid ${isActive ? 'var(--accent)' : 'var(--card-border)'}; padding: 6px; display: flex; flex-direction: column; align-items: center; gap: 4px; position: relative;`;

              const img = document.createElement("img");
              img.src = `${c.url}?t=${Date.now()}`;
              img.style.cssText = "width: 100%; height: 130px; object-fit: cover; border-radius: 4px;";
              card.appendChild(img);

              const nameEl = document.createElement("div");
              nameEl.style.cssText = "font-size: 10px; color: var(--text-muted); text-overflow: ellipsis; overflow: hidden; white-space: nowrap; width: 100%; text-align: center;";
              nameEl.title = c.name;
              nameEl.textContent = c.name;
              card.appendChild(nameEl);

              const sizeEl = document.createElement("div");
              sizeEl.style.cssText = "font-size: 9px; color: var(--text-muted);";
              sizeEl.textContent = `${c.size_kb} KB`;
              card.appendChild(sizeEl);

              if (isActive) {
                const badge = document.createElement("span");
                badge.style.cssText = "font-size: 10px; color: var(--success); font-weight: 600; margin-top: 2px;";
                badge.textContent = "✅ Активна";
                card.appendChild(badge);
              } else {
                const pickBtn = document.createElement("button");
                pickBtn.type = "button";
                pickBtn.className = "btn-secondary";
                pickBtn.style.cssText = "font-size: 10px; padding: 3px 8px; width: 100%; margin-top: 2px;";
                pickBtn.textContent = "Выбрать";
                pickBtn.onclick = () => setDefaultCoverPath(c.rel_path);
                card.appendChild(pickBtn);
              }

              const delBtn = document.createElement("button");
              delBtn.type = "button";
              delBtn.className = "btn-secondary";
              delBtn.style.cssText = "position: absolute; top: 4px; right: 4px; padding: 2px 4px; font-size: 9px; color: var(--danger); background: rgba(0,0,0,0.6);";
              delBtn.title = "Удалить файл";
              delBtn.textContent = "✕";
              delBtn.onclick = () => deleteCoverFile(c.name);
              card.appendChild(delBtn);

              galleryList.appendChild(card);
            });
          } else {
            galleryWrap.style.display = "none";
            galleryList.innerHTML = "";
          }
        }
      } catch (e) {
        console.error("Failed to load covers:", e);
      }
    }

    async function testCoverMetaReachability() {
      const box = document.getElementById("coverDiagMsg");
      if (box) {
        box.style.display = "block";
        box.style.color = "var(--text-muted)";
        box.textContent = "⏳ Проверка обложки и доступности URL для краулера Meta (facebookexternalhit)...";
      }
      try {
        const res = await fetch("/api/debug/test-cover-reachability", {
          method: "POST",
          credentials: "same-origin",
        });
        const data = await readJsonSafe(res);
        if (box) {
          box.style.display = "block";
          box.style.color = data.ok ? "var(--success)" : "var(--danger)";
          box.textContent = data.message || (data.ok ? "✅ Доступно для Meta" : `❌ Ошибка проверки (HTTP ${res.status})`);
        }
      } catch (e) {
        if (box) {
          box.style.display = "block";
          box.style.color = "var(--danger)";
          box.textContent = `❌ Ошибка запроса диагностики: ${e}`;
        }
      }
    }

    async function setDefaultCoverPath(coverPath) {
      try {
        const res = await fetch("/api/settings/default-cover", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cover_path: coverPath }),
          credentials: "same-origin",
        });
        const data = await readJsonSafe(res);
        if (res.ok && data.status === "ok") {
          showToast("✅ Обложка активирована для всех видео!");
          if (typeof config !== "undefined" && config) {
            config.default_cover = coverPath;
            if (!config.paths) config.paths = {};
            config.paths.default_cover = coverPath;
          }
          await loadCoversUI();
        } else {
          showToast("❌ " + (data.detail || `Ошибка (HTTP ${res.status})`));
        }
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    async function deleteCoverFile(filename) {
      if (!confirm(`Удалить файл обложки «${filename}»?`)) return;
      try {
        const res = await fetch(`/api/assets/covers/${encodeURIComponent(filename)}`, {
          method: "DELETE",
          credentials: "same-origin",
        });
        const data = await readJsonSafe(res);
        if (res.ok && data.status === "ok") {
          showToast("Файл обложки удалён");
          await loadCoversUI();
        } else {
          showToast("❌ " + (data.detail || `Ошибка удаления (HTTP ${res.status})`));
        }
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    async function uploadCoverFile(input) {
      if (!input.files || input.files.length === 0) return;
      const file = input.files[0];
      if (!file.size) {
        showToast("❌ Выбран пустой файл (0 байт)");
        input.value = "";
        return;
      }
      if (file.size > 25 * 1024 * 1024) {
        showToast("❌ Обложка слишком большая (макс. 25 МБ)");
        input.value = "";
        return;
      }
      const formData = new FormData();
      formData.append("file", file);

      showToast("⏳ Загрузка и оптимизация обложки (9:16 1080x1920)...");
      try {
        const res = await fetch("/api/assets/covers/upload?set_as_default=true", {
          method: "POST",
          body: formData,
          credentials: "same-origin",
        });
        const data = await readJsonSafe(res);
        if (res.ok && data.status === "ok") {
          showToast(`✅ Обложка установлена для всех видео!`);
          if (typeof config !== "undefined" && config) {
            config.default_cover = data.rel_path;
            if (!config.paths) config.paths = {};
            config.paths.default_cover = data.rel_path;
          }
          await loadCoversUI();
        } else {
          showToast("❌ " + (data.detail || data.message || `Ошибка загрузки обложки (HTTP ${res.status})`));
        }
      } catch (e) {
        showToast(`❌ Ошибка сети: ${e}`);
      } finally {
        input.value = "";
      }
    }

    async function removeDefaultCover() {
      if (!confirm("Удалить обложку по умолчанию? Reels будут публиковаться со стандартным первым кадром.")) return;
      try {
        const res = await fetch("/api/settings/default-cover", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cover_path: "" }),
          credentials: "same-origin",
        });
        const data = await readJsonSafe(res);
        if (res.ok && data.status === "ok") {
          showToast("Обложка по умолчанию отключена");
          if (typeof config !== "undefined" && config) {
            config.default_cover = "";
            if (config.paths) config.paths.default_cover = "";
          }
          await loadCoversUI();
        } else {
          showToast(`Ошибка: ${(data && data.detail) || res.status}`);
        }
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    async function changeVideoCoverPrompt(videoId, currentCover) {
      if (currentCover === undefined) {
        const rec = window._queueVideosMap && window._queueVideosMap[videoId];
        currentCover = (rec && rec.cover_path) || "";
      }
      const choice = prompt(
        `Обложка для видео #${videoId}:\n` +
        `• Укажите путь к файлу (например: data/uploads/covers/my_cover.jpg)\n` +
        `• Или оставьте пустым, чтобы использовать обложку по умолчанию:`,
        currentCover || ""
      );
      if (choice === null) return;
      try {
        const res = await fetch(`/api/queue/${videoId}/cover`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cover_path: choice.trim() }),
        });
        const data = await readJsonSafe(res);
        if (res.ok) {
          showToast(choice.trim() ? `Обложка видео #${videoId} обновлена` : `Видео #${videoId} использует общую обложку`);
          refreshFarmData();
        } else {
          showToast(`Ошибка обложки: ${(data && data.detail) || res.status}`);
        }
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    // --- Profile Tabs ---
    function renderAccountTabs() {
      const container = document.getElementById("accTabs");
      container.innerHTML = "";
      Object.keys(config.accounts).forEach(acc => {
        const btn = document.createElement("button");
        btn.className = `acc-tab ${acc === currentAccount ? "active" : ""}`;
        btn.textContent = acc;
        btn.onclick = () => {
          currentAccount = acc;
          renderAccountTabs();
          loadAccount(acc);
          loadBackgrounds();
        };
        container.appendChild(btn);
      });

      const addBtn = document.createElement("button");
      addBtn.className = "acc-tab acc-tab-add";
      addBtn.textContent = "+ Профиль";
      addBtn.onclick = createProfile;
      container.appendChild(addBtn);

      renderCopySettingsBar();
    }

    function renderCopySettingsBar() {
      const bar = document.getElementById("copySettingsBar");
      const sel = document.getElementById("copySourceSelect");
      const tgtLbl = document.getElementById("copyTargetLabel");
      if (!bar || !sel) return;

      const others = Object.keys(config.accounts || {}).filter(k => k !== currentAccount);
      if (others.length === 0) {
        bar.style.display = "none";
        return;
      }

      const prevVal = sel.value;
      sel.innerHTML = "";
      others.forEach(src => {
        const plat = _inferAccountPlatform(src, config.accounts[src]);
        const platLabel = plat === "youtube" ? "YouTube" : (plat === "vk" ? "VK" : "Instagram");
        const opt = document.createElement("option");
        opt.value = src;
        opt.textContent = `${src} (${platLabel})`;
        sel.appendChild(opt);
      });
      if (prevVal && others.includes(prevVal)) {
        sel.value = prevVal;
      }
      if (tgtLbl) tgtLbl.textContent = currentAccount;
      bar.style.display = "flex";
    }

    async function copySettingsFromAccount() {
      const sel = document.getElementById("copySourceSelect");
      const bgChk = document.getElementById("copyBgFilesChk");
      const btn = document.getElementById("btnCopyFromAccount");
      const srcAcc = sel ? sel.value : "";
      if (!srcAcc || srcAcc === currentAccount) {
        showToast("Выберите другой профиль для переноса настроек");
        return;
      }
      const copyBgs = Boolean(bgChk && bgChk.checked);
      if (btn) btn.disabled = true;
      try {
        // Save any unsaved local slider tweaks before copying on backend
        await saveConfigSilently();
        const res = await fetch(
          `/api/accounts/${encodeURIComponent(currentAccount)}/copy-from/${encodeURIComponent(srcAcc)}`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "same-origin",
            body: JSON.stringify({ copy_backgrounds: copyBgs, copy_caption: false }),
          }
        );
        const data = await readJsonSafe(res);
        if (!res.ok || data.status !== "ok") {
          showToast(`Ошибка переноса: ${(data && (data.detail || data.message)) || res.status}`);
          return;
        }
        if (data.account_config) {
          config.accounts[currentAccount] = data.account_config;
        }
        loadAccount(currentAccount);
        await loadBackgrounds();
        renderInstagramAccountsConfig();
        const bgNote = (data.copied_backgrounds && data.copied_backgrounds.length)
          ? ` (+ ${data.copied_backgrounds.length} фонов)`
          : "";
        showToast(`✅ Настройки из ${srcAcc} перенесены в ${currentAccount}${bgNote}!`);
      } catch (e) {
        showToast(`Ошибка переноса: ${e}`);
      } finally {
        if (btn) btn.disabled = false;
      }
    }

    function createProfile() {
      const rawName = prompt("Введите имя нового профиля (например: acc3):");
      if (!rawName) return;
      const name = rawName.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
      if (!name) {
        alert("Допустимы только латинские буквы, цифры, _ и -");
        return;
      }
      if (config.accounts[name]) {
        alert("Профиль с таким именем уже существует!");
        return;
      }
      const cloned = JSON.parse(JSON.stringify(config.accounts[currentAccount] || {}));
      delete cloned.platform;
      delete cloned.instagram_account_id;
      delete cloned.ig_user_id;
      delete cloned.vk_group_id;
      delete cloned.vk_upload_mode;
      delete cloned.yt_privacy;
      delete cloned.yt_category_id;
      delete cloned.yt_made_for_kids;
      delete cloned.yt_default_tags;
      delete cloned.credentials;
      cloned.name = name;
      cloned.bg_dir = `assets/backgrounds/${name}`;
      config.accounts[name] = cloned;
      currentAccount = name;
      renderAccountTabs();
      renderInstagramAccountsConfig();
      loadAccount(name);
      loadBackgrounds();
      showToast(`Профиль ${name} создан`);
    }

    function loadAccount(acc) {
      const p = config.accounts[acc] || {};

      setVal("banner_y", p.banner_y ?? 0, "px");
      setVal("banner_x_offset", p.banner_x_offset ?? 0, "px");
      setVal("banner_scale", p.banner_scale ?? 1.0, "x");
      setVal("circle_size", p.circle_size ?? 800, "px");
      setVal("circle_y", p.circle_y ?? 680, "px");
      setVal("circle_x_offset", p.circle_x_offset ?? 0, "px");
      setVal("corner_radius", p.corner_radius ?? 120, "px");
      setVal("circle_border_px", p.circle_border_px ?? 3, "px");
      setVal("bg_dim", p.bg_dim ?? 0.15, "");
      setVal("bg_blur", p.bg_blur ?? 0, "px");
      setVal("music_volume", p.music_volume ?? 0.25, "");
      setVal("music_start_offset", p.music_start_offset ?? 0.0, "с");

      const autoMus = p.auto_music_by_loudness ?? false;
      document.getElementById("auto_music_by_loudness").checked = autoMus;
      document.getElementById("loudnessThresholdRow").style.display = autoMus ? "flex" : "none";
      setVal("loudness_threshold_db", p.loudness_threshold_db ?? -28.0, " dB");

      document.getElementById("circle_shadow").checked = p.circle_shadow ?? true;
      document.getElementById("trim_start_silence").checked = p.trim_start_silence ?? false;
      document.getElementById("uniquify_enabled").checked = p.uniquify_enabled ?? true;
      const mirrorEl = document.getElementById("mirror_circle");
      if (mirrorEl) mirrorEl.checked = p.mirror_circle ?? false;

      const shape = p.shape || "circle";
      document.querySelectorAll("#shapeSelector .seg-item").forEach(b => {
        b.classList.toggle("active", (b.textContent === "Круг" && shape === "circle") || (b.textContent !== "Круг" && shape === "rounded_square"));
      });
      document.getElementById("cornerRow").style.display = shape === "rounded_square" ? "flex" : "none";

      const ducking = p.ducking_strength ?? 4;
      document.querySelectorAll("#duckingSelector .seg-item").forEach(b => {
        b.classList.toggle("active", b.textContent.includes(ducking.toString()));
      });

      const fade = p.end_fade_video ?? 0.4;
      document.querySelectorAll("#fadeSelector .seg-item").forEach(b => {
        b.classList.toggle("active", b.textContent.startsWith(fade.toFixed(1)));
      });

      document.getElementById("bgDirLabel").textContent = p.bg_dir || `assets/backgrounds/${acc}`;
      updatePreview();
    }

    function setVal(id, val, unit) {
      const el = document.getElementById(id);
      if (el) el.value = val;
      const pill = document.getElementById(`val_${id}`);
      if (pill) pill.textContent = typeof val === "number" && !Number.isInteger(val) ? val.toFixed(2) + unit : val + unit;
    }

    function updateParam(key, val) {
      if (!config.accounts[currentAccount]) return;
      if (typeof val === "string" && !isNaN(val)) {
        val = Number(val);
      }
      config.accounts[currentAccount][key] = val;
      const pill = document.getElementById(`val_${key}`);
      if (pill) {
        const unit = key.includes("scale") ? "x" : (key.includes("offset") && key.includes("music") ? "с" : (key.includes("threshold") ? " dB" : (key.includes("volume") || key.includes("dim") ? "" : "px")));
        pill.textContent = typeof val === "number" && !Number.isInteger(val) ? val.toFixed(2) + unit : val + unit;
      }
    }

    function resetCenter(type) {
      if (type === "circle") {
        updateParam("circle_x_offset", 0);
        document.getElementById("circle_x_offset").value = 0;
        document.getElementById("val_circle_x_offset").textContent = "0px";
      } else if (type === "banner") {
        updateParam("banner_x_offset", 0);
        document.getElementById("banner_x_offset").value = 0;
        document.getElementById("val_banner_x_offset").textContent = "0px";
      }
      updatePreview();
    }

    function setShape(shape, btn) {
      updateParam("shape", shape);
      document.querySelectorAll("#shapeSelector .seg-item").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById("cornerRow").style.display = shape === "rounded_square" ? "flex" : "none";
      updatePreview();
    }

    function setDucking(val, btn) {
      updateParam("ducking_strength", val);
      document.querySelectorAll("#duckingSelector .seg-item").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
    }

    function setFade(val, btn) {
      updateParam("end_fade_video", val);
      document.querySelectorAll("#fadeSelector .seg-item").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
    }

    function setBannerTimestamp(ts, btn) {
      document.getElementById("prevBannerImg").src = `/api/preview/banner-frame?timestamp=${ts}&_=${Date.now()}`;
      btn.parentElement.querySelectorAll(".seg-item").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
    }

    // --- Mathematical 1:1 Live Preview Updating ---
    function updatePreview() {
      const p = config.accounts[currentAccount] || {};

      // Background
      const dim = p.bg_dim ?? 0.15;
      const blur = p.bg_blur ?? 0;
      const bgEl = document.getElementById("prevBg");
      bgEl.style.filter = `brightness(${1 - dim}) blur(${blur}px)`;

      // Banner
      const bannerY = (p.banner_y ?? 0) * scale;
      const bannerScale = p.banner_scale ?? 1.0;
      const bannerXOffset = (p.banner_x_offset ?? 0) * scale;
      const bannerEl = document.getElementById("prevBanner");
      bannerEl.style.top = `${bannerY}px`;
      bannerEl.style.width = `${300 * bannerScale}px`;
      bannerEl.style.left = `calc(50% + ${bannerXOffset}px)`;
      bannerEl.style.transform = `translateX(-50%)`;

      // Circle
      const circleSize = (p.circle_size ?? 800) * scale;
      const circleY = (p.circle_y ?? 680) * scale;
      const circleXOffset = (p.circle_x_offset ?? 0) * scale;
      const circleEl = document.getElementById("prevCircle");
      circleEl.style.width = `${circleSize}px`;
      circleEl.style.height = `${circleSize}px`;
      circleEl.style.top = `${circleY}px`;
      circleEl.style.left = `calc(50% + ${circleXOffset}px)`;
      circleEl.style.transform = `translateX(-50%)`;

      const shape = p.shape || "circle";
      const radius = (p.corner_radius ?? 120) * scale;
      const borderPx = p.circle_border_px ?? 3;
      circleEl.style.borderRadius = shape === "circle" ? "50%" : `${radius}px`;
      circleEl.style.border = borderPx > 0 ? `${borderPx}px solid rgba(255, 255, 255, 0.85)` : "none";
      const circleImg = document.getElementById("prevCircleImg");
      if (circleImg) {
        circleImg.style.transform = p.mirror_circle ? "scaleX(-1)" : "";
      }

      // Shadow
      const shadowEl = document.getElementById("prevShadow");
      if (p.circle_shadow ?? true) {
        shadowEl.style.display = "block";
        shadowEl.style.width = `${circleSize}px`;
        shadowEl.style.height = `${circleSize}px`;
        shadowEl.style.top = `${circleY + 6}px`;
        shadowEl.style.left = `calc(50% + ${circleXOffset}px)`;
        shadowEl.style.transform = `translateX(-50%)`;
        shadowEl.style.borderRadius = shape === "circle" ? "50%" : `${radius}px`;
        shadowEl.style.boxShadow = `0 14px 30px rgba(0, 0, 0, 0.8)`;
      } else {
        shadowEl.style.display = "none";
      }
    }

    // --- 2D Interactive Dragging with Magnetic Snap (±12px) ---
    function setupDraggables2D() {
      const bannerEl = document.getElementById("prevBanner");
      const circleEl = document.getElementById("prevCircle");
      const guideLine = document.getElementById("guideLine");

      make2DDraggable(circleEl, "circle", (newX, newY, isSnapped) => {
        const rawY = Math.round(newY / scale);
        const clampedY = Math.max(400, Math.min(1000, rawY));
        updateParam("circle_y", clampedY);
        document.getElementById("circle_y").value = clampedY;
        document.getElementById("val_circle_y").textContent = `${clampedY}px`;

        const rawX = Math.round(newX / scale);
        const clampedX = Math.max(-250, Math.min(250, rawX));
        updateParam("circle_x_offset", clampedX);
        document.getElementById("circle_x_offset").value = clampedX;
        document.getElementById("val_circle_x_offset").textContent = `${clampedX}px`;

        if (isSnapped) {
          guideLine.classList.add("visible");
        } else {
          guideLine.classList.remove("visible");
        }
        updatePreview();
      }, () => {
        guideLine.classList.remove("visible");
      });

      make2DDraggable(bannerEl, "banner", (newX, newY, isSnapped) => {
        const rawY = Math.round(newY / scale);
        const clampedY = Math.max(0, Math.min(400, rawY));
        updateParam("banner_y", clampedY);
        document.getElementById("banner_y").value = clampedY;
        document.getElementById("val_banner_y").textContent = `${clampedY}px`;

        const rawX = Math.round(newX / scale);
        const clampedX = Math.max(-250, Math.min(250, rawX));
        updateParam("banner_x_offset", clampedX);
        document.getElementById("banner_x_offset").value = clampedX;
        document.getElementById("val_banner_x_offset").textContent = `${clampedX}px`;

        if (isSnapped) {
          guideLine.classList.add("visible");
        } else {
          guideLine.classList.remove("visible");
        }
        updatePreview();
      }, () => {
        guideLine.classList.remove("visible");
      });
    }

    function make2DDraggable(element, type, onDrag, onEnd) {
      let startX = 0;
      let startY = 0;
      let initialOffsetX = 0;
      let initialOffsetY = 0;
      let isDragging = false;
      let activePointerId = null;

      function onPointerStart(e) {
        // Only accept primary mouse click or touch
        if (e.pointerType === "mouse" && e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();

        isDragging = true;
        activePointerId = e.pointerId;
        if (element.setPointerCapture) {
          try { element.setPointerCapture(e.pointerId); } catch (_) {}
        }

        startX = e.clientX;
        startY = e.clientY;

        const p = config.accounts[currentAccount] || {};
        initialOffsetX = (type === "circle" ? (p.circle_x_offset ?? 0) : (p.banner_x_offset ?? 0)) * scale;
        initialOffsetY = (type === "circle" ? (p.circle_y ?? 680) : (p.banner_y ?? 0)) * scale;

        function onPointerMove(moveEvent) {
          if (!isDragging) return;
          if (activePointerId !== null && moveEvent.pointerId !== activePointerId) return;
          moveEvent.preventDefault();

          const dx = moveEvent.clientX - startX;
          const dy = moveEvent.clientY - startY;

          let targetX = initialOffsetX + dx;
          let targetY = initialOffsetY + dy;

          // Magnetic snap to center: if within ±12px of 0, snap to 0!
          let isSnapped = false;
          const snapThreshold = 12 * scale; // ~3.3px on phone screen
          if (Math.abs(targetX) <= snapThreshold) {
            targetX = 0;
            isSnapped = true;
            // Subtle mobile haptic feedback on snap
            if (window.navigator && window.navigator.vibrate) {
              try { window.navigator.vibrate(10); } catch (_) {}
            }
          }

          onDrag(targetX, targetY, isSnapped);
        }

        function onPointerEnd(endEvent) {
          if (activePointerId !== null && endEvent.pointerId !== activePointerId) return;
          isDragging = false;
          window.removeEventListener("pointermove", onPointerMove);
          window.removeEventListener("pointerup", onPointerEnd);
          window.removeEventListener("pointercancel", onPointerEnd);

          if (element.releasePointerCapture && activePointerId !== null) {
            try { element.releasePointerCapture(activePointerId); } catch (_) {}
          }
          activePointerId = null;
          onEnd();
        }

        window.addEventListener("pointermove", onPointerMove, { passive: false });
        window.addEventListener("pointerup", onPointerEnd);
        window.addEventListener("pointercancel", onPointerEnd);
      }

      element.addEventListener("pointerdown", onPointerStart);

      // Mobile Touch Fallback for devices without PointerEvent capture
      element.addEventListener("touchstart", (e) => {
        if (window.PointerEvent) return; // handled by pointerdown
        const touch = e.touches[0];
        if (!touch) return;
        e.preventDefault();

        startX = touch.clientX;
        startY = touch.clientY;

        const p = config.accounts[currentAccount] || {};
        initialOffsetX = (type === "circle" ? (p.circle_x_offset ?? 0) : (p.banner_x_offset ?? 0)) * scale;
        initialOffsetY = (type === "circle" ? (p.circle_y ?? 680) : (p.banner_y ?? 0)) * scale;

        function onTouchMove(moveEvent) {
          const t = moveEvent.touches[0];
          if (!t) return;
          moveEvent.preventDefault();

          const dx = t.clientX - startX;
          const dy = t.clientY - startY;

          let targetX = initialOffsetX + dx;
          let targetY = initialOffsetY + dy;

          let isSnapped = false;
          const snapThreshold = 12 * scale;
          if (Math.abs(targetX) <= snapThreshold) {
            targetX = 0;
            isSnapped = true;
          }

          onDrag(targetX, targetY, isSnapped);
        }

        function onTouchEnd() {
          window.removeEventListener("touchmove", onTouchMove);
          window.removeEventListener("touchend", onTouchEnd);
          onEnd();
        }

        window.addEventListener("touchmove", onTouchMove, { passive: false });
        window.addEventListener("touchend", onTouchEnd);
      }, { passive: false });
    }

    // --- Backgrounds Management ---
    async function loadBackgrounds() {
      try {
        const res = await fetch(`/api/assets/backgrounds/${encodeURIComponent(currentAccount)}`, { credentials: "same-origin" });
        const data = await readJsonSafe(res);
        const grid = document.getElementById("bgGrid");
        grid.innerHTML = "";

        if (data.backgrounds && data.backgrounds.length > 0) {
          const fallbackAcc = (data.backgrounds.find(b => b.is_fallback && b.source_account) || {}).source_account;
          const dirLbl = document.getElementById("bgDirLabel");
          if (dirLbl) {
            const basePath = (config.accounts && config.accounts[currentAccount] && config.accounts[currentAccount].bg_dir) || `assets/backgrounds/${currentAccount}`;
            dirLbl.textContent = fallbackAcc ? `${basePath} (общие от ${fallbackAcc})` : basePath;
          }
          data.backgrounds.forEach((bg, idx) => {
            const thumb = document.createElement("div");
            thumb.className = `bg-thumb ${idx === 0 ? "active" : ""}`;
            const img = document.createElement("img");
            img.src = bg.url;
            img.alt = "";
            img.title = bg.name;
            img.loading = "lazy";
            img.onerror = () => { img.style.opacity = "0.2"; };
            const label = document.createElement("div");
            label.className = "bg-thumb-label";
            label.textContent = bg.name;
            const delBtn = document.createElement("button");
            delBtn.className = "bg-thumb-del";
            delBtn.title = "Удалить фон";
            delBtn.textContent = "✕";
            delBtn.onclick = (e) => {
              e.stopPropagation();
              deleteBackground(bg.name);
            };
            thumb.appendChild(img);
            thumb.appendChild(label);
            thumb.appendChild(delBtn);
            thumb.onclick = () => {
              document.querySelectorAll(".bg-thumb").forEach(t => t.classList.remove("active"));
              thumb.classList.add("active");
              document.getElementById("prevBg").src = bg.url;
            };
            grid.appendChild(thumb);
          });
          document.getElementById("prevBg").src = data.backgrounds[0].url;
        } else {
          grid.innerHTML = '<div style="font-size: 11px; color: var(--text-muted); padding: 8px;">Нет видео-фонов в папке аккаунта</div>';
          const prevBgEl = document.getElementById("prevBg");
          if (prevBgEl) prevBgEl.removeAttribute("src");
        }
      } catch (e) {
        console.error("Failed to load backgrounds:", e);
      }
    }

    async function deleteBackground(filename) {
      if (!confirm(`Удалить фон "${filename}"?`)) return;
      try {
        const res = await fetch(`/api/assets/backgrounds/${encodeURIComponent(currentAccount)}/${encodeURIComponent(filename)}`, {
          method: "DELETE",
          credentials: "same-origin",
        });
        if (res.ok) {
          showToast(`Фон ${filename} удалён`);
          loadBackgrounds();
        } else {
          showToast("Ошибка удаления фона");
        }
      } catch (e) {
        showToast("Ошибка соединения");
      }
    }

    async function uploadBackground(input) {
      if (!input.files || input.files.length === 0) return;
      const file = input.files[0];
      if (!file.size) {
        showToast("❌ Выбран пустой файл (0 байт). Скачайте файл из iCloud на устройство.");
        input.value = "";
        return;
      }
      if (file.size > 120 * 1024 * 1024) {
        showToast("❌ Видео-фон слишком большой (максимум 120 МБ)");
        input.value = "";
        return;
      }
      const formData = new FormData();
      formData.append("file", file);

      showToast(`⏳ Загрузка фона ${file.name}...`);
      try {
        const res = await fetch(`/api/assets/backgrounds/${encodeURIComponent(currentAccount)}/upload`, {
          method: "POST",
          body: formData,
          credentials: "same-origin",
        });
        if (res.ok) {
          showToast("✅ Фон успешно загружен!");
          loadBackgrounds();
        } else {
          const err = await readJsonSafe(res);
          showToast("❌ " + (err.detail || `Ошибка загрузки фона (HTTP ${res.status})`));
        }
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      } finally {
        input.value = "";
      }
    }

    // --- Music Management ---
    async function loadMusic() {
      try {
        const res = await fetch("/api/assets/music", { credentials: "same-origin" });
        const data = await readJsonSafe(res);
        const list = document.getElementById("musicList");
        if (!list) return;
        list.innerHTML = "";

        if (data.tracks && data.tracks.length > 0) {
          data.tracks.forEach((t) => {
            const item = document.createElement("div");
            item.className = "music-item";

            const meta = document.createElement("div");
            meta.className = "music-item-meta";
            const nameSpan = document.createElement("span");
            nameSpan.style.cssText = "font-size: 13px; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;";
            nameSpan.textContent = t.name;
            const sizeSpan = document.createElement("span");
            sizeSpan.style.cssText = "font-size: 11px; color: var(--text-muted);";
            sizeSpan.textContent = `${t.size_mb} MB`;
            meta.appendChild(nameSpan);
            meta.appendChild(sizeSpan);
            item.appendChild(meta);

            const audio = document.createElement("audio");
            audio.controls = true;
            audio.src = t.url;
            audio.preload = "none";
            audio.className = "music-item-audio";
            item.appendChild(audio);

            const delBtn = document.createElement("button");
            delBtn.type = "button";
            delBtn.className = "btn btn-secondary";
            delBtn.style.cssText = "color: var(--danger); padding: 4px 8px; font-size: 11px;";
            delBtn.title = "Удалить трек";
            delBtn.textContent = "🗑️";
            delBtn.onclick = () => deleteMusic(t.name);
            item.appendChild(delBtn);
            list.appendChild(item);
          });
        } else {
          list.innerHTML = '<div style="font-size: 12px; color: var(--text-muted); padding: 4px 0;">Нет загруженных музыкальных треков (папка assets/music)</div>';
        }
      } catch (e) {
        console.error("Failed to load music:", e);
      }
    }

    async function uploadMusic(input) {
      if (!input.files || input.files.length === 0) return;
      const file = input.files[0];
      const statusEl = document.getElementById("musicUploadStatus");
      if (!file.size) {
        const msg = "❌ Выбран пустой файл (0 байт). Если файл в iCloud, сначала скачайте его на устройство.";
        if (statusEl) { statusEl.style.display = "block"; statusEl.style.color = "var(--danger)"; statusEl.textContent = msg; }
        showToast(msg);
        input.value = "";
        return;
      }
      if (file.size > 60 * 1024 * 1024) {
        const msg = "❌ Файл слишком большой (максимум 60 МБ).";
        if (statusEl) { statusEl.style.display = "block"; statusEl.style.color = "var(--danger)"; statusEl.textContent = msg; }
        showToast(msg);
        input.value = "";
        return;
      }

      const formData = new FormData();
      formData.append("file", file);

      const loadMsg = `⏳ Загрузка трека ${file.name || "аудио"}...`;
      if (statusEl) { statusEl.style.display = "block"; statusEl.style.color = "var(--text-muted)"; statusEl.textContent = loadMsg; }
      showToast(loadMsg);
      try {
        const res = await fetch("/api/assets/music/upload", {
          method: "POST",
          body: formData,
          credentials: "same-origin",
        });
        if (res.ok) {
          const okData = await readJsonSafe(res);
          const okMsg = okData.converted
            ? `✅ Звук извлечён и добавлен как ${okData.filename}!`
            : `✅ Трек ${okData.filename || file.name} успешно добавлен!`;
          if (statusEl) { statusEl.style.display = "block"; statusEl.style.color = "var(--success)"; statusEl.textContent = okMsg; }
          showToast(okMsg);
          await loadMusic();
        } else {
          const d = await readJsonSafe(res);
          const errText = d.detail || `Ошибка загрузки (HTTP ${res.status})`;
          if (statusEl) { statusEl.style.display = "block"; statusEl.style.color = "var(--danger)"; statusEl.textContent = "❌ " + errText; }
          showToast("❌ " + errText);
        }
      } catch (e) {
        const errNet = `❌ Ошибка сети при загрузке: ${e}`;
        if (statusEl) { statusEl.style.display = "block"; statusEl.style.color = "var(--danger)"; statusEl.textContent = errNet; }
        showToast(errNet);
      } finally {
        input.value = "";
      }
    }

    async function deleteMusic(filename) {
      if (!confirm(`Удалить аудио-трек "${filename}"?`)) return;
      try {
        const res = await fetch(`/api/assets/music/${encodeURIComponent(filename)}`, {
          method: "DELETE",
          credentials: "same-origin",
        });
        if (res.ok) {
          showToast(`Трек ${filename} удалён`);
          loadMusic();
        } else {
          showToast("Ошибка удаления трека");
        }
      } catch (e) {
        showToast("Ошибка соединения");
      }
    }

    async function uploadPreviewCircle(input) {
      if (!input.files || input.files.length === 0) return;
      const file = input.files[0];
      if (!file.size) {
        showToast("❌ Выбран пустой файл (0 байт)");
        input.value = "";
        return;
      }
      if (file.size > 60 * 1024 * 1024) {
        showToast("❌ Файл слишком большой (макс. 60 МБ)");
        input.value = "";
        return;
      }
      const formData = new FormData();
      formData.append("file", file);
      showToast("⏳ Загрузка тестового кружка...");
      try {
        const res = await fetch("/api/assets/preview-circle/upload", {
          method: "POST",
          body: formData,
          credentials: "same-origin",
        });
        if (res.ok) {
          showToast("✅ Тестовый кружок успешно загружен!");
          const statusEl = document.getElementById("previewCircleStatus");
          if (statusEl) {
            statusEl.innerText = "Используется свой тестовый кружок";
            statusEl.style.display = "block";
          }
          const prevImg = document.getElementById("prevCircleImg");
          if (prevImg) {
            prevImg.src = `/api/preview/circle-frame?t=${Date.now()}`;
          }
        } else {
          const err = await readJsonSafe(res);
          showToast("❌ " + (err.detail || `Ошибка загрузки тестового кружка (HTTP ${res.status})`));
        }
      } catch (e) {
        showToast("Ошибка сети при загрузке");
      } finally {
        input.value = "";
      }
    }

    async function resetPreviewCircle() {
      try {
        const res = await fetch("/api/assets/preview-circle", {
          method: "DELETE",
          credentials: "same-origin",
        });
        if (res.ok) {
          showToast("Сброшено к стандартному кружку");
          const statusEl = document.getElementById("previewCircleStatus");
          if (statusEl) {
            statusEl.style.display = "none";
          }
          const prevImg = document.getElementById("prevCircleImg");
          if (prevImg) {
            prevImg.src = `/api/preview/circle-frame?t=${Date.now()}`;
          }
        } else {
          showToast("Ошибка сброса кружка");
        }
      } catch (e) {
        showToast("Ошибка сети");
      }
    }

    function toggleSafeZone() {
      const sz = document.getElementById("safeZone");
      sz.classList.toggle("active");
    }

    // --- Real Video Rendering Preview ---
    async function triggerRenderPreview() {
      await saveConfigSilently();

      const loader = document.getElementById("renderLoading");
      const player = document.getElementById("renderedPlayer");
      const exitBtn = document.getElementById("exitVideoBtn");

      loader.style.display = "flex";

      try {
        const res = await fetch(`/api/render-preview?account=${encodeURIComponent(currentAccount)}`, { method: "POST" });
        const data = await readJsonSafe(res);

        if (res.ok && data.status === "ok") {
          loader.style.display = "none";
          player.src = data.video_url;
          player.style.display = "block";
          exitBtn.style.display = "inline-flex";
          const dlBtn = document.getElementById("downloadVideoBtn");
          if (dlBtn) {
            dlBtn.href = data.video_url + (data.video_url.includes("?") ? "&" : "?") + "download=1";
            dlBtn.style.display = "inline-flex";
          }
          const playPromise = player.play();
          if (playPromise && typeof playPromise.catch === "function") playPromise.catch(() => {});
          showToast("Рендер готов! Воспроизведение...");
        } else {
          loader.style.display = "none";
          alert(`Ошибка рендера: ${(data && data.detail) || `HTTP ${res.status}`}`);
        }
      } catch (e) {
        loader.style.display = "none";
        alert(`Ошибка связи с сервером: ${e}`);
      }
    }

    function exitVideoPreview() {
      const player = document.getElementById("renderedPlayer");
      player.pause();
      player.style.display = "none";
      document.getElementById("exitVideoBtn").style.display = "none";
      const dlBtn = document.getElementById("downloadVideoBtn");
      if (dlBtn) dlBtn.style.display = "none";
    }

    // --- Settings Saving ---
    async function saveActiveTabSettings() {
      if (activeTab === "studio") {
        await saveConfig();
      } else if (activeTab === "config") {
        await saveEnvAndInstagramConfig();
      } else if (activeTab === "farm") {
        refreshFarmData();
        showToast("Данные очереди обновлены");
      }
    }

    async function saveConfig() {
      try {
        const res = await fetch("/api/config", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(config),
        });
        if (res.ok) {
          showToast("Настройки дизайна сохранены");
        } else {
          const errData = await readJsonSafe(res);
          showToast(`Ошибка сохранения: ${(errData && errData.detail) || res.status}`);
        }
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    async function saveConfigSilently() {
      try {
        const res = await fetch("/api/config", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(config),
        });
        if (!res.ok) {
          console.warn("Silent save failed with status", res.status);
        }
      } catch (e) {}
    }

    async function saveEnvAndInstagramConfig() {
      const newEnv = { ...envVars };
      ["STUDIO_USER", "STUDIO_PASSWORD", "PUBLIC_BASE_URL", "TG_SESSION_STRING",
       "TELEGRAM_API_ID", "TELEGRAM_API_HASH", "BOT_TOKEN", "ADMIN_CHAT_ID",
       "R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET_NAME", "R2_PUBLIC_BASE_URL",
       "GEMINI_API_KEY"].forEach(k => {
        const el = document.getElementById(`env_${k}`);
        if (el) newEnv[k] = el.value.trim();
      });

      // Sync any edited per-account secrets directly from DOM inputs
      const accEntries = Object.entries(config.accounts || {});
      const vkCount = accEntries.filter(([k, a]) => _inferAccountPlatform(k, a) === "vk").length;
      const ytCount = accEntries.filter(([k, a]) => _inferAccountPlatform(k, a) === "youtube").length;
      document.querySelectorAll("#igAccountsContainer [data-env-key]").forEach(el => {
        const k = el.getAttribute("data-env-key");
        if (k) {
          const val = el.value.trim();
          newEnv[k] = val;
          if (!val && vkCount <= 1 && k.startsWith("VK_") && k.endsWith("_ACCESS_TOKEN")) newEnv["VK_ACCESS_TOKEN"] = "";
          if (!val && vkCount <= 1 && k.startsWith("VK_") && k.endsWith("_GROUP_ID")) newEnv["VK_GROUP_ID"] = "";
          if (!val && ytCount <= 1 && k.startsWith("YT_") && k.endsWith("_REFRESH_TOKEN")) newEnv["YT_REFRESH_TOKEN"] = "";
          if (!val && ytCount <= 1 && k.startsWith("YT_") && k.endsWith("_CLIENT_ID")) newEnv["YT_CLIENT_ID"] = "";
          if (!val && ytCount <= 1 && k.startsWith("YT_") && k.endsWith("_CLIENT_SECRET")) newEnv["YT_CLIENT_SECRET"] = "";
        }
      });

      // Save telegram channels, distribution mode and limits
      if (!config.telegram) config.telegram = {};
      const distSel = document.getElementById("cfg_distribution_mode");
      if (distSel) {
        config.distribution_mode = distSel.value;
        config.telegram.distribution_mode = distSel.value;
      }
      const bufInput = document.getElementById("cfg_tg_max_queue_buffer");
      if (bufInput) config.telegram.max_queue_buffer = parseInt(bufInput.value) || 10;
      const minDurInput = document.getElementById("cfg_tg_min_dur");
      if (minDurInput) config.telegram.min_duration = parseInt(minDurInput.value) || 6;
      const maxDurInput = document.getElementById("cfg_tg_max_dur");
      if (maxDurInput) config.telegram.max_duration = parseInt(maxDurInput.value) || 58;

      if (config.telegram.channels) {
        config.telegram.channels = config.telegram.channels.map(c => c.trim()).filter(c => c.length > 0);
      }

      if (!config.ai_reviewer) config.ai_reviewer = {};
      config.ai_reviewer.enabled = document.getElementById("cfg_ai_enabled").checked;

      const defCapsEl = document.getElementById("cfg_default_captions");
      if (defCapsEl) {
        config.default_captions = defCapsEl.value.split('\n').map(s => s.trim()).filter(Boolean);
      }

      try {
        // Save config before env sequentially to keep SQLite accounts_state consistent
        const rCfg = await fetch("/api/config", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(config),
        });
        const rEnv = await fetch("/api/env", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ env: newEnv }),
        });

        if (rEnv.ok && rCfg.ok) {
          envVars = newEnv;
          showToast("Токены и настройки аккаунтов сохранены!");
        } else {
          const eCfg = !rCfg.ok ? await readJsonSafe(rCfg) : null;
          const eEnv = !rEnv.ok ? await readJsonSafe(rEnv) : null;
          const msg = (eCfg && eCfg.detail) || (eEnv && eEnv.detail) || `HTTP ${rCfg.ok ? rEnv.status : rCfg.status}`;
          showToast(`Ошибка сохранения: ${msg}`);
        }
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    function toggleSecret(id) {
      const el = document.getElementById(id);
      if (el) {
        el.type = el.type === "password" ? "text" : "password";
      }
    }

    async function testR2() {
      const msg = document.getElementById("r2StatusMsg");
      msg.style.display = "block";
      msg.style.color = "var(--text-muted)";
      msg.textContent = "Проверка R2...";

      await saveEnvAndInstagramConfig();

      try {
        const res = await fetch("/api/r2/test", { method: "POST" });
        const data = await readJsonSafe(res);
        if (res.ok && data.success) {
          msg.style.color = "var(--success)";
          msg.textContent = `✅ ${data.message}`;
        } else {
          msg.style.color = "var(--danger)";
          msg.textContent = `❌ ${(data && (data.message || data.detail)) || `HTTP ${res.status}`}`;
        }
      } catch (e) {
        msg.style.color = "var(--danger)";
        msg.textContent = `Ошибка: ${e}`;
      }
    }

    // --- Dynamic Telegram Donor Channels UI ---
    function renderTelegramChannelsUI() {
      const container = document.getElementById("tgChannelsContainer");
      if (!container) return;
      container.innerHTML = "";

      const channels = (config.telegram && config.telegram.channels) || [];
      if (channels.length === 0) {
        container.innerHTML = `<div style="font-size: 12px; color: var(--text-muted); padding: 8px 0;">Каналы пока не добавлены. Нажмите «+ Добавить канал».</div>`;
      } else {
        channels.forEach((ch, idx) => {
          const row = document.createElement("div");
          row.style.display = "flex";
          row.style.gap = "8px";
          row.style.alignItems = "center";
          row.innerHTML = `
            <input type="text" class="text-input" style="flex: 1;" value="${escapeHtml(ch)}" placeholder="@channel" onchange="updateTelegramChannel(${idx}, this.value)">
            <button type="button" class="btn-secondary" style="color: var(--danger); padding: 6px 12px;" onclick="removeTelegramChannel(${idx})">✕</button>
          `;
          container.appendChild(row);
        });
      }

      // Populate buffer & duration
      const tg = config.telegram || {};
      const bufEl = document.getElementById("cfg_tg_max_queue_buffer");
      if (bufEl) bufEl.value = tg.max_queue_buffer || 10;
      const minEl = document.getElementById("cfg_tg_min_dur");
      if (minEl) minEl.value = tg.min_duration || 6;
      const maxEl = document.getElementById("cfg_tg_max_dur");
      if (maxEl) maxEl.value = tg.max_duration || 58;
    }

    function addTelegramChannelUI() {
      if (!config.telegram) config.telegram = {};
      if (!config.telegram.channels) config.telegram.channels = [];
      config.telegram.channels.push("");
      renderTelegramChannelsUI();
    }

    function removeTelegramChannel(idx) {
      if (config.telegram && config.telegram.channels) {
        config.telegram.channels.splice(idx, 1);
        renderTelegramChannelsUI();
      }
    }

    function updateTelegramChannel(idx, val) {
      if (config.telegram && config.telegram.channels) {
        config.telegram.channels[idx] = val.trim();
      }
    }

    function _sanitizeEnvAccName(accKey) {
      return String(accKey || "").toUpperCase().replace(/[.-]/g, "_");
    }

    function _inferAccountPlatform(accKey, acc) {
      const explicit = String((acc && acc.platform) || "").trim().toLowerCase();
      if (explicit === "instagram" || explicit === "vk" || explicit === "youtube") return explicit;
      const low = String(accKey || "").toLowerCase();
      if (low.startsWith("vk")) return "vk";
      if (low.startsWith("yt") || low.startsWith("youtube")) return "youtube";
      return "instagram";
    }

    function _syncAccountCardInputsToMemory() {
      const container = document.getElementById("igAccountsContainer");
      if (!container) return;
      container.querySelectorAll("[data-env-key]").forEach(el => {
        const k = el.getAttribute("data-env-key");
        if (k) envVars[k] = el.value.trim();
      });
      container.querySelectorAll(".ig-acc-card").forEach(card => {
        const accKey = card.dataset.accKey;
        if (!accKey || !config || !config.accounts || !config.accounts[accKey]) return;
        const capEl = card.querySelector(".js-defcap-input");
        if (capEl) config.accounts[accKey].default_caption = capEl.value;
        const uidEl = card.querySelector(".js-uid-input");
        if (uidEl) config.accounts[accKey].instagram_account_id = uidEl.value.trim();
        const gidEl = card.querySelector(".js-vk-gid-input");
        if (gidEl) config.accounts[accKey].vk_group_id = gidEl.value.trim();
      });
    }

    // --- Multi-Platform Accounts UI in Config Tab ---
    function renderInstagramAccountsConfig() {
      const container = document.getElementById("igAccountsContainer");
      if (!container) return;
      _syncAccountCardInputsToMemory();
      container.innerHTML = "";

      const accEntries = Object.entries(config.accounts || {});
      const igCount = accEntries.filter(([k, a]) => _inferAccountPlatform(k, a) === "instagram").length;
      const vkCount = accEntries.filter(([k, a]) => _inferAccountPlatform(k, a) === "vk").length;
      const ytCount = accEntries.filter(([k, a]) => _inferAccountPlatform(k, a) === "youtube").length;
      const summaryEl = document.getElementById("platformCountsSummary");
      if (summaryEl) {
        summaryEl.innerHTML = `
          <span class="section-badge" style="padding: 5px 10px;">Всего аккаунтов: <b>${accEntries.length}</b></span>
          <span class="section-badge" style="padding: 5px 10px; background: rgba(10,132,255,0.14); color: var(--accent);">📸 Instagram: <b>${igCount}</b></span>
          <span class="section-badge" style="padding: 5px 10px; background: rgba(0,119,255,0.15); color: #4da3ff;">💙 VK Видео/Клипы: <b>${vkCount}</b></span>
          <span class="section-badge" style="padding: 5px 10px; background: rgba(255,59,48,0.15); color: #ff6961;">▶️ YouTube Shorts: <b>${ytCount}</b></span>
        `;
      }

      accEntries.forEach(([accKey, acc]) => {
        const sanAcc = _sanitizeEnvAccName(accKey);
        const platform = _inferAccountPlatform(accKey, acc);
        const safeAccHtml = escapeHtml(accKey);
        const card = document.createElement("div");
        card.className = "ig-acc-card";
        card.dataset.accKey = accKey;

        if (platform === "vk") {
          const vkTokKey = `VK_${sanAcc}_ACCESS_TOKEN`;
          const vkGidKey = `VK_${sanAcc}_GROUP_ID`;
          const currentVkToken = envVars[vkTokKey] || (vkCount <= 1 ? (envVars["VK_ACCESS_TOKEN"] || "") : "");
          const currentVkGid = acc.vk_group_id || acc.group_id || envVars[vkGidKey] || (vkCount <= 1 ? (envVars["VK_GROUP_ID"] || "") : "");
          const vkMode = (acc.vk_upload_mode || "video").toLowerCase();

          card.innerHTML = `
            <div class="ig-acc-header" style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
              <div style="display: flex; align-items: center; gap: 8px;">
                <span style="font-weight: 700; font-size: 15px;">Профиль: <code>${safeAccHtml}</code></span>
                <span class="section-badge" style="background: rgba(0, 119, 255, 0.18); color: #4da3ff; padding: 2px 8px; border-radius: 6px; font-size: 11px;">VK Видео / Клипы (API v5.199)</span>
              </div>
              <button class="btn-secondary js-del-acc" style="color: var(--danger); font-size: 11px; padding: 4px 8px;">✕ Удалить профиль</button>
            </div>

            <div style="background: rgba(0, 119, 255, 0.08); border: 1px solid rgba(77, 163, 255, 0.25); border-radius: 10px; padding: 10px 12px; margin-bottom: 12px; font-size: 12px; line-height: 1.5;">
              <b>📘 Как получить VK Access Token за 1 минуту:</b><br>
              1) Создайте Standalone/Web приложение в <a href="https://dev.vk.com/" target="_blank" style="color: #4da3ff;">dev.vk.com</a> (или укажите ID вашего VK-приложения ниже) и нажмите «🔑 Получить токен VK».<br>
              2) Разрешите доступ и <b>скопируйте всю строку из адресной строки браузера</b> вида <code>https://oauth.vk.com/blank.html#access_token=...</code>.<br>
              3) Вставьте ссылку целиком в поле «VK Access Token» — чистый токен вырежется автоматически. После этого нажмите «💾 Сохранить».
              <div style="display: flex; gap: 8px; margin-top: 8px; flex-wrap: wrap; align-items: center;">
                <input type="text" id="vk_appid_${safeAccHtml}" class="text-input" style="max-width: 190px; padding: 6px 10px; font-size: 12px;" placeholder="VK App ID (например 51234567)">
                <button type="button" class="btn-secondary js-open-vk-oauth" style="font-size: 12px; padding: 6px 12px;">🔑 Получить токен VK</button>
              </div>
            </div>

            <div class="acc-grid-3" style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 12px; margin-bottom: 12px;">
              <div class="input-group">
                <div class="input-label">Режим VK</div>
                <select class="text-input js-vk-mode-select">
                  <option value="video" ${vkMode === "video" ? "selected" : ""}>VK Видео (video.save)</option>
                  <option value="clips" ${vkMode === "clips" ? "selected" : ""}>VK Клипы (shortVideo)</option>
                </select>
              </div>
              <div class="input-group">
                <div class="input-label">ID сообщества VK (для группы: цифры после club, для стены — пусто)</div>
                <input type="text" id="vk_gid_${safeAccHtml}" class="text-input js-vk-gid-input" data-env-key="${escapeHtml(vkGidKey)}" placeholder="Например: 123456789">
              </div>
              <div class="input-group">
                <div class="input-label">Постов в день (суточная норма)</div>
                <input type="number" class="text-input js-ppd-input" min="1" max="100" value="${acc.posts_per_day || 3}">
              </div>
            </div>

            <div class="input-group" style="margin-bottom: 12px;">
              <div class="input-label">VK Access Token (права: video, offline, wall, groups — можно вставить всю URL-ссылку)</div>
              <div class="text-input-wrap">
                <input type="password" id="vk_token_${safeAccHtml}" class="text-input js-vk-tok-input" data-env-key="${escapeHtml(vkTokKey)}" placeholder="vk1.a... или https://oauth.vk.com/blank.html#access_token=...">
                <button type="button" class="btn-toggle-eye js-eye-btn">👁️</button>
              </div>
            </div>

            <div class="input-group" style="margin-bottom: 12px;">
              <div class="input-label">Базовое описание (подпись по умолчанию для ${safeAccHtml})</div>
              <textarea class="text-input js-defcap-input" rows="2" style="resize: vertical; font-family: inherit;" placeholder="Например: Подписывайся! 🔥"></textarea>
            </div>

            <div style="display: flex; align-items: center; gap: 10px; margin-top: 8px; flex-wrap: wrap;">
              <button type="button" class="btn-secondary js-verify-vk-btn" id="btn_verify_vk_${safeAccHtml}" style="font-weight: 600;">
                <span>🧪 Проверить VK токен</span>
              </button>
              <div id="vk_verify_status_${safeAccHtml}" style="font-size: 12px;"></div>
            </div>
          `;
          const openVkBtn = card.querySelector(".js-open-vk-oauth");
          if (openVkBtn) openVkBtn.onclick = () => openVkAuthWindow(accKey);
          const modeEl = card.querySelector(".js-vk-mode-select");
          modeEl.onchange = () => {
            config.accounts[accKey].platform = "vk";
            config.accounts[accKey].vk_upload_mode = modeEl.value;
            saveConfigSilently();
          };
          const gidEl = card.querySelector(".js-vk-gid-input");
          gidEl.value = currentVkGid;
          gidEl.onchange = () => {
            const cleanGid = gidEl.value.trim().replace(/^club/i, "").replace(/^public/i, "").replace(/^-/, "");
            gidEl.value = cleanGid;
            config.accounts[accKey].platform = "vk";
            config.accounts[accKey].vk_group_id = cleanGid;
            envVars[vkGidKey] = cleanGid;
          };
          const ppdEl = card.querySelector(".js-ppd-input");
          ppdEl.onchange = () => {
            config.accounts[accKey].posts_per_day = parseInt(ppdEl.value) || 3;
            saveConfigSilently();
          };
          const tokEl = card.querySelector(".js-vk-tok-input");
          tokEl.value = currentVkToken;
          const syncVkTokenInput = () => {
            const cleaned = _extractVkTokenValue(tokEl.value);
            if (cleaned !== tokEl.value) tokEl.value = cleaned;
            envVars[vkTokKey] = cleaned;
          };
          tokEl.oninput = syncVkTokenInput;
          tokEl.onchange = syncVkTokenInput;
          card.querySelector(".js-eye-btn").onclick = () => toggleSecret(tokEl.id);
          const capEl = card.querySelector(".js-defcap-input");
          capEl.value = acc.default_caption || "";
          capEl.onchange = () => {
            config.accounts[accKey].default_caption = capEl.value;
          };
          card.querySelector(".js-del-acc").onclick = () => deleteInstagramAccountUI(accKey);
          card.querySelector(".js-verify-vk-btn").onclick = () => verifyVkToken(accKey);
          container.appendChild(card);
          return;
        }

        if (platform === "youtube") {
          const ytCidKey = `YT_${sanAcc}_CLIENT_ID`;
          const ytCsecKey = `YT_${sanAcc}_CLIENT_SECRET`;
          const ytRtokKey = `YT_${sanAcc}_REFRESH_TOKEN`;
          const curCid = envVars[ytCidKey] || (ytCount <= 1 ? (envVars["YT_CLIENT_ID"] || "") : "");
          const curCsec = envVars[ytCsecKey] || (ytCount <= 1 ? (envVars["YT_CLIENT_SECRET"] || "") : "");
          const curRtok = envVars[ytRtokKey] || (ytCount <= 1 ? (envVars["YT_REFRESH_TOKEN"] || "") : "");
          const ytPriv = (acc.yt_privacy || "public").toLowerCase();
          const ytCat = String(acc.yt_category_id || "22");
          const ytKids = Boolean(acc.yt_made_for_kids);
          const ytTags = acc.yt_default_tags || "";
          const ytHours = acc.active_hours || "09:00-23:00";
          const ytJitter = (acc.jitter_minutes !== undefined && acc.jitter_minutes !== null) ? acc.jitter_minutes : 25;
          const isYtReady = Boolean(curCid && curCsec && curRtok);

          const ytRedirectUri = `${window.location.origin}/api/youtube/oauth/callback`;
          card.innerHTML = `
            <div class="ig-acc-header" style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; gap: 8px; flex-wrap: wrap;">
              <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
                <span style="font-weight: 700; font-size: 15px;">Профиль: <code>${safeAccHtml}</code></span>
                <span class="section-badge" style="background: rgba(255, 59, 48, 0.16); color: #ff6961; padding: 2px 8px; border-radius: 6px; font-size: 11px;">YouTube Shorts (Data API v3)</span>
                <span id="yt_ready_pill_${safeAccHtml}" class="section-badge" style="background: ${isYtReady ? "rgba(48, 209, 88, 0.16)" : "rgba(255, 159, 10, 0.16)"}; color: ${isYtReady ? "#30d158" : "#ff9f0a"}; padding: 2px 8px; border-radius: 6px; font-size: 11px;">${isYtReady ? "🟢 OAuth подключён" : "🟡 Нужен вход через Google"}</span>
              </div>
              <button class="btn-secondary js-del-acc" style="color: var(--danger); font-size: 11px; padding: 4px 8px;">✕ Удалить профиль</button>
            </div>

            <details class="yt-guide-details" ${isYtReady ? "" : "open"} style="background: rgba(255, 59, 48, 0.06); border: 1px solid rgba(255, 105, 97, 0.25); border-radius: 10px; padding: 9px 12px; margin-bottom: 12px; font-size: 12px; line-height: 1.55;">
              <summary style="cursor: pointer; font-weight: 600; color: #ff8a84; user-select: none; list-style: none; display: flex; justify-content: space-between; align-items: center;">
                <span>📘 Пошаговая инструкция подключения YouTube Shorts ${isYtReady ? "(подключено — нажмите, чтобы открыть)" : "(нажмите, чтобы скрыть)"}</span>
                <span style="font-size: 11px; opacity: 0.8;">▾ / ▴</span>
              </summary>
              <div style="margin-top: 8px; color: var(--text);">
                <b>1) Включите API:</b> в <a href="https://console.cloud.google.com/apis/library/youtube.googleapis.com" target="_blank" style="color: #ff6961;">Google Cloud Console</a> выберите проект и нажмите <b>Enable</b> на <b>YouTube Data API v3</b>.<br>
                <b>2) Добавьте свой email в тестировщики:</b> откройте слева <b>Google Auth Platform → Audience</b> <i>(или <b>APIs &amp; Services → OAuth consent screen</b>)</i> → в блоке <b>Test users</b> нажмите <b>+ ADD USERS</b>, укажите Google email от вашего YouTube-канала и нажмите <b>Save</b>. <i>(Без этого будет <code>Ошибка 403: access_denied</code>.)</i><br>
                <b>3) Создайте именно Web-клиент:</b> перейдите в <b>Clients</b> <i>(или <b>Credentials</b>)</i> → <b>+ Create client / OAuth client ID</b> → тип <b>Web application</b>.<br>
                <span style="color: #ffb347;">⚠️ Не создавайте <code>API key (AIzaSy...)</code> и не выбирайте <code>Desktop app</code> — ключ не загружает видео, а у Desktop нет поля Redirect URI (<code>Ошибка 400: redirect_uri_mismatch</code>).</span><br>
                <b>4) Укажите Authorized redirect URI:</b> в настройках Web-клиента нажмите <b>+ ADD URI</b>, вставьте ссылку ниже без пробелов и нажмите <b>Create / Save</b> <i>(применяется за 1–5 минут)</i>:
                <div style="display: flex; gap: 6px; margin: 6px 0; align-items: center;">
                  <input type="text" readonly class="text-input js-yt-redir-copy" style="font-size: 11px; padding: 5px 8px; font-family: monospace;" value="${escapeHtml(ytRedirectUri)}">
                  <button type="button" class="btn-secondary js-copy-redir" style="font-size: 11px; padding: 5px 10px;">📋 Копировать</button>
                </div>
                <b>5) Подключите сайт к каналу:</b> вставьте <b>Client ID</b> и <b>Client Secret</b> ниже и нажмите <b>«🔑 Войти через Google и получить токен»</b>.<br>
                <b>6) Подтвердите доступ:</b> если Google покажет <i>«Этому приложению не следует доверять»</i>, нажмите <b>Дополнительно → Перейти на страницу … (небезопасно)</b>, отметьте права YouTube и нажмите <b>Продолжить</b>. Токен сохранится автоматически!
              </div>
            </details>

            <div class="acc-grid-3" style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 12px; margin-bottom: 12px;">
              <div class="input-group">
                <div class="input-label">Видимость Shorts</div>
                <select class="text-input js-yt-priv-select">
                  <option value="public" ${ytPriv === "public" ? "selected" : ""}>public (Открытый всем)</option>
                  <option value="unlisted" ${ytPriv === "unlisted" ? "selected" : ""}>unlisted (Доступ по ссылке)</option>
                  <option value="private" ${ytPriv === "private" ? "selected" : ""}>private (Приватный)</option>
                </select>
              </div>
              <div class="input-group">
                <div class="input-label">Категория YouTube</div>
                <select class="text-input js-yt-cat-select">
                  <option value="22" ${ytCat === "22" ? "selected" : ""}>Люди и блоги (22)</option>
                  <option value="24" ${ytCat === "24" ? "selected" : ""}>Развлечения (24)</option>
                  <option value="23" ${ytCat === "23" ? "selected" : ""}>Юмор / Комедия (23)</option>
                  <option value="20" ${ytCat === "20" ? "selected" : ""}>Игры (20)</option>
                  <option value="27" ${ytCat === "27" ? "selected" : ""}>Образование (27)</option>
                  <option value="26" ${ytCat === "26" ? "selected" : ""}>Хобби и стиль (26)</option>
                  <option value="28" ${ytCat === "28" ? "selected" : ""}>Наука и техника (28)</option>
                  <option value="10" ${ytCat === "10" ? "selected" : ""}>Музыка (10)</option>
                  <option value="17" ${ytCat === "17" ? "selected" : ""}>Спорт (17)</option>
                  <option value="1" ${ytCat === "1" ? "selected" : ""}>Фильмы и анимация (1)</option>
                </select>
              </div>
              <div class="input-group">
                <div class="input-label">Аудитория (Made for Kids)</div>
                <select class="text-input js-yt-kids-select">
                  <option value="false" ${!ytKids ? "selected" : ""}>Нет, не для детей (обычно)</option>
                  <option value="true" ${ytKids ? "selected" : ""}>Да, видео для детей</option>
                </select>
              </div>
            </div>

            <div class="acc-grid-3" style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 12px; margin-bottom: 12px;">
              <div class="input-group">
                <div class="input-label">Постов в день (суточная норма)</div>
                <input type="number" class="text-input js-ppd-input" min="1" max="100" value="${acc.posts_per_day || 3}">
              </div>
              <div class="input-group">
                <div class="input-label">Часы публикаций (МСК)</div>
                <input type="text" class="text-input js-hours-input" value="${escapeHtml(ytHours)}" placeholder="09:00-23:00">
              </div>
              <div class="input-group">
                <div class="input-label">Способ подачи (анти-бан)</div>
                <select class="text-input js-delivery-select">
                  <option value="api" ${(acc.delivery_mode || "api") === "api" ? "selected" : ""}>🤖 Авто (YouTube Data API)</option>
                  <option value="manual_tg" ${acc.delivery_mode === "manual_tg" ? "selected" : ""}>📱 Вручную в ТГ (с телефона)</option>
                </select>
              </div>
            </div>
            <div class="input-group" style="margin-bottom: 12px; max-width: 240px;">
              <div class="input-label">Разброс интервала (± мин)</div>
              <input type="number" class="text-input js-jitter-input" min="0" max="180" value="${ytJitter}">
            </div>

            <div class="acc-grid-2" style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 12px;">
              <div class="input-group">
                <div class="input-label">OAuth2 Client ID (Web application)</div>
                <input type="text" id="yt_cid_${safeAccHtml}" class="text-input js-yt-cid-input" data-env-key="${escapeHtml(ytCidKey)}" placeholder="123456-abc.apps.googleusercontent.com">
              </div>
              <div class="input-group">
                <div class="input-label">OAuth2 Client Secret</div>
                <div class="text-input-wrap">
                  <input type="password" id="yt_csec_${safeAccHtml}" class="text-input js-yt-csec-input" data-env-key="${escapeHtml(ytCsecKey)}" placeholder="GOCSPX-...">
                  <button type="button" class="btn-toggle-eye js-yt-csec-eye">👁️</button>
                </div>
              </div>
            </div>

            <div class="input-group" style="margin-bottom: 12px;">
              <div class="input-label">OAuth2 Refresh Token (заполняется автоматически после входа через Google)</div>
              <div class="text-input-wrap">
                <input type="password" id="yt_rtok_${safeAccHtml}" class="text-input js-yt-rtok-input" data-env-key="${escapeHtml(ytRtokKey)}" placeholder="1//0g...">
                <button type="button" class="btn-toggle-eye js-yt-rtok-eye">👁️</button>
              </div>
            </div>

            <div class="acc-grid-2" style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 12px;">
              <div class="input-group">
                <div class="input-label">Базовое описание (1-я строка — заголовок до 100 симв., #Shorts добавится сам)</div>
                <textarea class="text-input js-defcap-input" rows="2" style="resize: vertical; font-family: inherit;" placeholder="Заголовок ролика 🔥"></textarea>
              </div>
              <div class="input-group">
                <div class="input-label">Теги по умолчанию (через запятую, опционально)</div>
                <textarea class="text-input js-yt-tags-input" rows="2" style="resize: vertical; font-family: inherit;" placeholder="юмор, тренды, моменты">${escapeHtml(ytTags)}</textarea>
              </div>
            </div>

            <div style="display: flex; align-items: center; gap: 10px; margin-top: 8px; flex-wrap: wrap;">
              <button type="button" class="btn-primary js-yt-oauth-btn" id="btn_oauth_yt_${safeAccHtml}" style="padding: 8px 14px; font-size: 12px;">
                <span>${isYtReady ? "🔄 Переподключить Google" : "🔑 Войти через Google и получить токен"}</span>
              </button>
              <button type="button" class="btn-secondary js-verify-yt-btn" id="btn_verify_yt_${safeAccHtml}" style="font-weight: 600;">
                <span>🧪 Проверить YouTube OAuth</span>
              </button>
              <button type="button" class="btn-secondary js-yt-open-studio" style="font-size: 12px;">
                <span>🎨 Настроить фон и кружок 9:16</span>
              </button>
              <div id="yt_verify_status_${safeAccHtml}" style="font-size: 12px;"></div>
            </div>
            <div style="font-size: 11px; color: var(--text-muted); margin-top: 9px; line-height: 1.45;">
              💡 <b>Что дальше:</b> перешлите кружок/видео Telegram-боту (или включите <b>Автосбор + Автопилот</b>) — видео отрендерится с фонами профиля <code>${safeAccHtml}</code> и выйдет в YouTube Shorts по расписанию (<code>${escapeHtml(ytHours)} МСК</code>). Если у вас несколько площадок (IG + YT), выберите выше <b>Режим распределения → 🌐 Кросспост</b>, чтобы каждый кружок попадал на обе площадки.
            </div>
          `;
          card.querySelector(".js-copy-redir").onclick = () => copyRedirectUri(card.querySelector(".js-yt-redir-copy").value);
          card.querySelector(".js-yt-oauth-btn").onclick = () => startYoutubeOAuth(accKey);
          card.querySelector(".js-yt-open-studio").onclick = () => openVisualEditorForAccount(accKey);
          const privEl = card.querySelector(".js-yt-priv-select");
          privEl.onchange = () => {
            config.accounts[accKey].platform = "youtube";
            config.accounts[accKey].yt_privacy = privEl.value;
            saveConfigSilently();
          };
          const ytDelivEl = card.querySelector(".js-delivery-select");
          if (ytDelivEl) {
            ytDelivEl.onchange = () => {
              config.accounts[accKey].platform = "youtube";
              config.accounts[accKey].delivery_mode = ytDelivEl.value;
              saveConfigSilently();
            };
          }
          const catEl = card.querySelector(".js-yt-cat-select");
          catEl.onchange = () => {
            config.accounts[accKey].platform = "youtube";
            config.accounts[accKey].yt_category_id = catEl.value;
            saveConfigSilently();
          };
          const kidsEl = card.querySelector(".js-yt-kids-select");
          kidsEl.onchange = () => {
            config.accounts[accKey].platform = "youtube";
            config.accounts[accKey].yt_made_for_kids = (kidsEl.value === "true");
            saveConfigSilently();
          };
          const ppdEl = card.querySelector(".js-ppd-input");
          ppdEl.onchange = () => {
            config.accounts[accKey].posts_per_day = parseInt(ppdEl.value) || 3;
            saveConfigSilently();
          };
          const hrsEl = card.querySelector(".js-hours-input");
          hrsEl.onchange = () => {
            config.accounts[accKey].active_hours = hrsEl.value.trim() || "09:00-23:00";
            saveConfigSilently();
          };
          const jitEl = card.querySelector(".js-jitter-input");
          jitEl.onchange = () => {
            const jVal = parseInt(jitEl.value);
            config.accounts[accKey].jitter_minutes = Number.isNaN(jVal) ? 25 : Math.max(0, Math.min(180, jVal));
            saveConfigSilently();
          };
          const cidEl = card.querySelector(".js-yt-cid-input");
          cidEl.value = curCid;
          cidEl.onchange = () => { envVars[ytCidKey] = cidEl.value.trim(); };
          const csecEl = card.querySelector(".js-yt-csec-input");
          csecEl.value = curCsec;
          csecEl.onchange = () => { envVars[ytCsecKey] = csecEl.value.trim(); };
          const rtokEl = card.querySelector(".js-yt-rtok-input");
          rtokEl.value = curRtok;
          rtokEl.onchange = () => { envVars[ytRtokKey] = rtokEl.value.trim(); };
          card.querySelector(".js-yt-csec-eye").onclick = () => toggleSecret(csecEl.id);
          card.querySelector(".js-yt-rtok-eye").onclick = () => toggleSecret(rtokEl.id);
          const capEl = card.querySelector(".js-defcap-input");
          capEl.value = acc.default_caption || "";
          capEl.onchange = () => { config.accounts[accKey].default_caption = capEl.value; saveConfigSilently(); };
          const tagsEl = card.querySelector(".js-yt-tags-input");
          tagsEl.onchange = () => { config.accounts[accKey].yt_default_tags = tagsEl.value.trim(); saveConfigSilently(); };
          card.querySelector(".js-del-acc").onclick = () => deleteInstagramAccountUI(accKey);
          card.querySelector(".js-verify-yt-btn").onclick = () => verifyYoutubeToken(accKey);
          container.appendChild(card);
          return;
        }

        // Default: Instagram Reels
        const tokenKey = 'IG_' + sanAcc + '_ACCESS_TOKEN';
        const uidKey = 'IG_' + sanAcc + '_USER_ID';
        const currentToken = envVars[tokenKey] || envVars['IG_' + accKey.toUpperCase() + '_ACCESS_TOKEN'] || '';
        const currentUid = acc.instagram_account_id || acc.ig_user_id || envVars[uidKey] || envVars['IG_' + accKey.toUpperCase() + '_USER_ID'] || '';
        const igMode = (acc.ig_reel_mode || "regular").toLowerCase();
        const igDelivery = (acc.delivery_mode || "api").toLowerCase();
        const igTrialFallback = acc.trial_fallback_to_feed !== false;
        card.innerHTML = `
          <div class="ig-acc-header" style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
            <div style="display: flex; align-items: center; gap: 8px;">
              <span style="font-weight: 700; font-size: 15px;">Профиль: <code>${safeAccHtml}</code></span>
              <span class="section-badge" style="background: rgba(10, 132, 255, 0.15); color: var(--accent); padding: 2px 8px; border-radius: 6px; font-size: 11px;">Instagram Graph API v24.0</span>
            </div>
            <button class="btn-secondary js-del-acc" style="color: var(--danger); font-size: 11px; padding: 4px 8px;">✕ Удалить профиль</button>
          </div>

          <div class="acc-grid-3" style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 12px; margin-bottom: 12px;">
            <div class="input-group">
              <div class="input-label">Instagram User ID (числовой)</div>
              <input type="text" id="ig_userid_${safeAccHtml}" class="text-input js-uid-input" data-env-key="${escapeHtml(uidKey)}" placeholder="Заполнится автоматически при проверке">
            </div>
            <div class="input-group">
              <div class="input-label">Режим Reels (Пробный / Обычный)</div>
              <select class="text-input js-ig-mode-select">
                <option value="regular" ${igMode === "regular" ? "selected" : ""}>Обычный Reel (сразу всем)</option>
                <option value="trial_auto" ${igMode === "trial_auto" ? "selected" : ""}>🧪 Пробный → Автовыход (SS_PERFORMANCE)</option>
                <option value="trial_manual" ${igMode === "trial_manual" ? "selected" : ""}>🧪 Пробный (MANUAL — только новым)</option>
              </select>
            </div>
            <div class="input-group">
              <div class="input-label">Способ подачи (анти-бан)</div>
              <select class="text-input js-delivery-select">
                <option value="api" ${igDelivery === "api" ? "selected" : ""}>🤖 Авто (Meta Graph API)</option>
                <option value="manual_tg" ${igDelivery === "manual_tg" ? "selected" : ""}>📱 Вручную в ТГ (с телефона)</option>
              </select>
            </div>
          </div>

          <div class="acc-grid-2" style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 12px;">
            <div class="input-group">
              <div class="input-label">Постов в день (суточная норма)</div>
              <input type="number" class="text-input js-ppd-input" min="1" max="100" value="${acc.posts_per_day || 3}">
            </div>
            <div class="input-group">
              <div class="input-label">При отказе Trial у Meta</div>
              <select class="text-input js-trial-fb-select">
                <option value="true" ${igTrialFallback ? "selected" : ""}>Автовыкладка как обычный Reel</option>
                <option value="false" ${!igTrialFallback ? "selected" : ""}>Строго только Trial (пауза при отказе)</option>
              </select>
            </div>
          </div>

          <div class="input-group" style="margin-bottom: 12px;">
            <div class="input-label">Long-lived Access Token (Meta Graph API)</div>
            <div class="text-input-wrap">
              <input type="password" id="ig_token_${safeAccHtml}" class="text-input js-tok-input" data-env-key="${escapeHtml(tokenKey)}" placeholder="EAAB...">
              <button type="button" class="btn-toggle-eye js-eye-btn">👁️</button>
            </div>
          </div>

          <div class="input-group" style="margin-bottom: 12px;">
            <div class="input-label">Базовое описание (подпись к Reels по умолчанию для ${safeAccHtml})</div>
            <textarea class="text-input js-defcap-input" rows="2" style="resize: vertical; font-family: inherit;" placeholder="Например: Подписывайся на @${safeAccHtml}! 🔥 Ставь лайк и сохраняй 📌"></textarea>
          </div>

          <div style="display: flex; align-items: center; gap: 10px; margin-top: 8px; flex-wrap: wrap;">
            <button type="button" class="btn-secondary js-verify-btn" id="btn_verify_${safeAccHtml}" style="font-weight: 600;">
              <span>🧪 Проверить токен</span>
            </button>
            <div id="ig_verify_status_${safeAccHtml}" style="font-size: 12px;"></div>
          </div>
          <div style="font-size: 11px; color: var(--text-muted); margin-top: 8px; line-height: 1.4;">
            💡 <b>Пробный режим (Trial Reels):</b> сначала показывает ролик только не-подписчикам. Если аккаунт ещё без Trial у Meta, система автоматически выложит ролик как обычный Reel без ошибки.
          </div>
        `;
        const igModeEl = card.querySelector(".js-ig-mode-select");
        if (igModeEl) {
          igModeEl.onchange = () => {
            config.accounts[accKey].ig_reel_mode = igModeEl.value;
            saveConfigSilently();
          };
        }
        const igDelivEl = card.querySelector(".js-delivery-select");
        if (igDelivEl) {
          igDelivEl.onchange = () => {
            config.accounts[accKey].delivery_mode = igDelivEl.value;
            saveConfigSilently();
          };
        }
        const igTrialFbEl = card.querySelector(".js-trial-fb-select");
        if (igTrialFbEl) {
          igTrialFbEl.onchange = () => {
            config.accounts[accKey].trial_fallback_to_feed = igTrialFbEl.value === "true";
            saveConfigSilently();
          };
        }
        const uidEl = card.querySelector(".js-uid-input");
        uidEl.value = currentUid;
        uidEl.onchange = () => {
          config.accounts[accKey].instagram_account_id = uidEl.value.trim();
          envVars[uidKey] = uidEl.value.trim();
        };
        const ppdEl = card.querySelector(".js-ppd-input");
        ppdEl.onchange = () => {
          config.accounts[accKey].posts_per_day = parseInt(ppdEl.value) || 3;
          saveConfigSilently();
        };
        const tokEl = card.querySelector(".js-tok-input");
        tokEl.value = currentToken;
        tokEl.onchange = () => {
          envVars[tokenKey] = tokEl.value.trim();
        };
        card.querySelector(".js-eye-btn").onclick = () => toggleSecret(tokEl.id);
        const capEl = card.querySelector(".js-defcap-input");
        capEl.value = acc.default_caption || "";
        capEl.onchange = () => {
          config.accounts[accKey].default_caption = capEl.value;
        };
        card.querySelector(".js-del-acc").onclick = () => deleteInstagramAccountUI(accKey);
        card.querySelector(".js-verify-btn").onclick = () => verifyInstagramToken(accKey);
        container.appendChild(card);
      });
    }

    function _extractVkTokenValue(raw) {
      const val = String(raw || "").trim();
      const m = val.match(/access_token=([^&\s#]+)/);
      return m ? m[1].trim() : val;
    }

    function openVkAuthWindow(accKey) {
      const appInput = document.getElementById(`vk_appid_${accKey}`);
      const appId = (appInput && appInput.value.trim()) || "";
      if (!appId || !/^\d+$/.test(appId)) {
        showToast("⚠️ Введите числовой VK App ID (из dev.vk.com)");
        if (appInput) appInput.focus();
        return;
      }
      const url = `https://oauth.vk.com/authorize?client_id=${encodeURIComponent(appId)}&scope=video,offline,wall,groups&redirect_uri=${encodeURIComponent("https://oauth.vk.com/blank.html")}&display=page&response_type=token&v=5.199`;
      window.open(url, "_blank", "noopener");
      showToast("Разрешите доступ в VK и вставьте адресную строку целиком в поле токена");
    }

    async function copyRedirectUri(text) {
      try {
        await navigator.clipboard.writeText(text);
        showToast("Redirect URI скопирован!");
      } catch (_) {
        showToast("Скопируйте Redirect URI вручную из поля");
      }
    }

    async function startYoutubeOAuth(accKey) {
      const sanAcc = _sanitizeEnvAccName(accKey);
      const cidEl = document.getElementById(`yt_cid_${accKey}`);
      const csecEl = document.getElementById(`yt_csec_${accKey}`);
      const statusEl = document.getElementById(`yt_verify_status_${accKey}`);
      const clientId = cidEl ? cidEl.value.trim() : (envVars[`YT_${sanAcc}_CLIENT_ID`] || "");
      const clientSecret = csecEl ? csecEl.value.trim() : (envVars[`YT_${sanAcc}_CLIENT_SECRET`] || "");
      if (!clientId || !clientSecret) {
        if (statusEl) statusEl.innerHTML = `<span style="color: var(--danger);">⚠️ Сначала заполните Client ID и Client Secret!</span>`;
        showToast("Заполните Client ID и Client Secret");
        return;
      }
      envVars[`YT_${sanAcc}_CLIENT_ID`] = clientId;
      envVars[`YT_${sanAcc}_CLIENT_SECRET`] = clientSecret;
      try {
        const res = await fetch("/api/youtube/oauth/start", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            account: accKey,
            client_id: clientId,
            client_secret: clientSecret,
            origin: window.location.origin,
          }),
        });
        const data = await readJsonSafe(res);
        if (res.ok && data.status === "ok" && data.auth_url) {
          window.location.href = data.auth_url;
        } else {
          if (statusEl) statusEl.innerHTML = `<span style="color: var(--danger);">❌ ${escapeHtml((data && (data.message || data.detail)) || `HTTP ${res.status}`)}</span>`;
        }
      } catch (e) {
        if (statusEl) statusEl.innerHTML = `<span style="color: var(--danger);">❌ Ошибка сети: ${escapeHtml(e)}</span>`;
      }
    }

    async function verifyVkToken(accKey) {
      const sanAcc = _sanitizeEnvAccName(accKey);
      const statusEl = document.getElementById(`vk_verify_status_${accKey}`);
      const btn = document.getElementById(`btn_verify_vk_${accKey}`);
      const tokenEl = document.getElementById(`vk_token_${accKey}`);
      const gidEl = document.getElementById(`vk_gid_${accKey}`);
      const tokenVal = tokenEl ? tokenEl.value.trim() : (envVars[`VK_${sanAcc}_ACCESS_TOKEN`] || envVars["VK_ACCESS_TOKEN"] || "");
      const gidVal = gidEl ? gidEl.value.trim() : (envVars[`VK_${sanAcc}_GROUP_ID`] || envVars["VK_GROUP_ID"] || "");
      if (!tokenVal) {
        if (statusEl) statusEl.innerHTML = `<span style="color: var(--danger);">⚠️ Введите VK Access Token!</span>`;
        return;
      }
      if (statusEl) statusEl.innerHTML = `<span style="color: var(--text-muted);">⏳ Проверка токена в VK API...</span>`;
      if (btn) btn.disabled = true;
      try {
        const resp = await fetch("/api/vk/verify-token", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ account: accKey, token: tokenVal, group_id: gidVal }),
        });
        const res = await readJsonSafe(resp);
        if (resp.ok && res.status === "ok") {
          statusEl.innerHTML = `<span style="color: var(--success); font-weight: 600;">✅ ${escapeHtml(res.message)}</span>`;
          showToast(`VK токен ${accKey} подтверждён`);
        } else {
          statusEl.innerHTML = `<span style="color: var(--danger); font-weight: 500;">❌ ${escapeHtml((res && (res.message || res.detail)) || `HTTP ${resp.status}`)}</span>`;
        }
      } catch (e) {
        if (statusEl) statusEl.innerHTML = `<span style="color: var(--danger);">❌ Ошибка сети: ${escapeHtml(e)}</span>`;
      } finally {
        if (btn) btn.disabled = false;
      }
    }

    function openVisualEditorForAccount(accKey) {
      if (config.accounts && config.accounts[accKey]) {
        currentAccount = accKey;
        renderAccountTabs();
        loadAccount(accKey);
        loadBackgrounds();
      }
      const studioTabBtn = document.querySelector('.nav-tab[data-tab="studio"]');
      switchMainTab("studio", studioTabBtn);
      showToast(`Редактор 9:16 открыт для профиля ${accKey}`);
    }

    async function verifyYoutubeToken(accKey) {
      const sanAcc = _sanitizeEnvAccName(accKey);
      const statusEl = document.getElementById(`yt_verify_status_${accKey}`);
      const pillEl = document.getElementById(`yt_ready_pill_${accKey}`);
      const btn = document.getElementById(`btn_verify_yt_${accKey}`);
      const cidEl = document.getElementById(`yt_cid_${accKey}`);
      const csecEl = document.getElementById(`yt_csec_${accKey}`);
      const rtokEl = document.getElementById(`yt_rtok_${accKey}`);
      const clientId = cidEl ? cidEl.value.trim() : (envVars[`YT_${sanAcc}_CLIENT_ID`] || envVars["YT_CLIENT_ID"] || "");
      const clientSecret = csecEl ? csecEl.value.trim() : (envVars[`YT_${sanAcc}_CLIENT_SECRET`] || envVars["YT_CLIENT_SECRET"] || "");
      const refreshToken = rtokEl ? rtokEl.value.trim() : (envVars[`YT_${sanAcc}_REFRESH_TOKEN`] || envVars["YT_REFRESH_TOKEN"] || "");
      if (!clientId || !clientSecret || !refreshToken) {
        if (statusEl) statusEl.innerHTML = `<span style="color: var(--danger);">⚠️ Заполните Client ID, Client Secret и Refresh Token!</span>`;
        return;
      }
      if (statusEl) statusEl.innerHTML = `<span style="color: var(--text-muted);">⏳ Проверка OAuth2 в YouTube Data API v3...</span>`;
      if (btn) btn.disabled = true;
      try {
        const resp = await fetch("/api/youtube/verify-token", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ account: accKey, client_id: clientId, client_secret: clientSecret, refresh_token: refreshToken }),
        });
        const res = await readJsonSafe(resp);
        if (resp.ok && res.status === "ok") {
          const chLink = res.channel_id
            ? ` <a href="https://studio.youtube.com/channel/${encodeURIComponent(res.channel_id)}" target="_blank" style="color: #4da3ff; text-decoration: underline;">YouTube Studio ↗</a>`
            : "";
          statusEl.innerHTML = `<span style="color: var(--success); font-weight: 600;">✅ ${escapeHtml(res.message)}</span>${chLink}`;
          if (pillEl) {
            pillEl.style.background = "rgba(48, 209, 88, 0.16)";
            pillEl.style.color = "#30d158";
            pillEl.textContent = `🟢 Канал: ${res.channel_title || accKey}`;
          }
          showToast(`YouTube канал ${res.channel_title || accKey} подтверждён`);
        } else {
          statusEl.innerHTML = `<span style="color: var(--danger); font-weight: 500;">❌ ${escapeHtml((res && (res.message || res.detail)) || `HTTP ${resp.status}`)}</span>`;
        }
      } catch (e) {
        if (statusEl) statusEl.innerHTML = `<span style="color: var(--danger);">❌ Ошибка сети: ${escapeHtml(e)}</span>`;
      } finally {
        if (btn) btn.disabled = false;
      }
    }

    async function verifyInstagramToken(accKey) {
      const sanAcc = _sanitizeEnvAccName(accKey);
      const statusEl = document.getElementById(`ig_verify_status_${accKey}`);
      const btn = document.getElementById(`btn_verify_${accKey}`);
      const tokenInput = document.getElementById(`ig_token_${accKey}`);
      const uidInput = document.getElementById(`ig_userid_${accKey}`);
      const tokenVal = tokenInput ? tokenInput.value.trim() : (envVars['IG_' + sanAcc + '_ACCESS_TOKEN'] || envVars['IG_' + accKey.toUpperCase() + '_ACCESS_TOKEN'] || '');
      const uidVal = uidInput ? uidInput.value.trim() : (envVars['IG_' + sanAcc + '_USER_ID'] || envVars['IG_' + accKey.toUpperCase() + '_USER_ID'] || '');

      if (!tokenVal) {
        statusEl.innerHTML = `<span style="color: var(--danger);">⚠️ Введите токен перед проверкой!</span>`;
        return;
      }

      statusEl.innerHTML = `<span style="color: var(--text-muted);">⏳ Проверка токена в Meta Graph API...</span>`;
      btn.disabled = true;

      try {
        const resp = await fetch("/api/instagram/verify-token", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ account: accKey, token: tokenVal, ig_user_id: uidVal }),
        });
        const res = await readJsonSafe(resp);

        if (resp.ok && res.status === "ok") {
          let warnHtml = res.warning ? `<div style="color: var(--warning); margin-top: 3px;">⚠️ ${escapeHtml(res.warning)}</div>` : '';
          const daysText = (typeof res.days_left === 'number') ? `⏳ До автообновления: <b>${res.days_left} дн.</b>` : `⏳ Срок действия: <b>${escapeHtml(res.days_left)}</b>`;
          statusEl.innerHTML = `
            <div style="color: var(--success); font-weight: 600;">✅ ${escapeHtml(res.message)}</div>
            <div style="color: var(--text-muted); font-size: 11px;">${daysText}</div>
            ${warnHtml}
          `;

          // Auto-fill user ID
          if (res.ig_user_id) {
            if (uidInput) {
              uidInput.value = res.ig_user_id;
            }
            if (config.accounts && config.accounts[accKey]) {
              config.accounts[accKey].instagram_account_id = res.ig_user_id;
            }
            envVars['IG_' + sanAcc + '_USER_ID'] = res.ig_user_id;
            saveConfigSilently();
          }
          showToast(`Токен ${accKey} подтверждён: @${res.username}`);
        } else {
          statusEl.innerHTML = `<span style="color: var(--danger); font-weight: 500;">❌ ${escapeHtml((res && (res.message || res.detail)) || `HTTP ${resp.status}`)}</span>`;
        }
      } catch (e) {
        statusEl.innerHTML = `<span style="color: var(--danger);">❌ Ошибка сети: ${escapeHtml(e)}</span>`;
      } finally {
        btn.disabled = false;
      }
    }

    function addInstagramAccountUI(platform = "instagram") {
      const plat = String(platform || "instagram").toLowerCase();
      const prefix = plat === "vk" ? "vk" : (plat === "youtube" ? "yt" : "acc");
      const accs = config.accounts || {};
      let n = (plat === "vk" || plat === "youtube") ? 1 : (Object.keys(accs).length + 1);
      let suggestion = `${prefix}${n}`;
      while (accs[suggestion]) { n += 1; suggestion = `${prefix}${n}`; }
      const rawName = prompt(`Имя нового профиля (${plat.toUpperCase()}):`, suggestion);
      if (!rawName) return;
      const name = rawName.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
      if (!name) {
        alert("Допустимы только латинские буквы, цифры, _ и -");
        return;
      }
      if (!config.accounts) config.accounts = {};
      if (config.accounts[name]) {
        alert("Такой аккаунт уже есть!");
        return;
      }
      const newAcc = {
        name: name,
        platform: plat,
        posts_per_day: 3,
        active_hours: "09:00-23:00",
        jitter_minutes: 25,
        bg_dir: `assets/backgrounds/${name}`,
      };
      if (plat === "vk") {
        newAcc.vk_upload_mode = "video";
      } else if (plat === "youtube") {
        newAcc.yt_privacy = "public";
        newAcc.yt_category_id = "22";
        newAcc.yt_made_for_kids = false;
        newAcc.yt_default_tags = "";
      }
      config.accounts[name] = newAcc;
      renderInstagramAccountsConfig();
      renderAccountTabs();
      showToast(`Аккаунт ${name} (${plat.toUpperCase()}) добавлен — заполните ключ ниже и нажмите Сохранить`);
      saveConfigSilently();
    }

    async function deleteInstagramAccountUI(accKey) {
      if (!confirm(`Удалить профиль ${accKey}?`)) return;
      try {
        const res = await fetch(`/api/accounts/${encodeURIComponent(accKey)}`, { method: "DELETE" });
        if (!res.ok) {
          const errData = await readJsonSafe(res);
          showToast(`Ошибка удаления: ${(errData && errData.detail) || res.status}`);
          return;
        }
        delete config.accounts[accKey];
        if (currentAccount === accKey) {
          currentAccount = Object.keys(config.accounts)[0] || "";
        }
        renderInstagramAccountsConfig();
        renderAccountTabs();
        if (currentAccount) {
          loadAccount(currentAccount);
          loadBackgrounds();
        }
        showToast(`Аккаунт ${accKey} удалён и синхронизирован`);
      } catch (e) {
        showToast(`Ошибка удаления: ${e}`);
      }
    }

    // --- Actions for Farm tab: Collector & Cleanup ---
    async function triggerCollectorRun() {
      showToast("Запущен сбор кружков из Telegram...");
      try {
        const resp = await fetch("/api/collector/run", { method: "POST" });
        const res = await readJsonSafe(resp);
        if (!resp.ok) {
          showToast(`Ошибка сбора: ${(res && res.detail) || resp.status}`);
          return;
        }
        showToast(`Сбор завершён: получено ${res.collected || 0} новых кружков`);
        await refreshFarmData();
      } catch (e) {
        showToast(`Ошибка сбора: ${e}`);
      }
    }

    async function triggerCleanupTempFiles() {
      if (!confirm("Очистить старые тестовые превью, временные кэши и отклоненные/ошибочные файлы?")) return;
      try {
        const resp = await fetch("/api/cleanup-temp-files", { method: "POST" });
        const res = await readJsonSafe(resp);
        if (!resp.ok) {
          showToast(`Ошибка очистки: ${(res && res.detail) || resp.status}`);
          return;
        }
        showToast(`Очищено: ${res.cleaned_count || 0} файлов (освобождено ${res.freed_mb || 0} МБ)`);
        await refreshFarmData();
      } catch (e) {
        showToast(`Ошибка очистки: ${e}`);
      }
    }
    async function refreshFarmData() {
      try {
        const [rStats, rQueue, rLogs, rAuto] = await Promise.all([
          fetch("/api/stats"),
          fetch("/api/queue?limit=20"),
          fetch("/api/logs?lines=35"),
          fetch("/api/autopilot"),
        ]);

        const stats = rStats.ok ? await readJsonSafe(rStats) : {};
        const queue = rQueue.ok ? await readJsonSafe(rQueue) : {};
        const logs = rLogs.ok ? await readJsonSafe(rLogs) : {};
        if (rAuto.ok) {
          const apData = await readJsonSafe(rAuto);
          const apEl = document.getElementById("autopilotToggle");
          if (apEl && typeof apData.autopilot === "boolean") apEl.checked = apData.autopilot;
          const colEl = document.getElementById("channelCollectToggle");
          if (colEl && typeof apData.channel_collection_enabled === "boolean") {
            colEl.checked = apData.channel_collection_enabled;
          }
        }

        // Update counts
        document.getElementById("cnt_new").textContent = stats.NEW || 0;
        document.getElementById("cnt_review").textContent = stats.NEEDS_REVIEW || 0;
        document.getElementById("cnt_approved").textContent = stats.APPROVED || 0;
        document.getElementById("cnt_posted").textContent = stats.POSTED || 0;
        document.getElementById("cnt_failed").textContent = stats.FAILED || 0;

        // Update Volume storage stats
        try {
          const rVol = await fetch("/api/volume-disk-usage");
          if (!rVol.ok) throw new Error(`HTTP ${rVol.status}`);
          const volData = await readJsonSafe(rVol);
          const usedMb = Number(volData && volData.used_mb);
          const limitMb = Number(volData && volData.limit_mb);
          const pctVal = Number(volData && volData.percent);
          if (!Number.isFinite(usedMb) || !Number.isFinite(limitMb) || !Number.isFinite(pctVal)) {
            throw new Error("Invalid volume stats");
          }
          const elVol = document.getElementById("cnt_volume");
          if (elVol) {
            elVol.textContent = `${usedMb} / ${limitMb} МБ (${pctVal}%)`;
            if (pctVal >= 80) {
              elVol.style.color = "var(--danger)";
            } else if (pctVal >= 60) {
              elVol.style.color = "var(--warning)";
            } else {
              elVol.style.color = "var(--accent)";
            }
          }
        } catch (e) {
          if (stats.storage) {
            let volInfo = null;
            for (let k in stats.storage) {
              if (k.includes("data")) { volInfo = stats.storage[k]; break; }
            }
            if (!volInfo) volInfo = Object.values(stats.storage)[0];
            if (volInfo) {
              const elVol = document.getElementById("cnt_volume");
              if (elVol) {
                elVol.textContent = `${volInfo.used_mb} / ${volInfo.total_mb} MB (${volInfo.used_pct}%)`;
              }
            }
          }
        }

        // Render queue table
        renderQueueTable(queue.videos || []);

        // Render logs
        const term = document.getElementById("terminalLogs");
        term.textContent = (logs.logs || []).join("\n");
        term.scrollTop = term.scrollHeight;
      } catch (e) {
        console.error("Failed to refresh farm data:", e);
      }
    }

    function renderQueueTable(videos) {
      const tbody = document.getElementById("queueTableBody");
      tbody.innerHTML = "";
      window._queueVideosMap = {};

      if (videos.length === 0) {
        tbody.innerHTML = '<tr><td colspan="8" style="text-align: center; color: var(--text-muted); padding: 30px;">В очереди пока нет роликов</td></tr>';
        return;
      }

      videos.forEach(v => {
        window._queueVideosMap[v.id] = v;
        const tr = document.createElement("tr");
        const statusClass = `badge-${escapeHtml(v.status)}`;
        const durNum = Number(v.duration);
        const durText = Number.isFinite(durNum) && durNum > 0 ? `${durNum.toFixed(1)}с` : "—";
        const scoreNum = Number(v.qa_score);
        const scoreText = Number.isFinite(scoreNum) && scoreNum > 0 ? `${scoreNum.toFixed(1)} / 10` : "OK";
        const timeText = v.scheduled_at ? new Date(v.scheduled_at).toLocaleTimeString() : (v.created_at ? new Date(v.created_at).toLocaleTimeString() : "—");
        const hasCover = !!v.cover_path;

        tr.innerHTML = `
          <td>
            <div class="thumb-cell" style="position: relative;">
              <img src="/api/video/thumb/${v.id}" alt="Thumb" onerror="this.src='/api/preview/circle-frame'">
              ${hasCover ? `<span title="Своя обложка: ${escapeHtml(v.cover_path)}" style="position: absolute; bottom: 2px; right: 2px; background: rgba(0,0,0,0.8); border-radius: 4px; font-size: 10px; padding: 1px 3px;">🖼️</span>` : ''}
            </div>
          </td>
          <td style="font-weight: 600;">#${v.id} <span style="font-size: 11px; color: var(--text-muted);">${escapeHtml(v.source_key || '')}</span></td>
          <td><span class="section-badge">${escapeHtml(v.account_name || 'acc1')}</span></td>
          <td>
            <span class="status-badge ${statusClass}">${escapeHtml(v.status)}</span>
            ${v.status === 'FAILED' && v.error_msg ? `<div style="font-size: 11px; color: var(--danger); margin-top: 4px; max-width: 180px; word-break: break-word;" title="${escapeHtml(v.error_msg)}">⚠️ ${escapeHtml(v.error_msg)}</div>` : ''}
          </td>
          <td>${durText}</td>
          <td>${scoreText}</td>
          <td style="font-size: 12px; color: var(--text-muted);">${escapeHtml(timeText)}</td>
          <td style="text-align: right;">
            ${v.status === 'NEEDS_REVIEW' ? `<button class="btn-secondary" style="color: var(--success); margin-right: 6px;" onclick="approveVideo(${Number(v.id)})">✅ Одобрить</button>` : ''}
            <button class="btn-secondary" style="margin-right: 6px;" title="Задать обложку" onclick="changeVideoCoverPrompt(${Number(v.id)})">🖼️</button>
            <button class="btn-secondary" style="margin-right: 6px;" onclick="previewQueueVideo(${Number(v.id)})">👁️</button>
            <button class="btn-secondary" style="color: var(--danger);" onclick="deleteQueueVideo(${Number(v.id)})">🗑️</button>
          </td>
        `;
        tbody.appendChild(tr);
      });
    }

    async function approveVideo(id) {
      try {
        const res = await fetch(`/api/queue/${id}/approve`, { method: "POST" });
        if (res.ok) {
          showToast(`Видео #${id} одобрено и запланировано!`);
          refreshFarmData();
        } else {
          const err = await readJsonSafe(res);
          showToast(`Ошибка одобрения: ${(err && err.detail) || res.status}`);
        }
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    async function deleteQueueVideo(id) {
      if (!confirm(`Удалить ролик #${id}?`)) return;
      try {
        const res = await fetch(`/api/queue/${id}/delete`, { method: "POST" });
        if (res.ok) {
          showToast(`Видео #${id} удалено`);
          refreshFarmData();
        } else {
          const err = await readJsonSafe(res);
          showToast(`Ошибка удаления: ${(err && err.detail) || res.status}`);
        }
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    async function purgeVolumeAction() {
      const elAction = document.getElementById("cnt_volume_action");
      if (elAction) elAction.textContent = "⏳ Очистка...";
      showToast("🧹 Очистка диска Volume от тяжелых файлов...");
      try {
        const res = await fetch("/api/debug/volume/clean", { method: "POST" });
        const data = await readJsonSafe(res);
        if (!res.ok) {
          showToast(`❌ Ошибка очистки: ${(data && data.detail) || res.status}`);
          return;
        }
        showToast(`✅ Диск очищен! Освобождено ${data.freed_mb || 0} MB`);
        refreshFarmData();
      } catch (e) {
        showToast("❌ Ошибка очистки: " + e.message);
      } finally {
        if (elAction) elAction.textContent = "🧹 Нажмите для очистки";
      }
    }

    function previewQueueVideo(idOrPath) {
      let renderedPath = idOrPath;
      if (typeof idOrPath === "number") {
        const rec = window._queueVideosMap && window._queueVideosMap[idOrPath];
        renderedPath = rec ? rec.rendered_path : "";
      }
      if (!renderedPath) {
        alert("Видео ещё не отрендерено!");
        return;
      }
      const filename = renderedPath.split(/[\\/]/).pop();
      const videoUrl = `/api/video/rendered/${encodeURIComponent(filename)}`;
      const player = document.getElementById("renderedPlayer");
      player.src = videoUrl;
      const studioTabBtn = document.querySelectorAll(".nav-tab")[0];
      switchMainTab('studio', studioTabBtn);
      player.style.display = "block";
      document.getElementById("exitVideoBtn").style.display = "inline-flex";
      const dlBtn = document.getElementById("downloadVideoBtn");
      if (dlBtn) {
        dlBtn.href = videoUrl + "?download=1";
        dlBtn.style.display = "inline-flex";
      }
      const playPromise = player.play();
      if (playPromise && typeof playPromise.catch === "function") playPromise.catch(() => {});
    }

    async function toggleAutopilot(enabled) {
      try {
        const res = await fetch("/api/autopilot", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ autopilot: enabled }),
          credentials: "same-origin",
        });
        const data = await readJsonSafe(res);
        if (res.ok) {
          if (typeof config !== "undefined" && config) {
            config.autopilot = enabled;
            if (!config.telegram) config.telegram = {};
            config.telegram.autopilot = enabled;
            if (typeof data.channel_collection_enabled === "boolean") {
              config.telegram.channel_collection_enabled = data.channel_collection_enabled;
              const colEl = document.getElementById("channelCollectToggle");
              if (colEl) colEl.checked = data.channel_collection_enabled;
            }
          }
          if (enabled) {
            showToast("Автопилот ВКЛЮЧЁН ⚡ (идёт сбор кружков)");
          } else {
            const q = Number(data.approved_queue_count || 0);
            const p = Number(data.processing_count || 0);
            showToast(`Автопилот ОТКЛЮЧЁН 🛡️ (в графике: ${q}, в рендере: ${p} — новые пойдут на проверку)`);
          }
        } else {
          showToast(`Ошибка: ${(data && data.detail) || res.status}`);
        }
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    async function toggleChannelCollect(enabled) {
      try {
        const res = await fetch("/api/collector/toggle", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled }),
          credentials: "same-origin",
        });
        const data = await readJsonSafe(res);
        if (res.ok) {
          if (typeof config !== "undefined" && config) {
            if (!config.telegram) config.telegram = {};
            config.telegram.channel_collection_enabled = enabled;
          }
          showToast(`Автосбор каналов ${enabled ? 'ВКЛЮЧЁН 📡' : 'ОТКЛЮЧЁН ⏸️'}`);
        } else {
          showToast(`Ошибка: ${(data && data.detail) || res.status}`);
        }
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    async function triggerBackfillTelegram() {
      const limit = prompt("Сколько кружков скачать из каналов-доноров Telegram?", "10");
      if (!limit) return;
      showToast(`Запуск сбора ${limit} кружков из Telegram...`);
      try {
        const res = await fetch(`/api/collector/backfill?limit=${encodeURIComponent(limit)}`, { method: "POST" });
        const data = await readJsonSafe(res);
        if (!res.ok) {
          showToast(`Ошибка: ${(data && data.detail) || res.status}`);
          return;
        }
        showToast(data.message || "Сбор запущен");
        refreshFarmData();
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    async function triggerScanInput() {
      showToast("Сканирование data/input_local/...");
      try {
        const res = await fetch("/api/collector/scan", { method: "POST" });
        const data = await readJsonSafe(res);
        if (!res.ok) {
          showToast(`Ошибка: ${(data && data.detail) || res.status}`);
          return;
        }
        showToast(data.message || "Сканирование завершено");
        refreshFarmData();
      } catch (e) {
        showToast(`Ошибка: ${e}`);
      }
    }

    // --- Background Polling (Every 5 seconds) ---
    function startPolling() {
      if (pollTimer) clearInterval(pollTimer);
      pollTimer = setInterval(() => {
        if (activeTab === "farm") {
          refreshFarmData();
        }
      }, 5000);
    }

    function showToast(msg) {
      const toast = document.getElementById("toast");
      toast.textContent = msg;
      toast.classList.add("show");
      setTimeout(() => toast.classList.remove("show"), 2800);
    }

    window.onload = init;
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index():
    return HTMLResponse(
        HTML_TEMPLATE,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


def start_server(host: str = "127.0.0.1", port: int = 8080):
    logger.info(f"Starting Reels Factory Apple Studio on http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    start_server()
