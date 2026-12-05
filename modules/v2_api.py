"""FastAPI API Router (/api/v2/*) powering the 7-screen Reels Factory v2 Studio."""

from __future__ import annotations

import asyncio
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from modules.bot_control import is_bot_configured
from modules.collector import is_account_configured
from modules.config import (
    PROJECT_ROOT,
    cleanup_volume_storage,
    ensure_data_dirs,
    get_account_platform,
    get_available_backgrounds,
    get_available_music,
    get_ffmpeg_bin,
    get_logger,
    get_volume_breakdown,
    load_config,
    resolve_project_path,
    save_config,
)
from modules.database import (
    DB_WRITE_LOCK,
    _add_video_on_conn,
    clone_ready_videos_to_account,
    compute_file_sha256,
    count_active_queue,
    delete_video,
    get_account_state,
    get_daily_posted_count,
    get_daily_scheduled_count,
    get_db_connection,
    get_latest_videos,
    get_video_by_id,
    init_account,
    init_db,
    mark_source_seen,
    prepare_video_for_immediate_publish,
    purge_queue_scope,
    set_account_paused,
    update_video,
)
from modules.storage_r2 import is_r2_configured
from modules.v2_db import (
    add_source,
    delete_preset,
    delete_source,
    get_workspace,
    init_v2_db,
    list_candidates,
    list_presets,
    list_sources,
    list_v2_assets,
    save_preset,
    update_candidate_trim,
    update_source,
    update_workspace,
)
from modules.v2_security import (
    ACCOUNT_KEY_RE,
    ensure_safe_path_within,
    redact_secrets,
    validate_public_https_url,
    validate_tracked_source,
)

logger = get_logger("v2_api")
router = APIRouter(prefix="/api/v2", tags=["v2"])

LOG_FILE_PATH = PROJECT_ROOT / "data" / "logs" / "farm.log"
SATISFYING_DIR = PROJECT_ROOT / "assets" / "satisfying"
SATISFYING_USER_DIR = PROJECT_ROOT / "data" / "uploads" / "satisfying"
COVERS_DIR = PROJECT_ROOT / "data" / "uploads" / "covers"
ASSETS_COVERS_DIR = PROJECT_ROOT / "assets" / "covers"
SAMPLES_COVERS_DIR = PROJECT_ROOT / "assets" / "samples" / "covers"
MEDIA_EXTS = frozenset({".mp4", ".mov", ".m4v", ".jpg", ".jpeg", ".png", ".webp"})
VIDEO_EXTS = frozenset({".mp4", ".mov", ".m4v"})
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp"})


_TZ_FALLBACKS = {
    "Europe/Moscow": timezone(timedelta(hours=3)),
    "Europe/Kyiv": timezone(timedelta(hours=2)),
    "Asia/Almaty": timezone(timedelta(hours=5)),
    "UTC": timezone.utc,
}


def _get_tz(tz_name: Optional[str]):
    key = tz_name or "Europe/Moscow"
    try:
        return ZoneInfo(key)
    except Exception:
        return _TZ_FALLBACKS.get(key, timezone(timedelta(hours=3)))


def _fmt_local_hm(iso_str: Optional[str], tz_name: str) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        tz = _get_tz(tz_name)
        return dt.astimezone(tz).strftime("%H:%M")
    except Exception:
        return ""


def _fmt_local_human(iso_str: Optional[str], tz_name: str) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        tz = _get_tz(tz_name)
        return dt.astimezone(tz).strftime("%d.%m %H:%M")
    except Exception:
        return str(iso_str)[:16]


