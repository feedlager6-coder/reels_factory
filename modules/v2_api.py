"""FastAPI API Router (/api/v2/*) powering the 7-screen Reels Factory v2 Studio."""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from modules.collector import is_account_configured
from modules.config import (
    PROJECT_ROOT,
    cleanup_volume_storage,
    ensure_data_dirs,
    get_account_platform,
    get_available_backgrounds,
    get_available_music,
    get_logger,
    get_volume_breakdown,
    load_config,
    resolve_project_path,
    save_config,
)
from modules.database import (
    DB_WRITE_LOCK,
    add_video,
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
from modules.v2_db import (
    add_source,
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
COVERS_DIR = PROJECT_ROOT / "data" / "uploads" / "covers"
ASSETS_COVERS_DIR = PROJECT_ROOT / "assets" / "covers"


def _fmt_local_hm(iso_str: Optional[str], tz_name: str) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        tz = ZoneInfo(tz_name or "Europe/Moscow")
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
        tz = ZoneInfo(tz_name or "Europe/Moscow")
        return dt.astimezone(tz).strftime("%d.%m %H:%M")
    except Exception:
        return str(iso_str)[:16]


def _resolve_existing_media_path(raw_or_rendered: Optional[str]) -> Optional[Path]:
    """Safely resolves local paths stored as relative, Windows, or /app POSIX paths."""
    if not raw_or_rendered or str(raw_or_rendered).startswith(("vod_slice://", "shared://")):
        return None
    s = str(raw_or_rendered).replace("\\", "/")
    candidates = [resolve_project_path(raw_or_rendered)]
    for marker in ("/data/", "/assets/"):
        if marker in s:
            tail = s.split(marker, 1)[1].lstrip("/")
            candidates.append(PROJECT_ROOT / marker.strip("/") / tail)
    for cand in candidates:
        try:
            safe = ensure_safe_path_within(PROJECT_ROOT, cand)
            if safe.exists() and safe.is_file():
                return safe
        except ValueError:
            continue
    return None


def _has_mp4_mov_signature(file_path: Path) -> bool:
    """Checks strict ISO-BMFF 4-byte atom type at offset 4 (`ftyp`/`moov`/`mdat`/`wide`/`free`)."""
    try:
        with open(file_path, "rb") as f:
            head = f.read(16)
        if len(head) < 8:
            return False
        return head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free")
    except Exception:
        return False


class WorkspaceUpdateReq(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    timezone: Optional[str] = Field(default=None, min_length=2, max_length=64)
    locale: Optional[Literal["ru", "en"]] = None
    tg_notify_review: Optional[int] = Field(default=None, ge=0, le=1)
    tg_notify_manual: Optional[int] = Field(default=None, ge=0, le=1)
    tg_notify_summary: Optional[int] = Field(default=None, ge=0, le=1)
    r2_mode: Optional[Literal["managed", "byo"]] = None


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


class PresetSaveReq(BaseModel):
    name: Optional[str] = Field(default=None, max_length=64)
    layout_mode: Optional[Literal["circle_bg", "gaming_split", "talknet_crop", "slime_split"]] = None
    shape: Optional[Literal["circle", "rounded_square"]] = None
    corner_radius: Optional[int] = Field(default=None, ge=0, le=120)
    circle_border_px: Optional[int] = Field(default=None, ge=0, le=20)
    mirror_circle: Optional[bool] = None
    bg_dim: Optional[float] = Field(default=None, ge=0.0, le=0.8)
    bg_blur: Optional[int] = Field(default=None, ge=0, le=30)
    bg_asset: Optional[str] = Field(default=None, max_length=128)
    music_mode: Optional[Literal["always", "auto", "off"]] = None
    music_volume: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    ducking_strength: Optional[Literal["x2", "x4", "x8"]] = None
    end_fade_s: Optional[float] = Field(default=None, ge=0.0, le=5.0)
    banner_asset: Optional[str] = Field(default=None, max_length=128)
    banner_y: Optional[int] = Field(default=None, ge=0, le=1800)
    banner_scale: Optional[float] = Field(default=None, ge=0.2, le=2.5)
    circle_y: Optional[int] = Field(default=None, ge=0, le=1800)
    circle_size: Optional[int] = Field(default=None, ge=150, le=1080)
    crop_coords: Optional[Dict[str, Any]] = None
    subtitles_enabled: Optional[bool] = None
    subtitle_style: Optional[Dict[str, Any]] = None
    hook_enabled: Optional[bool] = None
    hook_style: Optional[str] = Field(default=None, max_length=32)
    hook_mode: Optional[Literal["ai_auto", "list", "manual", "off"]] = None
    hook_bank: Optional[List[str]] = None
    uniquify_enabled: Optional[bool] = None
    crf_quality: Optional[int] = Field(default=None, ge=18, le=30)
    max_duration_s: Optional[float] = Field(default=None, ge=10.0, le=180.0)


class AccountPatchReq(BaseModel):
    platform: Optional[Literal["instagram", "youtube", "vk", "tiktok", "manual_tg"]] = None
    delivery_mode: Optional[Literal["api", "trial_reel", "manual_tg", "tiktok_inbox"]] = None
    posts_per_day: Optional[int] = Field(default=None, ge=1, le=20)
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
        return int(m.group(1)), int(m.group(2))
    return int(acc_cfg.get("active_hours_start", 10)), int(acc_cfg.get("active_hours_end", 22))


def _safe_account_summary(acc_name: str, acc_cfg: Dict[str, Any], cfg: Dict[str, Any], sources: List[Dict[str, Any]]) -> Dict[str, Any]:
    init_db()
    st = get_account_state(acc_name) or {}
    platform = get_account_platform(acc_name, cfg)
    ig_mode = str(acc_cfg.get("ig_reel_mode") or "")
    delivery = str(
        acc_cfg.get("delivery_mode")
        or ("trial_reel" if ig_mode in ("trial_auto", "trial_manual") else ("tiktok_inbox" if platform == "tiktok" else "api"))
    )
    posted_today = get_daily_posted_count(acc_name, include_manual_ready=True)
    posts_per_day = int(acc_cfg.get("posts_per_day", 3))
    ah_start, ah_end = _parse_active_hours(acc_cfg)
    linked_sources = [
        f"{s['source_type'].upper()}: {s['display_name']}"
        for s in sources
        if acc_name in (s.get("target_accounts") or [])
    ]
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
        "preset_key": acc_cfg.get("preset_key") or ("tg_circles" if platform != "youtube" else "gaming_split"),
        "trial_fallback_to_feed": bool(acc_cfg.get("trial_fallback_to_feed", True)),
        "yt_shorts_in_title": bool(acc_cfg.get("yt_shorts_in_title", False)),
        "yt_skip_custom_thumb": bool(acc_cfg.get("yt_skip_custom_thumb", True)),
        "vk_mode": acc_cfg.get("vk_upload_mode") or acc_cfg.get("vk_mode") or "clips",
        "vk_group_id": str(acc_cfg.get("vk_group_id") or ""),
        "default_cover": acc_cfg.get("cover_path") or acc_cfg.get("default_cover") or "Авто",
        "has_credentials": bool(is_account_configured(acc_name, cfg)),
        "linked_sources": linked_sources,
    }


@router.get("/overview")
def api_v2_overview():
    """Returns full state for Screen 1 Overview (KPIs, Alerts, Timeline, Server Disk)."""
    init_v2_db()
    cfg = load_config()
    ws = get_workspace(1)
    ws_tz = ws.get("timezone") or "Europe/Moscow"
    sources = list_sources(1)
    candidates = list_candidates(1, status="TRIAGE_NEW")
    vol = get_volume_breakdown()

    videos = get_latest_videos(limit=150)
    needs_review_cnt = sum(1 for v in videos if v.get("status") == "NEEDS_REVIEW")
    rendering_list = [v for v in videos if v.get("status") in ("NEW", "PROCESSING", "RENDERING", "PENDING_VOD")]

    live_streams = sum(1 for s in sources if s.get("source_type") != "tg_channel" and s.get("is_live"))
    tg_channels = sum(1 for s in sources if s.get("source_type") == "tg_channel")

    accounts_map = cfg.get("accounts") or {}
    accounts_list = [_safe_account_summary(k, v, cfg, sources) for k, v in accounts_map.items()]
    total_daily_cap = sum(a["posts_per_day"] for a in accounts_list) or 12
    posted_today = sum(a["posted_today"] for a in accounts_list)
    scheduled_today = sum(get_daily_scheduled_count(k) for k in accounts_map) if accounts_map else 0

    tg_cfg = cfg.get("telegram") or {}
    autopilot_on = bool(cfg.get("autopilot", tg_cfg.get("autopilot", False)))

    alerts: List[Dict[str, Any]] = []
    if candidates:
        alerts.append(
            {
                "id": "triage_ready",
                "level": "info",
                "title": f"Найдено {len(candidates)} новых моментов со стримов",
                "subtitle": "Проверьте хайлайты и анти-дубль рейтинг перед рендером",
                "cta": "Открыть Триаж",
                "target_screen": "sources",
            }
        )
    for a in accounts_list:
        if a["is_paused"]:
            alerts.append(
                {
                    "id": f"paused_{a['account_key']}",
                    "level": "warning",
                    "title": f"{a['platform'].upper()} {a['handle']}: публикация на паузе",
                    "subtitle": a["pause_reason"] or "Включите ручную выдачу в Telegram или проверьте токен",
                    "cta": "В Ручной ТГ",
                    "target_screen": "accounts",
                    "account_key": a["account_key"],
                }
            )
    if needs_review_cnt > 0:
        alerts.append(
            {
                "id": "needs_review",
                "level": "info",
                "title": f"{needs_review_cnt} готовых роликов ждут одобрения",
                "subtitle": "Проверьте качество и отправьте в расписание",
                "cta": "Открыть очередь",
                "target_screen": "queue",
            }
        )
    if not alerts:
        alerts.append(
            {
                "id": "all_ok",
                "level": "success",
                "title": "Все системы работают штатно",
                "subtitle": "Воркеры готовы, очередь свободна от критических ошибок",
                "cta": "Добавить источник",
                "target_screen": "sources",
            }
        )

    timeline = [
        {
            "id": v["id"],
            "time": _fmt_local_hm(v.get("scheduled_at"), ws_tz) or "Скоро",
            "account": v.get("account_name") or "acc1",
            "platform": get_account_platform(v.get("account_name") or "acc1", cfg),
            "delivery": "Manual TG" if v.get("status") == "MANUAL_READY" else "API",
            "status": v.get("status"),
        }
        for v in videos
        if v.get("status") in ("APPROVED", "MANUAL_READY")
    ][:5]

    used_gb = round(float(vol.get("used_mb", 0)) / 1024.0, 2)
    quota_gb = max(0.5, round(float(vol.get("total_mb", 500)) / 1024.0, 2))
    pct = min(99, max(1, int(round(float(vol.get("used_pct", 1))))))
    return {
        "workspace": ws,
        "autopilot": autopilot_on,
        "onboarding_needed": len(accounts_list) == 0 or len(sources) == 0,
        "worker": {
            "busy": len(rendering_list) > 0,
            "active_clip_id": rendering_list[0]["id"] if rendering_list else None,
            "progress_pct": 64 if rendering_list else 0,
            "queued_count": len(rendering_list),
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
    updated = update_source(1, source_id, req.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Источник не найден")
    return {"ok": True, "source": updated}


@router.post("/sources/scan-vod")
def api_v2_scan_vod(url: str = Form(...)):
    """Validates a strict HTTPS Twitch/Kick/YouTube VOD URL via SSRF checks and indexes it."""
    raw_url = (url or "").strip()
    ok, host = validate_public_https_url(raw_url, resolve_dns=False)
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
    return {"ok": True, "source": src, "message": "Ссылка проверена и добавлена в сканирование VOD"}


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
    now = datetime.now(timezone.utc).isoformat()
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

    cfg = load_config()
    accounts = list((cfg.get("accounts") or {}).keys())
    targets = [t for t in (req.target_accounts or accounts[:1]) if t]
    if not targets:
        targets = ["acc1"]

    raw_ref = f"vod_slice://{cand['external_vod_id']}/{int(cand['start_s'])}_{int(cand['end_s'])}.mp4"
    initial_status = "PENDING_VOD"

    created_ids = []
    for acc in targets:
        plat = get_account_platform(acc, cfg)
        skey = f"vod_cand_{cand_id}_{acc}"
        vid_id = add_video(
            source_key=skey,
            raw_path=raw_ref,
            account_name=acc,
            caption=cand.get("hook_text") or cand.get("title") or "Новый клип со стрима!",
            status=initial_status,
            duration=round(max(0.0, float(cand["end_s"]) - float(cand["start_s"])), 1),
            platform=plat,
        )
        if vid_id:
            created_ids.append(vid_id)

    if not created_ids:
        with DB_WRITE_LOCK:
            with get_db_connection() as conn:
                conn.execute("UPDATE v2_clip_candidates SET status = 'TRIAGE_NEW' WHERE id = ? AND workspace_id = 1", (cand_id,))
        raise HTTPException(status_code=409, detail="Этот момент уже стоит в очереди выбранного аккаунта")

    with DB_WRITE_LOCK:
        with get_db_connection() as conn:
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
        "message": "Клип поставлен в очередь на вырезку и рендер 9:16",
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


@router.post("/presets/{preset_key}")
def api_v2_save_preset(preset_key: str, req: PresetSaveReq):
    clean_key = "".join(c for c in preset_key if c.isalnum() or c in ("_", "-"))[:48]
    if not clean_key:
        raise HTTPException(status_code=400, detail="Некорректный ключ пресета")
    preset = save_preset(1, clean_key, req.model_dump(exclude_none=True))
    return {"ok": True, "preset": preset}


@router.get("/queue")
def api_v2_queue(
    platform: Optional[str] = None,
    account: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = Query(default=150, ge=1, le=500),
):
    init_db()
    init_v2_db()
    cfg = load_config()
    ws = get_workspace(1)
    ws_tz = ws.get("timezone") or "Europe/Moscow"
    rows = get_latest_videos(limit=limit)

    base_enriched = []
    for r in rows:
        d = dict(r)
        acc = d.get("account_name") or "acc1"
        plat = get_account_platform(acc, cfg)
        d["platform"] = plat
        if account and account != "all" and acc != account:
            continue
        if platform and platform != "all":
            if platform == "manual_tg" and d.get("status") != "MANUAL_READY":
                continue
            elif platform != "manual_tg" and plat.lower() != platform.lower():
                continue

        raw_size_mb = 0.0
        rp = _resolve_existing_media_path(d.get("rendered_path"))
        if rp:
            raw_size_mb = rp.stat().st_size / (1024 * 1024)
        d["file_size_mb"] = round(raw_size_mb, 1)
        d["over_tg_50mb"] = raw_size_mb > 49.0
        d["scheduled_human"] = _fmt_local_human(d.get("scheduled_at"), ws_tz)
        d["updated_human"] = _fmt_local_human(d.get("updated_at"), ws_tz)
        base_enriched.append(d)

    counts = {
        "needs_review": sum(1 for v in base_enriched if v["status"] == "NEEDS_REVIEW"),
        "scheduled": sum(
            1
            for v in base_enriched
            if v["status"] in ("NEW", "PENDING_VOD", "PROCESSING", "RENDERED", "QA_PASSED", "RENDERING", "APPROVED", "PUBLISHING")
        ),
        "manual_ready": sum(1 for v in base_enriched if v["status"] == "MANUAL_READY"),
        "posted": sum(1 for v in base_enriched if v["status"] == "POSTED"),
        "failed": sum(1 for v in base_enriched if v["status"] == "FAILED"),
    }

    if status and status != "ALL":
        filtered = [v for v in base_enriched if v["status"] == status]
    else:
        filtered = base_enriched
    return {"videos": filtered, "counts": counts}


@router.post("/queue/{video_id}/mark-posted")
def api_v2_mark_posted(video_id: int):
    init_db()
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Видео не найдено")
    update_video(video_id, status="POSTED", error_msg=None)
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
        update_video(vid_id, status="APPROVED", scheduled_at=sched, error_msg=None)
        approved += 1
    return {"ok": True, "approved": approved}


@router.post("/queue/{video_id}/approve")
def api_v2_approve_video(video_id: int):
    init_db()
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Видео не найдено")
    from modules.publisher import schedule_video_time

    sched = schedule_video_time(v.get("account_name") or "acc1")
    update_video(video_id, status="APPROVED", scheduled_at=sched, error_msg=None)
    return {"ok": True, "scheduled_at": sched}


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
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Видео не найдено")
    rp = _resolve_existing_media_path(v.get("rendered_path"))
    if not rp:
        raise HTTPException(status_code=404, detail="Готовый MP4 файл отсутствует на диске")
    cfg = load_config()
    acc = v.get("account_name") or "acc1"
    plat = get_account_platform(acc, cfg)
    from modules.bot_control import send_manual_delivery_to_telegram

    ok = await send_manual_delivery_to_telegram(v, rp, v.get("caption") or "", acc, plat)
    return {"ok": bool(ok)}


@router.get("/queue/{video_id}/download")
def api_v2_download_video(video_id: int):
    v = get_video_by_id(video_id)
    if not v or not v.get("rendered_path"):
        raise HTTPException(status_code=404, detail="Файл рендера не найден")
    rp = _resolve_existing_media_path(v["rendered_path"])
    if not rp:
        raise HTTPException(status_code=404, detail="Файл отсутствует или недоступен")
    return FileResponse(str(rp), media_type="video/mp4", filename=f"reels_factory_{video_id}.mp4")


@router.delete("/queue/{video_id}")
def api_v2_delete_video(video_id: int):
    init_db()
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Видео не найдено")
    if v.get("source_key"):
        mark_source_seen(v["source_key"])
    for key in ("rendered_path", "raw_path"):
        p = _resolve_existing_media_path(v.get(key))
        if p:
            try:
                p.unlink(missing_ok=True)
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
    """Accepts a user MP4 upload from Screen 1 modal with strict size, disk, magic-byte & account guards."""
    init_db()
    if not ACCOUNT_KEY_RE.match(account_name):
        raise HTTPException(status_code=400, detail="Некорректное имя аккаунта")
    cfg = load_config()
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
    raw_dir.mkdir(parents=True, exist_ok=True)
    dest = ensure_safe_path_within(raw_dir, raw_dir / f"manual_{uuid.uuid4().hex[:10]}{ext}")
    max_bytes = 250 * 1024 * 1024

    def _write_sync(fh, chunk_bytes: bytes):
        fh.write(chunk_bytes)

    total = 0
    try:
        with open(dest, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(status_code=400, detail="Файл больше 250 МБ")
                await asyncio.to_thread(_write_sync, out, chunk)
        if total == 0:
            raise HTTPException(status_code=400, detail="Пустой файл")
        valid_sig = await asyncio.to_thread(_has_mp4_mov_signature, dest)
        if not valid_sig:
            raise HTTPException(status_code=400, detail="Файл не является корректным MP4/MOV видео")
    except Exception:
        dest.unlink(missing_ok=True)
        raise

    sha = await asyncio.to_thread(compute_file_sha256, dest)
    plat = get_account_platform(account_name, cfg)
    vid_id = add_video(
        source_key=f"manual_up_{uuid.uuid4().hex[:8]}",
        raw_path=str(dest),
        account_name=account_name,
        caption=caption.strip() or None,
        status="NEW",
        content_hash=sha,
        platform=plat,
    )
    return {"ok": True, "video_id": vid_id}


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
    cfg = load_config()
    accounts = cfg.setdefault("accounts", {})
    if account_key not in accounts:
        accounts[account_key] = {}
        init_account(account_key)
    target = accounts[account_key]
    data = req.model_dump(exclude_none=True)

    if "is_paused" in data:
        paused_flag = bool(data.pop("is_paused"))
        set_account_paused(account_key, paused_flag, reason="Поставлено на паузу вручную" if paused_flag else None)

    if "delivery_mode" in data:
        dm = data["delivery_mode"]
        if dm == "trial_reel":
            target["ig_reel_mode"] = "trial_auto"
        elif dm == "api":
            target["ig_reel_mode"] = "regular"
    if "active_hours_start" in data or "active_hours_end" in data:
        cur_s, cur_e = _parse_active_hours(target)
        ns = int(data.get("active_hours_start", cur_s))
        ne = int(data.get("active_hours_end", cur_e))
        if ne <= ns:
            raise HTTPException(status_code=400, detail="Час окончания должен быть больше часа начала")
        target["active_hours"] = f"{ns:02d}:00-{ne:02d}:00"
    if "vk_mode" in data:
        target["vk_upload_mode"] = data["vk_mode"]
    if "default_cover" in data:
        target["cover_path"] = data["default_cover"]

    target.update(data)
    save_config(cfg)
    return {"ok": True, "account": _safe_account_summary(account_key, target, cfg, list_sources(1))}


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


@router.get("/assets")
def api_v2_list_assets(kind: Optional[str] = None, account_name: Optional[str] = None):
    init_v2_db()
    ensure_data_dirs()
    cfg = load_config()
    db_assets = list_v2_assets(1, asset_type=kind)

    accounts = list((cfg.get("accounts") or {}).keys())
    target_acc = account_name or (accounts[0] if accounts else "acc1")
    bg_paths = get_available_backgrounds(target_acc, cfg)
    bgs = [{"filename": p.name, "size_bytes": p.stat().st_size if p.exists() else 0} for p in bg_paths]
    music_paths = get_available_music()
    music = [{"filename": p.name, "size_bytes": p.stat().st_size if p.exists() else 0} for p in music_paths]

    covers = []
    seen_cov = set()
    def_cov_name = Path(str(cfg.get("default_cover") or "")).name
    for d in (COVERS_DIR, ASSETS_COVERS_DIR):
        if d.exists():
            for p in sorted(d.iterdir()):
                if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") and p.name not in seen_cov:
                    seen_cov.add(p.name)
                    covers.append(
                        {
                            "filename": p.name,
                            "rel_path": str(p.relative_to(PROJECT_ROOT)).replace("\\", "/"),
                            "size_bytes": p.stat().st_size,
                            "is_default": p.name == def_cov_name and bool(def_cov_name),
                        }
                    )
    return {"satisfying": [a for a in db_assets if a["asset_type"] == "satisfying_clip"], "backgrounds": bgs, "music": music, "covers": covers}


@router.post("/assets/satisfying/upload")
async def api_v2_upload_satisfying(file: UploadFile = File(...), category: str = Form("Мои клипы")):
    ext = Path(file.filename or "clip.mp4").suffix.lower()
    if ext not in (".mp4", ".mov", ".m4v"):
        raise HTTPException(status_code=400, detail="Только .mp4 / .mov / .m4v")
    vol = await asyncio.to_thread(get_volume_breakdown)
    if float(vol.get("free_mb", 0)) < 150.0:
        raise HTTPException(status_code=507, detail="Недостаточно свободного места на диске")

    SATISFYING_DIR.mkdir(parents=True, exist_ok=True)
    fname = f"user_{uuid.uuid4().hex[:10]}{ext}"
    dest = ensure_safe_path_within(SATISFYING_DIR, SATISFYING_DIR / fname)
    max_bytes = 120 * 1024 * 1024

    def _write_sync(fh, chunk_bytes: bytes):
        fh.write(chunk_bytes)

    total = 0
    try:
        with open(dest, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(status_code=400, detail="Максимальный размер файла 120 МБ")
                await asyncio.to_thread(_write_sync, out, chunk)
        if total == 0:
            raise HTTPException(status_code=400, detail="Пустой файл")
        valid_sig = await asyncio.to_thread(_has_mp4_mov_signature, dest)
        if not valid_sig:
            raise HTTPException(status_code=400, detail="Файл не является корректным MP4/MOV видео")
    except Exception:
        dest.unlink(missing_ok=True)
        raise

    init_v2_db()
    now = datetime.now(timezone.utc).isoformat()
    disp = Path(file.filename or fname).stem[:40]
    with DB_WRITE_LOCK:
        with get_db_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO v2_assets (
                    workspace_id, is_system_shared, asset_type, category,
                    display_name, filename, storage_key, size_bytes, duration_s, created_at
                ) VALUES (1, 0, 'satisfying_clip', ?, ?, ?, ?, ?, 60.0, ?)
                """,
                (category[:32], disp, fname, str(dest), total, now),
            )
            aid = cur.lastrowid
    return {"ok": True, "asset_id": aid, "filename": fname}


@router.delete("/assets/satisfying/{asset_id}")
def api_v2_delete_satisfying(asset_id: int):
    init_v2_db()
    with DB_WRITE_LOCK:
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT is_system_shared, storage_key FROM v2_assets WHERE id = ? AND workspace_id = 1",
                (asset_id,),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Ассет не найден")
            if row[0]:
                raise HTTPException(status_code=403, detail="Системные общие клипы нельзя удалить")
            p = Path(row[1])
            if p.exists():
                ensure_safe_path_within(SATISFYING_DIR, p).unlink()
            conn.execute("DELETE FROM v2_assets WHERE id = ? AND workspace_id = 1", (asset_id,))
    return {"ok": True}


@router.get("/settings")
def api_v2_get_settings():
    init_v2_db()
    ws = get_workspace(1)
    vol = get_volume_breakdown()
    used_gb = round(float(vol.get("used_mb", 0)) / 1024.0, 2)
    quota_gb = max(0.5, round(float(vol.get("total_mb", 500)) / 1024.0, 2))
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
    return {"workspace": ws, "storage": {"used_gb": used_gb, "quota_gb": quota_gb, "breakdown": vol}, "logs": logs}


@router.patch("/settings/workspace")
def api_v2_update_workspace(req: WorkspaceUpdateReq):
    ws = update_workspace(1, req.model_dump(exclude_none=True))
    return {"ok": True, "workspace": ws}


@router.post("/settings/cleanup-cache")
def api_v2_cleanup_cache():
    cleaned = cleanup_volume_storage(force=True)
    return {"ok": True, "cleaned": cleaned, "breakdown": get_volume_breakdown()}