def _media_mime(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".mov":
        return "video/quicktime"
    if ext in VIDEO_EXTS:
        return "video/mp4"
    if ext == ".png":
        return "image/png"
    if ext == ".webp":
        return "image/webp"
    return "image/jpeg"


def _resolve_existing_media_path(raw_or_rendered: Optional[str]) -> Optional[Path]:
    """Safely resolves local media paths strictly inside dedicated media subdirectories."""
    if not raw_or_rendered or str(raw_or_rendered).startswith(("vod_slice://", "shared://")):
        return None
    s = str(raw_or_rendered).replace("\\", "/")
    allowed_roots = (
        PROJECT_ROOT / "data" / "raw",
        PROJECT_ROOT / "data" / "rendered",
        PROJECT_ROOT / "data" / "input_local",
        PROJECT_ROOT / "data" / "uploads",
        PROJECT_ROOT / "assets",
    )
    candidates = [resolve_project_path(raw_or_rendered)]
    for marker in ("/data/", "/assets/"):
        if marker in s:
            tail = s.split(marker, 1)[1].lstrip("/")
            candidates.append(PROJECT_ROOT / marker.strip("/") / tail)
    for cand in candidates:
        for root in allowed_roots:
            try:
                safe = ensure_safe_path_within(root, cand)
                if safe.exists() and safe.is_file() and safe.suffix.lower() in MEDIA_EXTS:
                    return safe
            except ValueError:
                continue
    return None


def _has_mp4_mov_signature(file_path: Path) -> bool:
    """Checks strict ISO-BMFF atom size >= 8 and 4-byte atom type at offset 4 (`ftyp`/`moov`/`mdat`/`wide`/`free`)."""
    try:
        with open(file_path, "rb") as f:
            head = f.read(16)
        if len(head) < 12:
            return False
        atom_type = head[4:8]
        if atom_type not in (b"ftyp", b"moov", b"mdat", b"wide", b"free"):
            return False
        box_size = int.from_bytes(head[0:4], "big")
        return box_size == 0 or box_size >= 8
    except Exception:
        return False


def _validate_tz_opt(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    if v in _TZ_FALLBACKS:
        return v
    try:
        ZoneInfo(v)
    except Exception as exc:
        raise ValueError("Неизвестный часовой пояс IANA") from exc
    return v


class WorkspaceUpdateReq(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    timezone: Optional[str] = Field(default=None, min_length=2, max_length=64)
    locale: Optional[Literal["ru", "en"]] = None
    tg_notify_review: Optional[int] = Field(default=None, ge=0, le=1)
    tg_notify_manual: Optional[int] = Field(default=None, ge=0, le=1)
    tg_notify_summary: Optional[int] = Field(default=None, ge=0, le=1)
    r2_mode: Optional[Literal["managed", "byo"]] = None

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, v):
        return _validate_tz_opt(v)


class SourceCreateReq(BaseModel):
    source_type: Literal["twitch", "kick", "youtube", "tg_channel"]
    handle_or_url: str = Field(..., min_length=2, max_length=256)
    target_accounts: Optional[List[str]] = None
    auto_collect_enabled: bool = True
    distribution_mode: Literal["crosspost", "round_robin"] = "crosspost"
    min_duration_s: int = Field(default=3, ge=1, le=300)
    max_duration_s: int = Field(default=85, ge=5, le=600)
    max_queue_buffer: int = Field(default=25, ge=1, le=200)

    @field_validator("max_duration_s")
    @classmethod
    def check_min_max(cls, v, info):
        mn = info.data.get("min_duration_s", 3)
        if v < mn:
            raise ValueError("max_duration_s не может быть меньше min_duration_s")
        return v


class SourcePatchReq(BaseModel):
    auto_collect_enabled: Optional[bool] = None
    distribution_mode: Optional[Literal["crosspost", "round_robin"]] = None
    min_duration_s: Optional[int] = Field(default=None, ge=1, le=300)
    max_duration_s: Optional[int] = Field(default=None, ge=5, le=600)
    max_queue_buffer: Optional[int] = Field(default=None, ge=1, le=200)
    target_accounts: Optional[List[str]] = None

    @field_validator("max_duration_s")
    @classmethod
    def check_patch_min_max(cls, v, info):
        mn = info.data.get("min_duration_s")
        if v is not None and mn is not None and v < mn:
            raise ValueError("max_duration_s не может быть меньше min_duration_s")
        return v


class BulkApproveReq(BaseModel):
    video_ids: List[int] = Field(..., min_length=1, max_length=200)


class CandidateTrimReq(BaseModel):
    delta_start: float = Field(default=0.0, ge=-60.0, le=60.0)
    delta_end: float = Field(default=0.0, ge=-60.0, le=60.0)
    hook_text: Optional[str] = Field(default=None, max_length=140)
    preset_key: Optional[str] = Field(default=None, max_length=48)


class CandidateApproveReq(BaseModel):
    target_accounts: Optional[List[str]] = None
    preset_key: Optional[str] = Field(default=None, max_length=48)


class CropCoordsModel(BaseModel):
    x: float = Field(default=0.5, ge=0.0, le=1.0)
    y: float = Field(default=0.18, ge=0.0, le=1.0)
    w: float = Field(default=0.32, ge=0.05, le=1.0)
    h: float = Field(default=0.32, ge=0.05, le=1.0)


class SubtitleStyleModel(BaseModel):
    font: str = Field(default="Inter Black", max_length=40)
    highlight: str = Field(default="#FF9F0A", pattern=r"^#[0-9A-Fa-f]{6}$")
    words_per_line: Literal["1-3", "1", "2-4"] = "1-3"


class PresetSaveReq(BaseModel):
    name: Optional[str] = Field(default=None, max_length=64)
    layout_mode: Optional[Literal["circle_bg", "gaming_split", "talknet_crop", "slime_split"]] = None
    shape: Optional[Literal["circle", "rounded_square"]] = None
    corner_radius: Optional[int] = Field(default=None, ge=0, le=240)
    circle_border_px: Optional[int] = Field(default=None, ge=0, le=20)
    circle_shadow: Optional[bool] = None
    mirror_circle: Optional[bool] = None
    bg_dim: Optional[float] = Field(default=None, ge=0.0, le=0.8)
    bg_blur: Optional[int] = Field(default=None, ge=0, le=30)
    bg_asset: Optional[str] = Field(default=None, max_length=128)
    slime_asset: Optional[str] = Field(default=None, max_length=128)
    music_mode: Optional[Literal["always", "auto", "off"]] = None
    music_volume: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    music_asset: Optional[str] = Field(default=None, max_length=128)
    ducking_strength: Optional[Literal["x2", "x4", "x8"]] = None
    end_fade_s: Optional[float] = Field(default=None, ge=0.0, le=5.0)
    banner_asset: Optional[str] = Field(default=None, max_length=128)
    banner_y: Optional[int] = Field(default=None, ge=0, le=1800)
    banner_scale: Optional[float] = Field(default=None, ge=0.2, le=2.5)
    banner_x_offset: Optional[int] = Field(default=None, ge=-250, le=250)
    circle_y: Optional[int] = Field(default=None, ge=0, le=1800)
    circle_size: Optional[int] = Field(default=None, ge=150, le=1080)
    circle_x_offset: Optional[int] = Field(default=None, ge=-250, le=250)
    crop_coords: Optional[CropCoordsModel] = None
    subtitles_enabled: Optional[bool] = None
    subtitle_style: Optional[SubtitleStyleModel] = None
    hook_enabled: Optional[bool] = None
    hook_style: Optional[str] = Field(default=None, max_length=32)
    hook_mode: Optional[Literal["ai_auto", "list", "manual", "off"]] = None
    hook_bank: Optional[List[str]] = None
    uniquify_enabled: Optional[bool] = None
    crf_quality: Optional[int] = Field(default=None, ge=18, le=30)
    max_duration_s: Optional[float] = Field(default=None, ge=10.0, le=180.0)

    @field_validator("bg_asset", "slime_asset", "banner_asset", "music_asset")
    @classmethod
    def check_safe_asset_name(cls, v):
        if v is None or v == "":
            return v
        if "/" in v or "\\" in v or ".." in v:
            raise ValueError("Укажите только имя файла ассета без пути")
        return v


class AccountPatchReq(BaseModel):
    handle: Optional[str] = Field(default=None, min_length=2, max_length=64)
    platform: Optional[Literal["instagram", "youtube", "vk", "tiktok", "manual_tg"]] = None
    delivery_mode: Optional[Literal["api", "trial_reel", "manual_tg", "tiktok_inbox"]] = None
    posts_per_day: Optional[int] = Field(default=None, ge=1, le=100)
    active_hours_start: Optional[int] = Field(default=None, ge=0, le=23)
    active_hours_end: Optional[int] = Field(default=None, ge=1, le=24)
    timezone: Optional[str] = Field(default=None, max_length=64)
    preset_key: Optional[str] = Field(default=None, max_length=48)
    is_paused: Optional[bool] = None
    trial_fallback_to_feed: Optional[bool] = None
    yt_shorts_in_title: Optional[bool] = None
    yt_skip_custom_thumb: Optional[bool] = None
    vk_mode: Optional[Literal["clips", "video"]] = None
    vk_group_id: Optional[str] = Field(default=None, max_length=64)
    default_cover: Optional[str] = Field(default=None, max_length=128)

    @field_validator("timezone")
    @classmethod
    def check_acc_tz(cls, v):
        return _validate_tz_opt(v)


class CloneQueueReq(BaseModel):
    source_account: str
    target_account: str


class PurgeQueueReq(BaseModel):
    account_name: Optional[str] = None
    platform: Optional[str] = None


def _parse_active_hours(acc_cfg: Dict[str, Any]) -> tuple[int, int]:
    raw = str(acc_cfg.get("active_hours") or "")
    m = re.match(r"^\s*(\d{1,2}):\d{2}\s*-\s*(\d{1,2}):\d{2}\s*$", raw)
    if m:
        s_hr, e_hr = int(m.group(1)), int(m.group(2))
        if e_hr == 0:
            e_hr = 24
        return s_hr, e_hr
    return int(acc_cfg.get("active_hours_start", 10)), int(acc_cfg.get("active_hours_end", 22))


def _check_creds_present(acc_name: str, acc_cfg: Dict[str, Any], cfg: Dict[str, Any]) -> bool:
    """Checks credential presence even when an account is currently paused."""
    plat = get_account_platform(acc_name, cfg)
    delivery = str(acc_cfg.get("delivery_mode") or "api").lower()
    if delivery == "manual_tg":
        return True
    creds = acc_cfg.get("credentials") if isinstance(acc_cfg.get("credentials"), dict) else {}
    san = acc_name.upper().replace(".", "_").replace("-", "_")
    if plat == "vk":
        return bool(
            os.getenv(f"VK_{acc_name.upper()}_ACCESS_TOKEN")
            or os.getenv(f"VK_{san}_ACCESS_TOKEN")
            or str(acc_cfg.get("vk_access_token") or "").strip()
            or str(creds.get("vk_access_token") or "").strip()
            or os.getenv("VK_ACCESS_TOKEN", "").strip()
        )
    if plat == "youtube":
        return bool(
            os.getenv(f"YT_{san}_REFRESH_TOKEN")
            or str(acc_cfg.get("yt_refresh_token") or "").strip()
            or str(creds.get("yt_refresh_token") or "").strip()
            or os.getenv("YT_REFRESH_TOKEN", "").strip()
        )
    if plat == "instagram":
        return bool(
            os.getenv(f"IG_{san}_ACCESS_TOKEN")
            or str(acc_cfg.get("ig_access_token") or "").strip()
            or str(creds.get("ig_access_token") or "").strip()
            or os.getenv("IG_ACCESS_TOKEN", "").strip()
        )
    return bool(is_account_configured(acc_name, cfg))


def _safe_account_summary(acc_name: str, acc_cfg: Dict[str, Any], cfg: Dict[str, Any], sources: List[Dict[str, Any]]) -> Dict[str, Any]:
    init_db()
    st = get_account_state(acc_name) or {}
    platform = get_account_platform(acc_name, cfg)
    ig_mode = str(acc_cfg.get("ig_reel_mode") or "")
    delivery = str(
        acc_cfg.get("delivery_mode")
        or ("trial_reel" if ig_mode in ("trial_auto", "trial_manual") else ("manual_tg" if platform == "tiktok" else "api"))
    )
    if delivery == "api" and ig_mode in ("trial_auto", "trial_manual") and platform == "instagram":
        delivery = "trial_reel"
    posted_today = get_daily_posted_count(acc_name, include_manual_ready=True)
    posts_per_day = int(acc_cfg.get("posts_per_day") or 3)
    ah_start, ah_end = _parse_active_hours(acc_cfg)
    linked_sources = [
        f"{s['source_type'].upper()}: {s['display_name']}"
        for s in sources
        if acc_name in (s.get("target_accounts") or [])
    ]
    raw_cov = str(acc_cfg.get("cover_path") or acc_cfg.get("default_cover") or "").strip()
    if raw_cov.lower() in ("авто", "auto"):
        raw_cov = ""
    return {
        "account_key": acc_name,
        "platform": platform,
        "handle": acc_cfg.get("handle") or f"@{acc_name}",
        "delivery_mode": delivery,
        "is_paused": bool(st.get("is_paused", False)),
        "pause_reason": st.get("pause_reason") or "",
        "posted_today": posted_today,
        "posts_per_day": posts_per_day,
        "active_hours_start": ah_start,
        "active_hours_end": ah_end,
        "timezone": acc_cfg.get("timezone") or "Europe/Moscow",
        "preset_key": acc_cfg.get("preset_key") or "tg_circles",
        "trial_fallback_to_feed": bool(acc_cfg.get("trial_fallback_to_feed", True)),
        "yt_shorts_in_title": bool(acc_cfg.get("yt_shorts_in_title", False)),
        "yt_skip_custom_thumb": bool(acc_cfg.get("yt_skip_custom_thumb", True)),
        "vk_mode": acc_cfg.get("vk_upload_mode") or acc_cfg.get("vk_mode") or "clips",
        "vk_group_id": str(acc_cfg.get("vk_group_id") or ""),
        "default_cover": raw_cov,
        "has_credentials": _check_creds_present(acc_name, acc_cfg, cfg),
        "linked_sources": linked_sources,
    }


@router.get("/overview")
def api_v2_overview():
    """Returns full real state for Screen 1 Overview (KPIs, Alerts, Timeline, Server Disk)."""
    init_v2_db()
    cfg = load_config()
    ws = get_workspace(1)
    ws_tz = ws.get("timezone") or "Europe/Moscow"
    locale = ws.get("locale") or "ru"
    is_en = locale == "en"
    sources = list_sources(1)
    candidates = list_candidates(1, status="TRIAGE_NEW")
    vol = get_volume_breakdown()

    with get_db_connection() as conn:
        status_rows = conn.execute("SELECT status, COUNT(*) FROM videos GROUP BY status").fetchall()
        status_counts = {r[0]: int(r[1]) for r in status_rows}
        active_rows = conn.execute(
            "SELECT * FROM videos WHERE status IN ('NEW','PROCESSING','RENDERING','APPROVED','MANUAL_READY') ORDER BY COALESCE(scheduled_at, updated_at) ASC LIMIT 60"
        ).fetchall()

    needs_review_cnt = status_counts.get("NEEDS_REVIEW", 0)
    failed_cnt = status_counts.get("FAILED", 0)
    rendering_list = [dict(r) for r in active_rows if r["status"] in ("NEW", "PROCESSING", "RENDERING")]

    # Honest counts: demo Phase-1 streamers never inflate "live_streams" badge
    live_streams = sum(1 for s in sources if s.get("source_type") != "tg_channel" and not s.get("is_demo") and s.get("is_live"))
    tg_channels = sum(1 for s in sources if s.get("source_type") == "tg_channel")

    accounts_map = cfg.get("accounts") or {}
    accounts_list = [_safe_account_summary(k, v, cfg, sources) for k, v in accounts_map.items()]
    total_daily_cap = sum(a["posts_per_day"] for a in accounts_list) or 12
    posted_today = sum(a["posted_today"] for a in accounts_list)
    scheduled_today = sum(get_daily_scheduled_count(k) for k in accounts_map) if accounts_map else 0

    sched_bd = {"ig": 0, "yt": 0, "vk": 0, "manual_tg": 0}
    for r in active_rows:
        if r["status"] == "MANUAL_READY":
            sched_bd["manual_tg"] += 1
        elif r["status"] == "APPROVED":
            p = get_account_platform(r["account_name"] or "acc1", cfg)
            if p == "instagram":
                sched_bd["ig"] += 1
            elif p == "youtube":
                sched_bd["yt"] += 1
            elif p == "vk":
                sched_bd["vk"] += 1

    tg_cfg = cfg.get("telegram") or {}
    autopilot_on = bool(cfg.get("autopilot", False) or tg_cfg.get("autopilot", False))
    bot_ok = bool(is_bot_configured())

    alerts: List[Dict[str, Any]] = []
    if failed_cnt > 0:
        alerts.append(
            {
                "id": "failed_jobs",
                "level": "critical",
                "title": (f"{failed_cnt} clips failed during rendering/upload" if is_en else f"Ошибки рендера/выкладки: {failed_cnt} шт."),
                "subtitle": ("Inspect errors in Queue and retry failed videos" if is_en else "Откройте вкладку «Ошибки» в Очереди, чтобы перезапустить"),
                "cta": ("Open Failed" if is_en else "Открыть ошибки"),
                "target_screen": "queue",
                "target_sub": "failed",
            }
        )
    if needs_review_cnt > 0:
        alerts.append(
            {
                "id": "needs_review",
                "level": "info",
                "title": (f"{needs_review_cnt} rendered clips waiting for approval" if is_en else f"На проверке: {needs_review_cnt} готовых роликов"),
                "subtitle": ("Review video quality and approve into schedule" if is_en else "Проверьте качество и отправьте в расписание выкладки"),
                "cta": ("Open Queue" if is_en else "Открыть проверку"),
                "target_screen": "queue",
                "target_sub": "needs_review",
            }
        )
    for a in accounts_list:
        if a["is_paused"]:
            alerts.append(
                {
                    "id": f"paused_{a['account_key']}",
                    "level": "warning",
                    "title": (f"{a['platform'].upper()} {a['handle']}: publishing paused" if is_en else f"{a['platform'].upper()} {a['handle']}: публикация на паузе"),
                    "subtitle": a["pause_reason"] or ("Switch to Manual Telegram push or check token" if is_en else "Включите ручную выдачу в Telegram или проверьте токен"),
                    "cta": ("Open Account" if is_en else "Настроить аккаунт"),
                    "target_screen": "accounts",
                    "account_key": a["account_key"],
                }
            )
    if not bot_ok:
        alerts.append(
            {
                "id": "bot_missing",
                "level": "warning",
                "title": ("Telegram bot token is not configured" if is_en else "Telegram-бот ещё не подключён"),
                "subtitle": ("Add TELEGRAM_BOT_TOKEN in Settings / environment to receive MP4s" if is_en else "Укажите токен Telegram-бота, чтобы получать готовые ролики и уведомления"),
                "cta": ("Settings" if is_en else "Открыть настройки"),
                "target_screen": "settings",
            }
        )
    if not alerts:
        alerts.append(
            {
                "id": "all_ok",
                "level": "success",
                "title": ("All systems healthy" if is_en else "Все системы работают штатно"),
                "subtitle": ("Workers are ready and queue has no critical errors" if is_en else "Воркеры готовы, очередь свободна от критических ошибок"),
                "cta": ("Add Content" if is_en else "Добавить источник"),
                "target_screen": "sources",
                "target_sub": "tg",
            }
        )

    timeline_candidates = [dict(r) for r in active_rows if r["status"] in ("APPROVED", "MANUAL_READY")]
    timeline_candidates.sort(key=lambda x: str(x.get("scheduled_at") or x.get("updated_at") or ""))
    timeline = [
        {
            "id": v["id"],
            "time": _fmt_local_hm(v.get("scheduled_at"), ws_tz) or ("Soon" if is_en else "Скоро"),
            "account": v.get("account_name") or "acc1",
            "platform": get_account_platform(v.get("account_name") or "acc1", cfg),
            "delivery": "Manual TG" if v.get("status") == "MANUAL_READY" else "API",
            "status": v.get("status"),
        }
        for v in timeline_candidates[:5]
    ]

    used_gb = round(float(vol.get("used_mb", 0)) / 1024.0, 2)
    quota_gb = max(0.5, round(float(vol.get("total_mb", 500)) / 1024.0, 2))
    pct = min(99, max(1, int(round(float(vol.get("used_pct", 1))))))
    return {
        "workspace": ws,
        "autopilot": autopilot_on,
        "bot_configured": bot_ok,
        "r2_configured": bool(is_r2_configured()),
        "onboarding_needed": len(accounts_list) == 0 or tg_channels == 0,
        "worker": {
            "busy": len(rendering_list) > 0,
            "active_clip_id": rendering_list[0]["id"] if rendering_list else None,
            "queued_count": len(rendering_list),
            "pending_vod_count": status_counts.get("PENDING_VOD", 0),
        },
        "storage": {
            "used_gb": used_gb,
            "quota_gb": quota_gb,
            "pct": pct,
            "breakdown": vol,
        },
        "kpis": {
            "stream_highlights": len(candidates),
            "ready_for_review": needs_review_cnt,
            "scheduled_today": scheduled_today + posted_today,
            "daily_cap": total_daily_cap,
            "scheduled_breakdown": sched_bd,
            "live_streams": live_streams,
            "tg_channels": tg_channels,
            "queue_badge": int(count_active_queue()),
        },
        "alerts": alerts,
        "timeline": timeline,
    }


@router.get("/sources")
def api_v2_get_sources(kind: Optional[str] = Query(default=None)):
    init_v2_db()
    sources = list_sources(1, source_type=kind)
    cands = list_candidates(1, status="TRIAGE_NEW")
    return {"sources": sources, "candidates": cands}


@router.post("/sources")
def api_v2_add_source(req: SourceCreateReq):
    try:
        src = add_source(
            workspace_id=1,
            source_type=req.source_type,
            handle_or_url=req.handle_or_url,
            target_accounts=req.target_accounts,
            auto_collect_enabled=req.auto_collect_enabled,
            distribution_mode=req.distribution_mode,
            min_duration_s=req.min_duration_s,
            max_duration_s=req.max_duration_s,
            max_queue_buffer=req.max_queue_buffer,
        )
        return {"ok": True, "source": src}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/sources/{source_id}")
def api_v2_delete_source(source_id: int):
    if not delete_source(1, source_id):
        raise HTTPException(status_code=404, detail="Источник не найден")
    return {"ok": True}


@router.patch("/sources/{source_id}")
def api_v2_patch_source(source_id: int, req: SourcePatchReq):
    try:
        updated = update_source(1, source_id, req.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not updated:
        raise HTTPException(status_code=404, detail="Источник не найден")
    return {"ok": True, "source": updated}


@router.post("/sources/scan-vod")
def api_v2_scan_vod(url: str = Form(...)):
    """Validates a strict HTTPS Twitch/Kick/YouTube VOD URL via SSRF checks and indexes it."""
    raw_url = (url or "").strip()
    ok, host = validate_public_https_url(raw_url, resolve_dns=True)
    if not ok:
        raise HTTPException(status_code=400, detail=host)
    if host.endswith("twitch.tv"):
        st = "twitch"
    elif host.endswith("kick.com"):
        st = "kick"
    else:
        st = "youtube"
    try:
        src = add_source(1, st, raw_url, auto_collect_enabled=False)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "ok": True,
        "source": src,
        "message": "Ссылка сохранена в источники. Авто-нарезка VOD заработает после подключения сервера видеообработки.",
    }


@router.post("/sources/collect-tg")
async def api_v2_collect_tg():
    """Runs the live public Telegram circle collector now and reports collected count and reason."""
    from modules.collector import collect_from_all_channels

    def _run_collect():
        try:
            return collect_from_all_channels(return_details=True)
        except TypeError:
            return collect_from_all_channels()

    res = await asyncio.to_thread(_run_collect)
    if isinstance(res, tuple):
        collected, reason_html = int(res[0] or 0), str(res[1] or "")
    else:
        collected, reason_html = int(res or 0), ""
    clean_reason = re.sub(r"<[^>]+>", " ", reason_html).strip()
    active_q = await asyncio.to_thread(count_active_queue)
    msg = (
        f"Сбор ТГ-кружков завершён: добавлено {collected} новых видео"
        if collected > 0 or not clean_reason
        else clean_reason
    )
    return {
        "ok": True,
        "collected": collected,
        "active_queue": int(active_q),
        "message": msg,
    }


@router.get("/candidates")
def api_v2_list_candidates(unique_only: bool = False, quiet_only: bool = False):
    return {"candidates": list_candidates(1, status="TRIAGE_NEW", unique_only=unique_only, quiet_only=quiet_only)}


@router.post("/candidates/{cand_id}/trim")
def api_v2_trim_candidate(cand_id: int, req: CandidateTrimReq):
    updated = update_candidate_trim(1, cand_id, req.delta_start, req.delta_end, req.hook_text, req.preset_key)
    if not updated:
        raise HTTPException(status_code=404, detail="Кандидат не найден")
    return {"ok": True, "candidate": updated}


@router.post("/candidates/{cand_id}/approve")
def api_v2_approve_candidate(cand_id: int, req: CandidateApproveReq):
    """Atomically claims a triaged VOD candidate under lock and queues it safely."""
    init_db()
    init_v2_db()
    cfg = load_config()
    accounts = list((cfg.get("accounts") or {}).keys())
    raw_targets = req.target_accounts or accounts[:1]
    targets = [t for t in raw_targets if t and ACCOUNT_KEY_RE.match(str(t))]
    if not targets:
        targets = [accounts[0]] if (accounts and ACCOUNT_KEY_RE.match(accounts[0])) else ["acc1"]

    now = datetime.now(timezone.utc).isoformat()
    initial_status = "PENDING_VOD"
    created_ids: List[int] = []

    with DB_WRITE_LOCK:
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT * FROM v2_clip_candidates WHERE id = ? AND workspace_id = ? AND status = 'TRIAGE_NEW'",
                (cand_id, 1),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Кандидат не найден или уже отправлен в работу")
            cand = dict(row)
            cur = conn.execute(
                "UPDATE v2_clip_candidates SET status = 'SELECTED_FOR_RENDER', preset_key = ?, updated_at = ? WHERE id = ? AND workspace_id = 1 AND status = 'TRIAGE_NEW'",
                (req.preset_key or cand.get("preset_key") or "gaming_split", now, cand_id),
            )
            if cur.rowcount != 1:
                raise HTTPException(status_code=409, detail="Кандидат уже захвачен другим запросом")

            raw_ref = f"vod_slice://{cand['external_vod_id']}/{int(cand['start_s'])}_{int(cand['end_s'])}.mp4"
            dur = round(max(0.0, float(cand["end_s"]) - float(cand["start_s"])), 1)
            for acc in targets:
                plat = get_account_platform(acc, cfg)
                skey = f"vod_cand_{cand_id}_{acc}"
                vid_id = _add_video_on_conn(
                    conn,
                    source_key=skey,
                    raw_path=raw_ref,
                    account_name=acc,
                    caption=cand.get("hook_text") or cand.get("title") or "Новый клип со стрима!",
                    status=initial_status,
                    duration=dur,
                    platform=plat,
                )
                if vid_id:
                    created_ids.append(vid_id)

            if not created_ids:
                raise HTTPException(status_code=409, detail="Этот момент уже стоит в очереди выбранного аккаунта")

            conn.execute(
                """
                INSERT OR IGNORE INTO v2_vod_claims (
                    vod_id, platform, external_vod_id, workspace_id, candidate_id, start_s, end_s, created_at
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?)
                """,
                (cand.get("vod_id"), cand["platform"], cand["external_vod_id"], cand_id, cand["start_s"], cand["end_s"], now),
            )

    return {
        "ok": True,
        "video_ids": created_ids,
        "status": initial_status,
        "message": "Клип добавлен в список ожидания нарезки VOD",
    }


@router.post("/candidates/{cand_id}/dismiss")
def api_v2_dismiss_candidate(cand_id: int):
    init_v2_db()
    with DB_WRITE_LOCK:
        with get_db_connection() as conn:
            cur = conn.execute(
                "UPDATE v2_clip_candidates SET status = 'DISMISSED', updated_at = ? WHERE id = ? AND workspace_id = 1",
                (datetime.now(timezone.utc).isoformat(), cand_id),
            )
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="Кандидат не найден")
    return {"ok": True}


@router.get("/presets")
def api_v2_list_presets():
    return {"presets": list_presets(1)}


_CONFIG_RMW_LOCK = threading.RLock()


def _apply_circle_preset_to_account_cfg(target: Dict[str, Any], preset: Dict[str, Any], preserve_media: bool = False) -> None:
    """Syncs a Studio preset's live render fields onto a config.yaml account dictionary."""
    if not isinstance(preset, dict) or preset.get("layout_mode") != "circle_bg":
        return
    duck_map = {"x2": 2, "x4": 4, "x8": 8}
    duck_val = duck_map.get(str(preset.get("ducking_strength") or "x4"), 4)
    fade_val = float(preset.get("end_fade_s") if preset.get("end_fade_s") is not None else 0.4)
    target["shape"] = preset.get("shape") or "circle"
    target["corner_radius"] = int(preset.get("corner_radius") if preset.get("corner_radius") is not None else 120)
    target["circle_border_px"] = int(preset.get("circle_border_px") if preset.get("circle_border_px") is not None else 0)
    target["circle_shadow"] = bool(preset.get("circle_shadow", 1))
    target["circle_size"] = int(preset.get("circle_size") or 950)
    target["circle_y"] = int(preset.get("circle_y") if preset.get("circle_y") is not None else 730)
    target["circle_x_offset"] = int(preset.get("circle_x_offset") or 0)
    target["banner_y"] = int(preset.get("banner_y") if preset.get("banner_y") is not None else 0)
    target["banner_scale"] = float(preset.get("banner_scale") if preset.get("banner_scale") is not None else 1.0)
    target["banner_x_offset"] = int(preset.get("banner_x_offset") or 0)
    target["mirror_circle"] = bool(preset.get("mirror_circle", False))
    target["bg_dim"] = float(preset.get("bg_dim") if preset.get("bg_dim") is not None else 0.15)
    target["bg_blur"] = int(preset.get("bg_blur") or 0)
    target["music_mode"] = str(preset.get("music_mode") or "auto")
    target["auto_music_by_loudness"] = (target["music_mode"] == "auto")
    target["music_volume"] = 0.0 if target["music_mode"] == "off" else float(preset.get("music_volume") if preset.get("music_volume") is not None else 0.25)
    target["ducking_strength"] = duck_val
    target["end_fade_video"] = fade_val
    target["end_fade_audio"] = fade_val
    target["uniquify_enabled"] = bool(preset.get("uniquify_enabled", True))
    target["hook_enabled"] = bool(preset.get("hook_enabled", False))
    hook_bank = preset.get("hook_bank")
    if isinstance(hook_bank, list) and hook_bank:
        target["hook_texts"] = [str(x).strip() for x in hook_bank if str(x).strip()]
    if preset.get("crf_quality") is not None:
        target["video_crf"] = int(preset["crf_quality"])
    if "bg_asset" in preset:
        bg_val = str(preset.get("bg_asset") or "")
        if bg_val or not preserve_media:
            target["preferred_bg"] = bg_val
    if "music_asset" in preset:
        mus_val = str(preset.get("music_asset") or "")
        if mus_val or not preserve_media:
            target["preferred_music"] = mus_val


@router.post("/presets/{preset_key}")
def api_v2_save_preset(preset_key: str, req: PresetSaveReq):
    clean_key = "".join(c for c in preset_key if c.isalnum() or c in ("_", "-"))[:48]
    if not clean_key:
        raise HTTPException(status_code=400, detail="Некорректный ключ пресета")
    preset = save_preset(1, clean_key, req.model_dump(exclude_none=True))
    # Sync live render parameters to accounts bound to this circle preset so FFmpeg worker & preview execute them
    if preset.get("layout_mode") == "circle_bg":
        with _CONFIG_RMW_LOCK:
            cfg = load_config()
            accs = cfg.get("accounts") if isinstance(cfg.get("accounts"), dict) else {}
            changed = False
            for _, acfg in accs.items():
                if isinstance(acfg, dict) and (acfg.get("preset_key") or "tg_circles") == clean_key:
                    _apply_circle_preset_to_account_cfg(acfg, preset, preserve_media=False)
                    changed = True
            if changed:
                save_config(cfg)
    return {"ok": True, "preset": preset}


@router.post("/studio/test-render")
async def api_v2_studio_test_render(account: str = Query("acc1"), preset_key: Optional[str] = Query(None)):
    """Runs a real 15s test render with optional temporary preset preview without hijacking account preset binding."""
    init_v2_db()
    if not ACCOUNT_KEY_RE.match(account):
        raise HTTPException(status_code=400, detail="Некорректный ключ аккаунта")

    snapshot_acc: Optional[Dict[str, Any]] = None
    applied_temp = False

    def _prepare_temp_cfg() -> str:
        nonlocal snapshot_acc, applied_temp
        with _CONFIG_RMW_LOCK:
            cfg = load_config()
            accs = cfg.setdefault("accounts", {})
            tgt_acc = account if account in accs else next(iter(accs.keys()), "acc1")
            if tgt_acc not in accs:
                accs[tgt_acc] = {}
            if preset_key:
                presets = list_presets(1)
                match = next((p for p in presets if p.get("preset_key") == preset_key), None)
                if match and match.get("layout_mode") == "circle_bg":
                    import copy
                    snapshot_acc = copy.deepcopy(accs[tgt_acc])
                    _apply_circle_preset_to_account_cfg(accs[tgt_acc], match, preserve_media=False)
                    save_config(cfg)
                    applied_temp = True
            return tgt_acc

    def _restore_temp_cfg(tgt_acc: str) -> None:
        if not applied_temp or snapshot_acc is None:
            return
        try:
            with _CONFIG_RMW_LOCK:
                cfg = load_config()
                accs = cfg.setdefault("accounts", {})
                # Preserve only if account stayed bound to same preset; otherwise restore original binding & values
                if (snapshot_acc.get("preset_key") or "tg_circles") != preset_key:
                    accs[tgt_acc] = snapshot_acc
                    save_config(cfg)
        except Exception:
            pass

    target_acc = await asyncio.to_thread(_prepare_temp_cfg)

    from modules.studio_ui import cleanup_old_test_renders
    from modules.renderer import RENDER_LOCK
    from scripts.test_render import run_test_render
    from modules.reviewer import review_video

    await asyncio.to_thread(cleanup_old_test_renders, PROJECT_ROOT / "data" / "rendered", 3)
    rendered_path: Optional[Path] = None
    try:
        async with RENDER_LOCK:
            rendered_path = await asyncio.to_thread(run_test_render, target_acc)
        if not rendered_path or not rendered_path.exists():
            raise HTTPException(status_code=500, detail="Рендер не создал итоговый файл")
        qa = await asyncio.to_thread(review_video, rendered_path)
        await asyncio.to_thread(cleanup_old_test_renders, PROJECT_ROOT / "data" / "rendered", 3)
        return {
            "ok": True,
            "status": "ok",
            "account": target_acc,
            "video_url": f"/api/video/rendered/{rendered_path.name}",
            "filename": rendered_path.name,
            "qa": qa,
        }
    except HTTPException:
        raise
    except Exception as e:
        if rendered_path and rendered_path.exists():
            rendered_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Ошибка тест-рендера: {e}")
    finally:
        await asyncio.to_thread(_restore_temp_cfg, target_acc)


@router.delete("/presets/{preset_key}")
def api_v2_delete_preset(preset_key: str):
    clean_key = "".join(c for c in preset_key if c.isalnum() or c in ("_", "-"))[:48]
    try:
        ok = delete_preset(1, clean_key)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not ok:
        raise HTTPException(status_code=404, detail="Шаблон не найден")
    return {"ok": True}


def _fmt_local_date_weekday(iso_str: Optional[str], tz_name: str) -> tuple[str, int]:
    if not iso_str:
        return "", -1
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone(_get_tz(tz_name))
        return local_dt.strftime("%Y-%m-%d"), local_dt.weekday()
    except Exception:
        return "", -1


_QUEUE_BUCKET_STATUSES = {
    "needs_review": ("NEEDS_REVIEW",),
    "scheduled": ("NEW", "PENDING_VOD", "PROCESSING", "RENDERED", "QA_PASSED", "RENDERING", "APPROVED", "PUBLISHING"),
    "manual_ready": ("MANUAL_READY",),
    "posted": ("POSTED",),
    "failed": ("FAILED",),
}


@router.get("/queue")
def api_v2_queue(
    platform: Optional[str] = None,
    account: Optional[str] = None,
    status: Optional[str] = None,
    bucket: Optional[str] = None,
    limit: int = Query(default=150, ge=1, le=500),
):
    init_db()
    init_v2_db()
    cfg = load_config()
    ws = get_workspace(1)
    ws_tz = ws.get("timezone") or "Europe/Moscow"

    with get_db_connection() as conn:
        all_meta = conn.execute("SELECT id, account_name, status FROM videos ORDER BY id DESC").fetchall()

    counts = {"needs_review": 0, "scheduled": 0, "manual_ready": 0, "posted": 0, "failed": 0}
    platform_counts = {"all": 0, "instagram": 0, "youtube": 0, "vk": 0, "tiktok": 0, "manual_tg": 0}
    matching_ids: List[int] = []

    target_statuses: Optional[set] = None
    is_calendar_all = (bucket == "calendar")
    if not is_calendar_all:
        if bucket and bucket in _QUEUE_BUCKET_STATUSES:
            target_statuses = set(_QUEUE_BUCKET_STATUSES[bucket])
        elif status and status != "ALL":
            target_statuses = {status}

    for r in all_meta:
        vid_id, acc_raw, st = r[0], (r[1] or "acc1"), r[2]
        if st == "DELETED":
            continue
        if account and account != "all" and acc_raw != account:
            continue
        plat = get_account_platform(acc_raw, cfg).lower()
        platform_counts["all"] += 1
        if plat in platform_counts:
            platform_counts[plat] += 1
        if st == "MANUAL_READY":
            platform_counts["manual_tg"] += 1

        if platform and platform != "all":
            if platform == "manual_tg" and st != "MANUAL_READY":
                continue
            elif platform != "manual_tg" and plat != platform.lower():
                continue

        for bname, st_tuple in _QUEUE_BUCKET_STATUSES.items():
            if st in st_tuple:
                counts[bname] += 1
                break

        if target_statuses is None or st in target_statuses:
            matching_ids.append((vid_id, 1 if st == "POSTED" else 0))

    if is_calendar_all:
        # Prioritize active/scheduled/review items ahead of historical POSTED rows so limit never drops upcoming slots
        matching_ids.sort(key=lambda pair: (pair[1], -pair[0]))
    page_ids = [pair[0] for pair in matching_ids[:limit]]
    rows = []
    if page_ids:
        placeholders = ",".join("?" for _ in page_ids)
        with get_db_connection() as conn:
            fetched = conn.execute(f"SELECT * FROM videos WHERE id IN ({placeholders}) ORDER BY id DESC", page_ids).fetchall()
            rows = [dict(x) for x in fetched]

    enriched = []
    for d in rows:
        acc = d.get("account_name") or "acc1"
        plat = get_account_platform(acc, cfg)
        d["platform"] = plat
        raw_size_mb = 0.0
        rp = _resolve_existing_media_path(d.get("rendered_path"))
        raw_p = _resolve_existing_media_path(d.get("raw_path"))
        if rp:
            raw_size_mb = rp.stat().st_size / (1024 * 1024)
        d["file_size_mb"] = round(raw_size_mb, 1)
        d["over_tg_50mb"] = raw_size_mb > 49.0
        d["has_rendered"] = bool(rp)
        d["has_playable"] = bool(rp or raw_p)
        d["stream_url"] = f"/api/v2/queue/{d['id']}/stream" if (rp or raw_p) else ""
        d["thumb_url"] = f"/api/video/thumb/{d['id']}" if (rp or raw_p) else ""
        cal_ts = d.get("scheduled_at") or (d.get("updated_at") if d.get("status") == "POSTED" else None)
        d["scheduled_human"] = _fmt_local_human(cal_ts, ws_tz)
        d["updated_human"] = _fmt_local_human(d.get("updated_at"), ws_tz)
        s_date, s_wd = _fmt_local_date_weekday(cal_ts, ws_tz)
        d["scheduled_date"] = s_date
        d["scheduled_weekday"] = s_wd
        enriched.append(d)

    return {"videos": enriched, "counts": counts, "platform_counts": platform_counts}


@router.post("/queue/{video_id}/mark-posted")
def api_v2_mark_posted(video_id: int):
    init_db()
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Видео не найдено")
    if v.get("status") not in ("MANUAL_READY", "NEEDS_REVIEW", "APPROVED"):
        raise HTTPException(status_code=409, detail="Отметить выложенным можно только готовый ролик")
    update_video(video_id, status="POSTED", error_msg="")
    return {"ok": True}


@router.post("/queue/bulk-approve")
def api_v2_bulk_approve(req: BulkApproveReq):
    init_db()
    from modules.publisher import schedule_video_time

    approved = 0
    for vid_id in req.video_ids:
        v = get_video_by_id(vid_id)
        if not v or v.get("status") != "NEEDS_REVIEW":
            continue
        sched = schedule_video_time(v.get("account_name") or "acc1")
        update_video(vid_id, status="APPROVED", scheduled_at=sched, error_msg="")
        approved += 1
    return {"ok": True, "approved": approved}


@router.post("/queue/{video_id}/approve")
def api_v2_approve_video(video_id: int):
    init_db()
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Видео не найдено")
    if v.get("status") != "NEEDS_REVIEW":
        raise HTTPException(status_code=409, detail="Одобрить в расписание можно только ролик со статусом «На проверке»")
    from modules.publisher import schedule_video_time

    sched = schedule_video_time(v.get("account_name") or "acc1")
    update_video(video_id, status="APPROVED", scheduled_at=sched, error_msg="")
    return {"ok": True, "scheduled_at": sched}


@router.post("/queue/{video_id}/retry")
def api_v2_retry_video(video_id: int):
    init_db()
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Видео не найдено")
    if v.get("status") != "FAILED":
        raise HTTPException(status_code=409, detail="Повторный запуск доступен только для роликов с ошибкой")
    next_status = "APPROVED" if _resolve_existing_media_path(v.get("rendered_path")) else "NEW"
    update_video(video_id, status=next_status, error_msg="")
    return {"ok": True, "status": next_status}


@router.post("/queue/{video_id}/post-now")
def api_v2_post_now(video_id: int):
    init_db()
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Видео не найдено")
    now_iso = datetime.now(timezone.utc).isoformat()
    if not prepare_video_for_immediate_publish(video_id, scheduled_at=now_iso):
        raise HTTPException(status_code=409, detail="Видео не готово к немедленной публикации")
    return {"ok": True, "scheduled_at": now_iso}


@router.post("/queue/{video_id}/resend-tg")
async def api_v2_resend_tg(video_id: int):
    v = await asyncio.to_thread(get_video_by_id, video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Видео не найдено")
    rp = await asyncio.to_thread(_resolve_existing_media_path, v.get("rendered_path"))
    if not rp:
        raise HTTPException(status_code=404, detail="Готовый MP4 файл отсутствует на диске")
    cfg = await asyncio.to_thread(load_config)
    acc = v.get("account_name") or "acc1"
    plat = get_account_platform(acc, cfg)
    from modules.bot_control import send_manual_delivery_to_telegram

    ok = await send_manual_delivery_to_telegram(v, rp, v.get("caption") or "", acc, plat, cfg=cfg)
    if not ok:
        raise HTTPException(status_code=502, detail="Не удалось отправить файл в Telegram (проверьте токен бота и размер < 50 МБ)")
    return {"ok": True}


@router.get("/queue/{video_id}/download")
def api_v2_download_video(video_id: int):
    v = get_video_by_id(video_id)
    if not v or not v.get("rendered_path"):
        raise HTTPException(status_code=404, detail="Файл рендера не найден")
    rp = _resolve_existing_media_path(v["rendered_path"])
    if not rp:
        raise HTTPException(status_code=404, detail="Файл отсутствует или недоступен")
    return FileResponse(str(rp), media_type=_media_mime(rp), filename=f"reels_factory_{video_id}{rp.suffix.lower()}")


@router.get("/queue/{video_id}/stream")
def api_v2_stream_queue_video(video_id: int):
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Видео не найдено")
    p = _resolve_existing_media_path(v.get("rendered_path")) or _resolve_existing_media_path(v.get("raw_path"))
    if not p:
        raise HTTPException(status_code=404, detail="Видеофайл ещё не готов")
    return FileResponse(str(p), media_type=_media_mime(p))


@router.delete("/queue/{video_id}")
def api_v2_delete_video(video_id: int):
    init_db()
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Видео не найдено")
    if v.get("status") == "PUBLISHING":
        raise HTTPException(status_code=409, detail="Нельзя удалить видео во время активной публикации")
    if v.get("source_key"):
        mark_source_seen(v["source_key"])
    for key in ("rendered_path", "raw_path"):
        p = _resolve_existing_media_path(v.get(key))
        if p:
            try:
                p.unlink(missing_ok=True)
                p.with_suffix(".thumb.jpg").unlink(missing_ok=True)
            except Exception:
                pass
    delete_video(video_id)
    return {"ok": True}


@router.post("/queue/purge")
def api_v2_purge_queue(req: PurgeQueueReq):
    init_db()
    cfg = load_config()
    acc = None if (not req.account_name or req.account_name == "all") else req.account_name
    plat = None if (not req.platform or req.platform == "all") else req.platform
    if plat == "manual_tg":
        res = purge_queue_scope(account_name=acc, platform=None, cfg=cfg, statuses=("MANUAL_READY",))
    else:
        res = purge_queue_scope(account_name=acc, platform=plat, cfg=cfg)
    return {"ok": True, "result": res}


@router.post("/upload-mp4")
async def api_v2_upload_mp4(
    file: UploadFile = File(...),
    account_name: str = Form("acc1"),
    caption: str = Form(""),
):
    """Accepts a user MP4 upload from Screen 1 modal with strict size, disk, magic-byte & async-safe guards."""
    try:
        if len(caption or "") > 2200:
            raise HTTPException(status_code=400, detail="Подпись слишком длинная (макс. 2200 символов)")
        await asyncio.to_thread(init_db)
        if not ACCOUNT_KEY_RE.match(account_name):
            raise HTTPException(status_code=400, detail="Некорректное имя аккаунта")
        cfg = await asyncio.to_thread(load_config)
        accounts = cfg.get("accounts") or {}
        if accounts and account_name not in accounts:
            raise HTTPException(status_code=404, detail=f"Аккаунт '{account_name}' не найден")

        ext = Path(file.filename or "clip.mp4").suffix.lower()
        if ext not in (".mp4", ".mov", ".m4v"):
            raise HTTPException(status_code=400, detail="Допустимы только файлы .mp4, .mov, .m4v")

        vol = await asyncio.to_thread(get_volume_breakdown)
        if float(vol.get("free_mb", 0)) < 300.0:
            raise HTTPException(status_code=507, detail="Недостаточно места на диске для загрузки")

        raw_dir = PROJECT_ROOT / "data" / "raw"

        def _prep_dest() -> Path:
            raw_dir.mkdir(parents=True, exist_ok=True)
            return ensure_safe_path_within(raw_dir, raw_dir / f"manual_{uuid.uuid4().hex[:10]}{ext}")

        dest = await asyncio.to_thread(_prep_dest)
        max_bytes = 250 * 1024 * 1024

        def _append_chunk(path: Path, data_bytes: bytes):
            with open(path, "ab") as f:
                f.write(data_bytes)

        total = 0
        try:
            await asyncio.to_thread(dest.write_bytes, b"")
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(status_code=400, detail="Файл больше 250 МБ")
                await asyncio.to_thread(_append_chunk, dest, chunk)
            if total == 0:
                raise HTTPException(status_code=400, detail="Пустой файл")
            valid_sig = await asyncio.to_thread(_has_mp4_mov_signature, dest)
            if not valid_sig:
                raise HTTPException(status_code=400, detail="Файл не является корректным MP4/MOV видео")
        except BaseException:
            await asyncio.to_thread(dest.unlink, missing_ok=True)
            raise

        sha = await asyncio.to_thread(compute_file_sha256, dest)
        plat = get_account_platform(account_name, cfg)

        def _insert_video_sync():
            with DB_WRITE_LOCK:
                with get_db_connection() as conn:
                    vid_id = _add_video_on_conn(
                        conn,
                        source_key=f"manual_up_{uuid.uuid4().hex[:8]}",
                        raw_path=str(dest),
                        account_name=account_name,
                        caption=caption.strip() or None,
                        status="NEW",
                        content_hash=sha,
                        platform=plat,
                    )
                    conn.commit()
                    return vid_id

        vid_id = await asyncio.to_thread(_insert_video_sync)
        return {"ok": True, "video_id": vid_id}
    finally:
        await file.close()


@router.get("/accounts")
def api_v2_list_accounts():
    init_v2_db()
    cfg = load_config()
    sources = list_sources(1)
    accounts = [_safe_account_summary(k, v, cfg, sources) for k, v in (cfg.get("accounts") or {}).items()]
    return {"accounts": accounts}


@router.patch("/accounts/{account_key}")
def api_v2_patch_account(account_key: str, req: AccountPatchReq):
    init_db()
    if not ACCOUNT_KEY_RE.match(account_key):
        raise HTTPException(status_code=400, detail="Некорректный идентификатор аккаунта")
    data = req.model_dump(exclude_none=True)

    with _CONFIG_RMW_LOCK:
        cfg = load_config()
        accounts = cfg.setdefault("accounts", {})
        if account_key not in accounts:
            accounts[account_key] = {}
            init_account(account_key)
        target = accounts[account_key]

        # Validate all fields BEFORE mutating target dictionary
        match_preset = None
        if "preset_key" in data:
            init_v2_db()
            match_preset = next((p for p in list_presets(1) if p.get("preset_key") == data["preset_key"]), None)
            if not match_preset:
                raise HTTPException(status_code=404, detail="Выбранный шаблон Студии не найден")
        new_active_hours = None
        if "active_hours_start" in data or "active_hours_end" in data:
            cur_s, cur_e = _parse_active_hours(target)
            ns = int(data.get("active_hours_start", cur_s))
            ne = int(data.get("active_hours_end", cur_e))
            if ne <= ns:
                raise HTTPException(status_code=400, detail="Час окончания должен быть больше часа начала")
            new_active_hours = f"{ns:02d}:00-{ne:02d}:00"
        cov_rel = None
        clear_cov = False
        if "default_cover" in data:
            raw_dc = str(data.pop("default_cover") or "").strip()
            if raw_dc == "" or raw_dc.lower() in ("авто", "auto"):
                clear_cov = True
            else:
                cov_cand = _resolve_existing_media_path(raw_dc) or _resolve_existing_media_path(f"data/uploads/covers/{Path(raw_dc).name}") or _resolve_existing_media_path(f"assets/samples/covers/{Path(raw_dc).name}")
                if not cov_cand:
                    raise HTTPException(status_code=400, detail="Файл обложки не найден в разрешённых папках")
                cov_rel = str(cov_cand.relative_to(PROJECT_ROOT)).replace("\\", "/")

        if "is_paused" in data:
            paused_flag = bool(data.pop("is_paused"))
            set_account_paused(account_key, paused_flag, reason="Поставлено на паузу вручную" if paused_flag else None)
        if "delivery_mode" in data:
            dm = data["delivery_mode"]
            if dm == "trial_reel":
                target["ig_reel_mode"] = "trial_auto"
            elif dm == "api":
                target["ig_reel_mode"] = "regular"
        if new_active_hours is not None:
            target["active_hours"] = new_active_hours
        if "vk_mode" in data:
            target["vk_upload_mode"] = data["vk_mode"]
        if clear_cov:
            target.pop("cover_path", None)
            target.pop("default_cover", None)
        elif cov_rel is not None:
            target["cover_path"] = cov_rel

        target.update(data)
        if match_preset and match_preset.get("layout_mode") == "circle_bg":
            _apply_circle_preset_to_account_cfg(target, match_preset, preserve_media=True)
        save_config(cfg)
    return {"ok": True, "account": _safe_account_summary(account_key, target, cfg, list_sources(1))}


@router.delete("/accounts/{account_key}")
def api_v2_delete_account(account_key: str):
    init_db()
    if not ACCOUNT_KEY_RE.match(account_key):
        raise HTTPException(status_code=400, detail="Некорректный идентификатор аккаунта")
    cfg = load_config()
    accounts = cfg.get("accounts") or {}
    if account_key not in accounts:
        raise HTTPException(status_code=404, detail="Аккаунт не найден")
    accounts.pop(account_key, None)
    cfg["accounts"] = accounts
    save_config(cfg)
    with DB_WRITE_LOCK:
        with get_db_connection() as conn:
            conn.execute("DELETE FROM accounts_state WHERE account_name = ?", (account_key,))
            conn.execute("DELETE FROM v2_source_targets WHERE account_key = ?", (account_key,))
    return {"ok": True}


@router.post("/accounts/clone-queue")
def api_v2_clone_queue(req: CloneQueueReq):
    init_db()
    if not req.source_account or not req.target_account or req.source_account == req.target_account:
        raise HTTPException(status_code=400, detail="Выберите два разных аккаунта для клонирования")
    cfg = load_config()
    accounts = cfg.get("accounts") or {}
    if req.source_account not in accounts or req.target_account not in accounts:
        raise HTTPException(status_code=404, detail="Указанный аккаунт не найден")
    res = clone_ready_videos_to_account(req.source_account, req.target_account)
    return {"ok": True, "result": res}


@router.post("/accounts/{account_key}/test")
def api_v2_test_account(account_key: str):
    init_db()
    if not ACCOUNT_KEY_RE.match(account_key):
        raise HTTPException(status_code=400, detail="Некорректный ключ аккаунта")
    cfg = load_config()
    accounts = cfg.get("accounts") or {}
    if account_key not in accounts:
        raise HTTPException(status_code=404, detail="Аккаунт не найден")
    acc_cfg = accounts[account_key] or {}
    plat = get_account_platform(account_key, cfg)
    delivery = str(acc_cfg.get("delivery_mode") or "api")
    configured = _check_creds_present(account_key, acc_cfg, cfg)
    is_en = (get_workspace(1).get("locale") or "ru") == "en"
    if delivery == "manual_tg":
        msg = (
            "Manual TG Push active: finished videos are sent directly to your Telegram bot."
            if is_en
            else "Ручной ТГ-пуш активен: готовые ролики отправляются напрямую в вашего Telegram-бота."
        )
    elif configured:
        msg = (
            f"Credentials for {plat.upper()} found and ready."
            if is_en
            else f"Ключи/токены для {plat.upper()} найдены в конфигурации и готовы к публикации."
        )
    else:
        msg = (
            f"No API credentials set for {plat.upper()} ({account_key}) — enable Manual TG without tokens."
            if is_en
            else f"Ключи для {plat.upper()} ({account_key}) пока не настроены — можно включить «Ручной ТГ» без токенов."
        )
    return {"ok": True, "configured": configured, "platform": plat, "delivery_mode": delivery, "message": msg}


def _find_background_path(account: str, filename: str, cfg: Dict[str, Any]) -> Optional[Path]:
    safe_name = Path(filename or "").name
    if not safe_name or not ACCOUNT_KEY_RE.match(account):
        return None
    if Path(safe_name).suffix.lower() not in MEDIA_EXTS:
        return None
    data_bg_root = PROJECT_ROOT / "data" / "uploads" / "backgrounds"
    assets_bg_root = PROJECT_ROOT / "assets" / "backgrounds"
    allowed_roots = (data_bg_root, assets_bg_root)

    candidates = [
        data_bg_root / account / safe_name,
        assets_bg_root / account / safe_name,
    ]
    for cand in candidates:
        for root in allowed_roots:
            try:
                safe = ensure_safe_path_within(root, cand)
                if safe.exists() and safe.is_file() and safe.suffix.lower() in MEDIA_EXTS:
                    return safe
            except ValueError:
                continue
    for p in get_available_backgrounds(account, cfg):
        if p.name == safe_name:
            for root in allowed_roots:
                try:
                    safe = ensure_safe_path_within(root, p)
                    if safe.exists() and safe.is_file() and safe.suffix.lower() in MEDIA_EXTS:
                        return safe
                except ValueError:
                    continue
    return None


def _resolve_satisfying_paths(is_shared: bool, filename: str) -> tuple[Optional[Path], Optional[Path]]:
    fname = Path(str(filename)).name
    if not fname or Path(fname).suffix.lower() not in VIDEO_EXTS:
        return None, None
    base_dir = SATISFYING_DIR if is_shared else SATISFYING_USER_DIR
    try:
        vid = ensure_safe_path_within(base_dir, base_dir / fname)
        jpg = ensure_safe_path_within(base_dir, base_dir / (Path(fname).stem + ".jpg"))
    except ValueError:
        return None, None
    return (vid if vid.exists() and vid.is_file() else None), (jpg if jpg.exists() and jpg.is_file() else None)


@router.get("/assets/satisfying/{asset_id}/stream")
def api_v2_stream_satisfying(asset_id: int):
    init_v2_db()
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT is_system_shared, filename FROM v2_assets WHERE id = ? AND asset_type = 'satisfying_clip' AND (is_system_shared = 1 OR workspace_id = 1)",
            (asset_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Ассет не найден")
    vid, _ = _resolve_satisfying_paths(bool(row[0]), row[1])
    if not vid:
        raise HTTPException(status_code=404, detail="Видеофайл залипалки отсутствует")
    return FileResponse(str(vid), media_type=_media_mime(vid))


@router.get("/assets/satisfying/{asset_id}/thumb")
def api_v2_thumb_satisfying(asset_id: int):
    init_v2_db()
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT is_system_shared, filename FROM v2_assets WHERE id = ? AND asset_type = 'satisfying_clip' AND (is_system_shared = 1 OR workspace_id = 1)",
            (asset_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Ассет не найден")
    _, jpg = _resolve_satisfying_paths(bool(row[0]), row[1])
    if not jpg:
        raise HTTPException(status_code=404, detail="Превью отсутствует")
    return FileResponse(str(jpg), media_type="image/jpeg")


@router.get("/assets/background/{account}/{filename}/stream")
def api_v2_stream_background(account: str, filename: str):
    cfg = load_config()
    p = _find_background_path(account, filename, cfg)
    if not p:
        raise HTTPException(status_code=404, detail="Фон не найден")
    return FileResponse(str(p), media_type=_media_mime(p))


@router.get("/assets/sample-cover/{filename}")
def api_v2_sample_cover(filename: str):
    safe_name = Path(filename or "").name
    if not safe_name or Path(safe_name).suffix.lower() not in IMAGE_EXTS:
        raise HTTPException(status_code=404, detail="Обложка не найдена")
    try:
        p = ensure_safe_path_within(SAMPLES_COVERS_DIR, SAMPLES_COVERS_DIR / safe_name)
    except ValueError:
        raise HTTPException(status_code=403, detail="Недопустимый путь")
    if p.exists() and p.is_file():
        return FileResponse(str(p), media_type=_media_mime(p))
    raise HTTPException(status_code=404, detail="Обложка не найдена")


@router.get("/assets/sample-circle")
def api_v2_sample_circle():
    for p in (
        PROJECT_ROOT / "data" / "uploads" / "preview_circle.mp4",
        PROJECT_ROOT / "assets" / "samples" / "test_circle.mp4",
    ):
        if p.exists() and p.is_file():
            return FileResponse(str(p), media_type="video/mp4")
    raise HTTPException(status_code=404, detail="Образец кружка не найден")


@router.get("/assets")
def api_v2_list_assets(kind: Optional[str] = None, account_name: Optional[str] = None):
    init_v2_db()
    ensure_data_dirs()
    cfg = load_config()
    db_assets = list_v2_assets(1, asset_type=kind)

    accounts = list((cfg.get("accounts") or {}).keys())
    target_acc = account_name if (account_name and ACCOUNT_KEY_RE.match(account_name)) else (accounts[0] if accounts else "acc1")
    bg_paths = get_available_backgrounds(target_acc, cfg)
    from urllib.parse import quote

    bgs = []
    for p in bg_paths:
        is_vid = p.suffix.lower() in VIDEO_EXTS
        bgs.append(
            {
                "filename": p.name,
                "account": target_acc,
                "size_bytes": p.stat().st_size if p.exists() else 0,
                "is_video": is_vid,
                "thumb_url": f"/api/preview/background/{quote(target_acc)}/{quote(p.name)}",
                "stream_url": f"/api/v2/assets/background/{quote(target_acc)}/{quote(p.name)}/stream",
            }
        )

    music_paths = get_available_music()
    music = [
        {
            "filename": p.name,
            "size_bytes": p.stat().st_size if p.exists() else 0,
            "stream_url": f"/api/preview/music/{quote(p.name)}",
        }
        for p in music_paths
    ]

    covers = []
    seen_cov = set()
    def_cov_val = str(cfg.get("default_cover") or (cfg.get("paths") or {}).get("default_cover") or "")
    def_cov_name = Path(def_cov_val).name
    for d, is_sample in ((COVERS_DIR, False), (ASSETS_COVERS_DIR, False), (SAMPLES_COVERS_DIR, True)):
        if d.exists():
            for p in sorted(d.iterdir()):
                if p.is_file() and p.suffix.lower() in IMAGE_EXTS and p.name not in seen_cov:
                    seen_cov.add(p.name)
                    covers.append(
                        {
                            "filename": p.name,
                            "rel_path": str(p.relative_to(PROJECT_ROOT)).replace("\\", "/"),
                            "size_bytes": p.stat().st_size,
                            "is_sample": is_sample,
                            "is_default": p.name == def_cov_name and bool(def_cov_name),
                            "thumb_url": (f"/api/v2/assets/sample-cover/{quote(p.name)}" if is_sample else f"/api/preview/cover/{quote(p.name)}"),
                        }
                    )

    satisfying = []
    for a in db_assets:
        if a["asset_type"] != "satisfying_clip":
            continue
        item = dict(a)
        vid, jpg = _resolve_satisfying_paths(bool(a["is_system_shared"]), str(a["filename"]))
        item["has_video"] = vid is not None
        item["has_thumb"] = jpg is not None
        item["stream_url"] = f"/api/v2/assets/satisfying/{a['id']}/stream" if vid else ""
        item["thumb_url"] = f"/api/v2/assets/satisfying/{a['id']}/thumb" if jpg else ""
        satisfying.append(item)

    return {"satisfying": satisfying, "backgrounds": bgs, "target_account": target_acc, "music": music, "covers": covers}


@router.post("/assets/satisfying/upload")
async def api_v2_upload_satisfying(file: UploadFile = File(...), category: str = Form("Мои клипы")):
    try:
        ext = Path(file.filename or "clip.mp4").suffix.lower()
        if ext not in (".mp4", ".mov", ".m4v"):
            raise HTTPException(status_code=400, detail="Только .mp4 / .mov / .m4v")
        vol = await asyncio.to_thread(get_volume_breakdown)
        if float(vol.get("free_mb", 0)) < 150.0:
            raise HTTPException(status_code=507, detail="Недостаточно свободного места на диске")

        def _prep_sat_dest() -> Path:
            SATISFYING_USER_DIR.mkdir(parents=True, exist_ok=True)
            return ensure_safe_path_within(SATISFYING_USER_DIR, SATISFYING_USER_DIR / f"user_{uuid.uuid4().hex[:10]}{ext}")

        dest = await asyncio.to_thread(_prep_sat_dest)
        max_bytes = 120 * 1024 * 1024

        def _append_sat(path: Path, data_bytes: bytes):
            with open(path, "ab") as f:
                f.write(data_bytes)

        total = 0
        try:
            await asyncio.to_thread(dest.write_bytes, b"")
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(status_code=400, detail="Максимальный размер файла 120 МБ")
                await asyncio.to_thread(_append_sat, dest, chunk)
            if total == 0:
                raise HTTPException(status_code=400, detail="Пустой файл")
            valid_sig = await asyncio.to_thread(_has_mp4_mov_signature, dest)
            if not valid_sig:
                raise HTTPException(status_code=400, detail="Файл не является корректным MP4/MOV видео")
        except BaseException:
            await asyncio.to_thread(dest.unlink, missing_ok=True)
            raise

        await asyncio.to_thread(init_v2_db)
        now = datetime.now(timezone.utc).isoformat()
        disp = Path(file.filename or dest.name).stem[:40]
        ff_bin = get_ffmpeg_bin()

        def _extract_thumb_sync():
            import subprocess
            jpg_path = dest.with_suffix(".jpg")
            try:
                subprocess.run(
                    [ff_bin, "-y", "-i", str(dest), "-ss", "00:00:00.5", "-vframes", "1", "-q:v", "5", str(jpg_path)],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=12,
                )
            except Exception:
                pass

        await asyncio.to_thread(_extract_thumb_sync)

        def _insert_sat_sync():
            with DB_WRITE_LOCK:
                with get_db_connection() as conn:
                    cur = conn.execute(
                        """
                        INSERT INTO v2_assets (
                            workspace_id, is_system_shared, asset_type, category,
                            display_name, filename, storage_key, size_bytes, duration_s, created_at
                        ) VALUES (1, 0, 'satisfying_clip', ?, ?, ?, ?, ?, 60.0, ?)
                        """,
                        (category[:32], disp, dest.name, str(dest), total, now),
                    )
                    return cur.lastrowid

        aid = await asyncio.to_thread(_insert_sat_sync)
        return {"ok": True, "asset_id": aid, "filename": dest.name}
    finally:
        await file.close()


@router.delete("/assets/satisfying/{asset_id}")
def api_v2_delete_satisfying(asset_id: int):
    init_v2_db()
    vid_path: Optional[Path] = None
    jpg_path: Optional[Path] = None
    with DB_WRITE_LOCK:
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT is_system_shared, filename FROM v2_assets WHERE id = ? AND workspace_id = 1 AND asset_type = 'satisfying_clip'",
                (asset_id,),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Ассет не найден")
            if row[0]:
                raise HTTPException(status_code=403, detail="Системные общие клипы нельзя удалить")
            vid_path, jpg_path = _resolve_satisfying_paths(False, row[1])
            conn.execute("DELETE FROM v2_assets WHERE id = ? AND workspace_id = 1", (asset_id,))
    if vid_path and vid_path.exists() and vid_path.is_file():
        vid_path.unlink(missing_ok=True)
    if jpg_path and jpg_path.exists() and jpg_path.is_file():
        jpg_path.unlink(missing_ok=True)
    return {"ok": True}


@router.get("/assets/sample-frame/{name}")
def api_v2_sample_frame(name: str):
    """Serves bundled 16:9 sample preview images for Studio Stream / Podcast modes."""
    allowed = {
        "sample_stream_16x9.jpg": PROJECT_ROOT / "assets" / "samples" / "sample_stream_16x9.jpg",
        "sample_podcast_16x9.jpg": PROJECT_ROOT / "assets" / "samples" / "sample_podcast_16x9.jpg",
        "test_circle.jpg": PROJECT_ROOT / "assets" / "samples" / "test_circle.jpg",
    }
    p = allowed.get(name)
    if not p or not p.exists():
        raise HTTPException(status_code=404, detail="Сэмпл-кадр не найден")
    return FileResponse(p, media_type="image/jpeg")


BANNERS_UPLOAD_DIR = PROJECT_ROOT / "data" / "uploads" / "banners"


def _clear_studio_banner_cache() -> None:
    cache_dir = PROJECT_ROOT / "data" / "studio_cache"
    if not cache_dir.exists():
        return
    for cf in cache_dir.glob("*banner*"):
        try:
            if cf.is_file():
                cf.unlink(missing_ok=True)
        except OSError:
            pass
    for cf in cache_dir.glob("alpha_*"):
        try:
            if cf.is_file():
                cf.unlink(missing_ok=True)
        except OSError:
            pass


@router.get("/assets/banners")
def api_v2_get_banners():
    cfg = load_config()
    paths_cfg = cfg.get("paths") or {}
    custom_str = str(paths_cfg.get("banner_custom") or "").strip()
    custom_p = _resolve_existing_media_path(custom_str) if custom_str else None
    default_alpha = PROJECT_ROOT / "assets" / "banner_alpha.mov"
    active_name = custom_p.name if custom_p else (default_alpha.name if default_alpha.exists() else "banner_test_preview.png")
    return {
        "is_custom": bool(custom_p),
        "active_name": active_name,
        "preview_url": "/api/preview/banner-frame",
        "slides": [2.0, 28.0, 55.0],
    }


@router.post("/assets/banner/upload")
async def api_v2_upload_banner(file: UploadFile = File(...)):
    """Atomically validates and uploads a custom top banner (.png, .webp, .jpg, .mp4, .mov) without losing old file on error."""
    try:
        ext = Path(file.filename or "banner.png").suffix.lower()
        if ext not in (".png", ".webp", ".jpg", ".jpeg", ".mp4", ".mov", ".m4v"):
            raise HTTPException(status_code=400, detail="Поддерживаются .png, .webp, .jpg, .mp4, .mov")
        vol = await asyncio.to_thread(get_volume_breakdown)
        if float(vol.get("free_mb", 0)) < 120.0:
            raise HTTPException(status_code=507, detail="Недостаточно свободного места на диске")

        uid = uuid.uuid4().hex[:8]

        def _prep_staging() -> tuple[Path, Path]:
            BANNERS_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            tmp_p = ensure_safe_path_within(
                BANNERS_UPLOAD_DIR,
                BANNERS_UPLOAD_DIR / f".tmp_banner_{uid}{ext}",
            )
            fin_p = ensure_safe_path_within(
                BANNERS_UPLOAD_DIR,
                BANNERS_UPLOAD_DIR / f"custom_banner_{uid}{ext}",
            )
            return tmp_p, fin_p

        tmp_dest, final_dest = await asyncio.to_thread(_prep_staging)
        max_bytes = 50 * 1024 * 1024

        def _append_chunk(p: Path, b: bytes):
            with open(p, "ab") as f:
                f.write(b)

        total = 0
        try:
            await asyncio.to_thread(tmp_dest.write_bytes, b"")
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(status_code=400, detail="Максимальный размер баннера — 50 МБ")
                await asyncio.to_thread(_append_chunk, tmp_dest, chunk)
            if total == 0:
                raise HTTPException(status_code=400, detail="Пустой файл")

            if ext in (".mp4", ".mov", ".m4v"):
                if not await asyncio.to_thread(_has_mp4_mov_signature, tmp_dest):
                    raise HTTPException(status_code=400, detail="Файл не является корректным MP4/MOV видео")

                def _check_video_stream() -> bool:
                    try:
                        import cv2
                        cap = cv2.VideoCapture(str(tmp_dest))
                        ok = cap.isOpened()
                        ret, frame = cap.read() if ok else (False, None)
                        cap.release()
                        return bool(ok and ret and frame is not None)
                    except Exception:
                        return False

                if not await asyncio.to_thread(_check_video_stream):
                    raise HTTPException(status_code=400, detail="В файле не найден корректный видео-поток")
            else:
                def _verify_img():
                    from PIL import Image
                    with Image.open(tmp_dest) as im:
                        if im.format not in ("PNG", "JPEG", "WEBP"):
                            raise ValueError("Unsupported format")
                        w, h = im.size
                        if max(w, h) > 2560:
                            raise ValueError("Image resolution exceeds 2560px")
                        im.load()

                try:
                    await asyncio.to_thread(_verify_img)
                except ValueError as ve:
                    raise HTTPException(status_code=400, detail=f"Ошибка изображения: {ve}")
                except Exception:
                    raise HTTPException(status_code=400, detail="Файл изображения повреждён или не является PNG/JPG/WebP")

            # Commit staged file BEFORE replacing active config and BEFORE removing previous custom banners
            await asyncio.to_thread(os.replace, tmp_dest, final_dest)
        except BaseException:
            await asyncio.to_thread(tmp_dest.unlink, missing_ok=True)
            raise

        try:
            rel = str(final_dest.relative_to(PROJECT_ROOT)).replace("\\", "/")
        except ValueError:
            rel = str(final_dest)

        def _save_banner_cfg():
            with _CONFIG_RMW_LOCK:
                cfg = load_config()
                paths_cfg = cfg.setdefault("paths", {})
                paths_cfg["banner_custom"] = rel
                save_config(cfg)
            for old in BANNERS_UPLOAD_DIR.glob("custom_banner_*"):
                if old.is_file() and old.resolve() != final_dest.resolve():
                    try:
                        old.unlink(missing_ok=True)
                    except OSError:
                        pass
            _clear_studio_banner_cache()

        await asyncio.to_thread(_save_banner_cfg)
        return {"ok": True, "filename": final_dest.name, "rel_path": rel, "preview_url": "/api/preview/banner-frame"}
    finally:
        await file.close()


@router.post("/assets/banner/reset")
def api_v2_reset_banner():
    with _CONFIG_RMW_LOCK:
        cfg = load_config()
        paths_cfg = cfg.setdefault("paths", {})
        paths_cfg.pop("banner_custom", None)
        save_config(cfg)
    if BANNERS_UPLOAD_DIR.exists():
        for old in BANNERS_UPLOAD_DIR.glob("custom_banner_*"):
            try:
                if old.is_file():
                    old.unlink(missing_ok=True)
            except OSError:
                pass
    _clear_studio_banner_cache()
    return {"ok": True, "active_name": "banner_alpha.mov", "preview_url": "/api/preview/banner-frame"}


@router.get("/settings")
def api_v2_get_settings():
    init_v2_db()
    ws = get_workspace(1)
    ws["groq_api_key_set"] = 1 if os.getenv("GROQ_API_KEY") else 0
    ws["gemini_api_key_set"] = 1 if os.getenv("GEMINI_API_KEY") else 0
    cfg = load_config()
    accounts_cnt = len(cfg.get("accounts") or {})
    vol = get_volume_breakdown()
    used_gb = round(float(vol.get("used_mb", 0)) / 1024.0, 2)
    quota_gb = max(0.5, round(float(vol.get("total_mb", 500)) / 1024.0, 2))
    with get_db_connection() as conn:
        asr_row = conn.execute(
            "SELECT COALESCE(SUM(asr_seconds_used), 0) FROM v2_workspace_usage_daily WHERE workspace_id = 1"
        ).fetchone()
        personal_row = conn.execute(
            "SELECT COALESCE(SUM(size_bytes), 0) FROM v2_assets WHERE workspace_id = 1 AND is_system_shared = 0"
        ).fetchone()
    asr_min_used = round(float(asr_row[0] if asr_row else 0) / 60.0, 1)
    asr_min_limit = max(1, round(float(ws.get("asr_seconds_quota_month", 7200)) / 60.0))
    personal_mb_used = round(float(personal_row[0] if personal_row else 0) / (1024 * 1024), 1)
    personal_mb_limit = max(100, round(float(ws.get("storage_bytes_quota", 2147483648)) / (1024 * 1024)))

    logs: List[Dict[str, str]] = []
    if LOG_FILE_PATH.exists():
        try:
            lines = LOG_FILE_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()[-40:]
            for line in reversed(lines):
                lvl = "ERROR" if "[ERROR]" in line else ("WARN" if "[WARNING]" in line or "[WARN]" in line else "INFO")
                logs.append({"level": lvl, "line": redact_secrets(line)})
        except Exception:
            pass
    if not logs:
        logs = [
            {"level": "INFO", "line": "Система: воркеры готовы к работе (CPU libx264)"},
            {"level": "INFO", "line": "Хранилище: диск проверен и готов"},
        ]
    return {
        "workspace": ws,
        "r2_configured": bool(is_r2_configured()),
        "bot_configured": bool(is_bot_configured()),
        "quotas": {
            "accounts_used": accounts_cnt,
            "accounts_limit": 5,
            "asr_minutes_used": asr_min_used,
            "asr_minutes_limit": asr_min_limit,
            "personal_mb_used": personal_mb_used,
            "personal_mb_limit": personal_mb_limit,
            "plan_tier": ws.get("plan_tier") or "starter",
        },
        "storage": {"used_gb": used_gb, "quota_gb": quota_gb, "breakdown": vol},
        "logs": logs,
    }


@router.patch("/settings/workspace")
def api_v2_update_workspace(req: WorkspaceUpdateReq):
    ws = update_workspace(1, req.model_dump(exclude_none=True))
    return {"ok": True, "workspace": ws}


@router.post("/settings/cleanup-cache")
def api_v2_cleanup_cache():
    cleaned = cleanup_volume_storage(force=True)
    return {"ok": True, "cleaned": cleaned, "breakdown": get_volume_breakdown()}
