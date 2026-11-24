import asyncio
import datetime
import html
import os
import random
import time
import uuid
from contextlib import asynccontextmanager, contextmanager
from datetime import timezone
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Tuple
import requests

from modules.config import PROJECT_ROOT, get_logger, load_config, resolve_project_path
from modules.database import (
    DB_WRITE_LOCK,
    get_account_state,
    get_daily_posted_count,
    get_daily_scheduled_count,
    get_db_connection,
    get_due_approved_videos,
    get_video_by_id,
    init_account,
    set_account_paused,
    update_account_state,
    update_video,
)
from modules.storage_r2 import delete_from_r2, is_r2_configured, temp_r2_upload, upload_to_r2

logger = get_logger("publisher")

GRAPH_BASE = "https://graph.instagram.com/v24.0"


def parse_iso_utc(s: Optional[str]) -> Optional[datetime.datetime]:
    """
    Parses ISO 8601 string into a timezone-aware UTC datetime.
    Handles 'Z', timezone offsets, and naive datetimes safely.
    Returns None if s is empty, None, or invalid.
    """
    if not s:
        return None
    try:
        clean = s.strip().replace("Z", "+00:00")
        dt = datetime.datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


PUBLISHER_HEALTH: Dict[str, Any] = {
    "last_tick_at": None,
    "last_error": None,
    "last_error_at": None,
}
_LAST_ALERT_TIME: float = 0.0


class InstagramPublishError(Exception):
    pass


class InstagramTransientError(Exception):
    """Temporary network / 5xx / timeout error where video must stay APPROVED without pausing."""
    pass


def _parse_active_hours(hours_str: str) -> tuple[int, int]:
    """Parses 'HH:MM-HH:MM' into (start_h, end_h), treating '00:00' end as 24."""
    try:
        start_h, end_h = [int(x.split(":")[0]) for x in hours_str.split("-")]
        if end_h == 0:
            end_h = 24
        if end_h <= start_h:
            return 9, 23
        return start_h, end_h
    except Exception:
        return 9, 23


def _get_public_base_url() -> str:
    """Resolves clean HTTPS base URL from PUBLIC_BASE_URL or RAILWAY_PUBLIC_DOMAIN."""
    raw = os.getenv("PUBLIC_BASE_URL", "").strip().strip('"').strip("'").rstrip("/")
    if not raw:
        railway_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip().strip('"').strip("/").rstrip("/")
        if railway_domain:
            raw = railway_domain if railway_domain.startswith("http") else f"https://{railway_domain}"
    if raw and not raw.startswith("http"):
        raw = f"https://{raw}"
    if raw.startswith("http://") and "localhost" not in raw and "127.0.0.1" not in raw:
        logger.warning(f"⚠️ PUBLIC_BASE_URL='{raw}' uses HTTP instead of HTTPS — Meta API may reject non-HTTPS URLs!")
    return raw


def prepare_meta_compliant_cover(
    cover_path: Path,
    target_size: Tuple[int, int] = (1080, 1920),
    output_path: Optional[Path] = None,
) -> Optional[Path]:
    """
    Ensures cover image matches strict Meta Reels Cover specs before public URL generation:
    baseline sRGB JPEG, YUV 4:2:0 subsampling, no EXIF/ICC profile, target_size, < 8 MB.
    If cover_path is already strictly compliant (and output_path is None), returns cover_path unchanged.
    Otherwise converts/center-crops cleanly to output_path (or a cache JPEG in data/studio_cache/).
    Returns None if the file cannot be decoded as an image at all.
    """
    if not cover_path or not cover_path.exists():
        return None
    try:
        from PIL import Image, ImageOps, JpegImagePlugin
        with Image.open(cover_path) as img:
            try:
                sampling = JpegImagePlugin.get_sampling(img) if img.format == "JPEG" else -1
            except Exception:
                sampling = -1

            is_compliant_jpg = (
                output_path is None
                and img.format == "JPEG"
                and img.mode == "RGB"
                and img.size == target_size
                and sampling == 2
                and not img.info.get("progressive")
                and not img.info.get("icc_profile")
                and not img.info.get("exif")
                and not img.info.get("adobe")
                and cover_path.stat().st_size < 8 * 1024 * 1024
            )
            if is_compliant_jpg:
                return cover_path

            try:
                img = ImageOps.exif_transpose(img)
            except Exception:
                pass

            if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (0, 0, 0))
                bg.paste(rgba, mask=rgba.split()[3])
                img = bg
            elif img.mode == "I;16" or img.mode == "I":
                img = img.point(lambda p: p * (1.0 / 256.0)).convert("RGB")
            elif img.mode != "RGB":
                img = img.convert("RGB")

            target_w, target_h = target_size
            target_ratio = target_w / target_h
            current_ratio = img.width / img.height
            if abs(current_ratio - target_ratio) > 0.01:
                if current_ratio > target_ratio:
                    crop_w = int(img.height * target_ratio)
                    offset = (img.width - crop_w) // 2
                    img = img.crop((offset, 0, offset + crop_w, img.height))
                else:
                    crop_h = int(img.width / target_ratio)
                    offset = (img.height - crop_h) // 2
                    img = img.crop((0, offset, img.width, offset + crop_h))

            img = img.resize((target_w, target_h), Image.Resampling.LANCZOS)
            clean_img = Image.new("RGB", (target_w, target_h))
            clean_img.paste(img, (0, 0))

            if output_path is not None:
                norm_path = output_path
                norm_path.parent.mkdir(parents=True, exist_ok=True)
            else:
                cache_dir = PROJECT_ROOT / "data" / "studio_cache"
                cache_dir.mkdir(parents=True, exist_ok=True)
                norm_path = cache_dir / f"meta_cover_{target_w}x{target_h}_{uuid.uuid4().hex[:8]}.jpg"

            for q in (88, 75, 60):
                clean_img.save(norm_path, "JPEG", quality=q, subsampling=2, progressive=False, optimize=True)
                if norm_path.stat().st_size < 8 * 1024 * 1024:
                    break
            return norm_path
    except Exception as e:
        logger.warning(f"⚠️ [Publisher] Cover '{cover_path.name}' is corrupt/unreadable for Meta API: {e}")
        return None


def _format_meta_error(prefix: str, payload: Any, http_status: Optional[int] = None) -> str:
    """Extracts complete Meta Graph API error diagnostics (code, error_subcode, user_msg, fbtrace_id)."""
    p_dict = payload if isinstance(payload, dict) else {}
    raw_err = p_dict.get("error")
    err = raw_err if isinstance(raw_err, dict) else {}
    raw_msg = err.get("message") or p_dict.get("status") or payload
    err_msg = str(raw_msg) if raw_msg is not None else "Unknown error"
    err_code = err.get("code")
    err_subcode = err.get("error_subcode")
    user_title = err.get("error_user_title")
    user_msg = err.get("error_user_msg")
    fbtrace_id = err.get("fbtrace_id")

    parts = []
    if isinstance(http_status, int) and not isinstance(http_status, bool):
        parts.append(f"HTTP {http_status}")
    if err_code:
        parts.append(f"Code: {err_code}")
    if err_subcode:
        parts.append(f"Subcode: {err_subcode}")
    tag = f" [{', '.join(parts)}]" if parts else ""
    details = err_msg
    if user_title or user_msg:
        extra = " — ".join([str(x) for x in (user_title, user_msg) if x])
        if extra and extra not in details:
            details = f"{details} ({extra})"
    if fbtrace_id:
        details = f"{details} [trace:{fbtrace_id}]"
    return f"{prefix}{tag}: {details}"


def get_graph_base_url(access_token: str) -> str:
    """
    Returns the appropriate Meta Graph API base URL:
    - EAA... tokens (Meta Unified Login / System User): https://graph.facebook.com/v24.0
    - Otherwise (standard Instagram Login tokens): https://graph.instagram.com/v24.0
    """
    if access_token and access_token.strip().startswith("EAA"):
        return "https://graph.facebook.com/v24.0"
    return "https://graph.instagram.com/v24.0"


def publish_reel(
    ig_user_id: str,
    access_token: str,
    video_public_url: str,
    caption: str,
    cover_public_url: Optional[str] = None,
) -> str:
    """
    Official 3-step Reels publishing.
    Supports both Instagram Login tokens (graph.instagram.com)
    and Meta Unified Login / System User tokens (graph.facebook.com).
    Optionally accepts cover_public_url for custom Reel cover thumbnail.
    """
    base_url = get_graph_base_url(access_token)

    # Step 1: Create media container
    payload = {
        "media_type": "REELS",
        "video_url": video_public_url,
        "caption": caption,
        "share_to_feed": "true",
        "access_token": access_token,
    }
    if cover_public_url:
        payload["cover_url"] = cover_public_url
        logger.info(f"   📦 [publish_reel] Creating Reel container with cover_url: {cover_public_url}")
    else:
        logger.info(f"   📦 [publish_reel] Creating Reel container without custom cover")

    try:
        r1 = requests.post(
            f"{base_url}/{ig_user_id}/media",
            data=payload,
            timeout=30,
        )
    except requests.exceptions.RequestException as e:
        raise InstagramTransientError(f"Network error creating container: {e}")

    try:
        d1 = r1.json()
    except Exception as e:
        if not r1.ok:
            raise InstagramTransientError(f"Meta API HTTP error creating container: {e}")
        raise InstagramPublishError(f"Invalid response from Meta API creating container: {e}")

    if not r1.ok or "id" not in d1:
        raise InstagramPublishError(
            _format_meta_error("Create container failed", d1, http_status=getattr(r1, "status_code", None))
        )
    container_id = d1["id"]

    # Step 2: Poll container status
    for _ in range(20):
        time.sleep(15)
        try:
            r2 = requests.get(
                f"{base_url}/{container_id}",
                params={"fields": "status_code,status", "access_token": access_token},
                timeout=20,
            )
            d2 = r2.json()
        except Exception as poll_err:
            logger.warning(f"⚠️ Transient poll error for container {container_id}: {poll_err}. Retrying next poll...")
            continue
        code = d2.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise InstagramPublishError(
                _format_meta_error(f"Container failed ({code})", d2, http_status=None)
            )
    else:
        raise InstagramPublishError("Container polling timeout (5 min)")

    # Step 3: Publish container
    try:
        r3 = requests.post(
            f"{base_url}/{ig_user_id}/media_publish",
            data={"creation_id": container_id, "access_token": access_token},
            timeout=30,
        )
    except requests.exceptions.RequestException as e:
        raise InstagramTransientError(f"Network error publishing container: {e}")

    try:
        d3 = r3.json()
    except Exception as e:
        if not r3.ok:
            raise InstagramTransientError(f"Meta API HTTP error publishing container: {e}")
        raise InstagramPublishError(f"Invalid response from Meta API publishing container: {e}")

    if not r3.ok or "id" not in d3:
        raise InstagramPublishError(
            _format_meta_error("Publish failed", d3, http_status=getattr(r3, "status_code", None))
        )
    return d3["id"]


def refresh_long_lived_token(access_token: str) -> dict:
    """Refreshes Instagram long-lived user token. Permanent EAA tokens are skipped."""
    if access_token and access_token.strip().startswith("EAA"):
        logger.info("ℹ️ [publisher]: Токен EAA... бессрочный (System User / Unified Login), обновление пропущено.")
        return {"access_token": access_token}

    r = requests.get(
        "https://graph.instagram.com/refresh_access_token",
        params={"grant_type": "ig_refresh_token", "access_token": access_token},
        timeout=20,
    )
    data = r.json()
    if not r.ok or "access_token" not in data:
        raise InstagramPublishError(f"Token refresh failed: {data}")
    return data


def check_and_refresh_token(account_name: str, db_path: Optional[Path] = None) -> Optional[str]:
    """Auto-refreshes long-lived access token after 45 days. Skips permanent EAA tokens."""
    state = get_account_state(account_name, db_path=db_path)
    if not state or not state.get("access_token"):
        return None

    token = state["access_token"]
    if token and token.strip().startswith("EAA"):
        logger.info(f"ℹ️ [publisher]: Токен для {account_name} бессрочный (System User / Unified Login), обновление пропущено.")
        return token

    updated_str = state.get("token_updated_at")

    if updated_str:
        try:
            updated_dt = parse_iso_utc(updated_str)
            if updated_dt:
                now = datetime.datetime.now(timezone.utc)
                days_old = (now - updated_dt).total_seconds() / 86400
                if days_old >= 45:
                    logger.info(f"🔄 Token for {account_name} is {days_old:.1f} days old. Refreshing...")
                    res = refresh_long_lived_token(token)
                    new_token = res["access_token"]
                    now_str = now.isoformat()
                    update_account_state(account_name, access_token=new_token, token_updated_at=now_str, db_path=db_path)
                    logger.info(f"✅ Token for {account_name} refreshed successfully.")
                    return new_token
        except Exception as e:
            logger.warning(f"⚠️ Failed checking token age for {account_name}: {e}")

    return token


MSK_TZ = datetime.timezone(datetime.timedelta(hours=3), name="MSK")


def get_now_msk() -> datetime.datetime:
    """Returns current datetime in Moscow timezone (UTC+3)."""
    return datetime.datetime.now(MSK_TZ)


def format_scheduled_time_human(iso_str: Optional[str]) -> str:
    """
    Formats ISO UTC timestamp into clean, friendly Russian representation with MSK time and relative day.
    Example: 'Сегодня, 23 ноября в 14:30 (МСК)' or 'Завтра, 24 ноября в 10:15 (МСК)'.
    """
    if not iso_str:
        return "Время не определено"
    try:
        dt_utc = parse_iso_utc(iso_str)
        if not dt_utc:
            return str(iso_str)
        dt_msk = dt_utc.astimezone(MSK_TZ)
        now_msk = get_now_msk()

        months = [
            "", "января", "февраля", "марта", "апреля", "мая", "июня",
            "июля", "августа", "сентября", "октября", "ноября", "декабря"
        ]
        month_name = months[dt_msk.month]

        time_str = dt_msk.strftime("%H:%M")
        days_diff = (dt_msk.date() - now_msk.date()).days

        if days_diff == 0:
            day_prefix = "Сегодня"
        elif days_diff == 1:
            day_prefix = "Завтра"
        elif days_diff == 2:
            day_prefix = "Послезавтра"
        else:
            day_prefix = f"{dt_msk.day} {month_name}"

        return f"{day_prefix}, {dt_msk.day} {month_name} в {time_str} (МСК)"
    except Exception:
        return str(iso_str)


def schedule_video_time(
    account_name: str,
    cfg: Optional[Dict[str, Any]] = None,
    db_path: Optional[Path] = None,
) -> str:
    """
    Computes scheduled_at ISO UTC time based on active hours (in MSK), posts_per_day,
    existing approved schedule for this account, and jitter.
    Guarantees natural, evenly spaced publications across active hours without collisions.
    Follows Instagram/Meta anti-spam guidelines: no duplicate bursts, reasonable intervals,
    strict daily quota per calendar day (MSK).
    """
    if cfg is None:
        cfg = load_config()
    acc_cfg = cfg.get("accounts", {}).get(account_name, {})
    hours_str = acc_cfg.get("active_hours", "09:00-23:00")
    jitter_min = int(acc_cfg.get("jitter_minutes", 20))
    posts_per_day = max(1, int(acc_cfg.get("posts_per_day", 3)))

    start_h, end_h = _parse_active_hours(hours_str)

    # Calculate optimal interval between posts in minutes
    total_active_minutes = max(60, (end_h - start_h) * 60)
    interval_minutes = max(15, total_active_minutes // posts_per_day)

    now_msk = get_now_msk()

    # 1. Query the latest scheduled video for this account
    latest_sched_dt_msk = None
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT scheduled_at FROM videos 
            WHERE status = 'APPROVED' 
              AND account_name = ? 
              AND scheduled_at IS NOT NULL
            ORDER BY scheduled_at DESC LIMIT 1
            """,
            (account_name,),
        ).fetchone()
        if row and row["scheduled_at"]:
            try:
                dt = parse_iso_utc(row["scheduled_at"])
                if dt:
                    latest_sched_dt_msk = dt.astimezone(MSK_TZ)
            except Exception:
                latest_sched_dt_msk = None

    # 2. Determine base candidate time in MSK
    if latest_sched_dt_msk and latest_sched_dt_msk > now_msk:
        # Schedule after the last scheduled video with jitter
        max_j = min(jitter_min, max(3, interval_minutes // 4))
        jitter = random.randint(-max_j, max_j)
        candidate_dt_msk = latest_sched_dt_msk + datetime.timedelta(minutes=interval_minutes + jitter)
    else:
        # No upcoming approved videos in queue
        if now_msk.hour < start_h:
            # Before active hours today -> start today at start_h (e.g. 09:15 MSK)
            candidate_dt_msk = datetime.datetime(
                year=now_msk.year,
                month=now_msk.month,
                day=now_msk.day,
                hour=start_h,
                minute=random.randint(5, 25),
                tzinfo=MSK_TZ,
            )
        elif now_msk.hour >= end_h:
            # After active hours today -> move to tomorrow at start_h
            tomorrow = now_msk.date() + datetime.timedelta(days=1)
            candidate_dt_msk = datetime.datetime(
                year=tomorrow.year,
                month=tomorrow.month,
                day=tomorrow.day,
                hour=start_h,
                minute=random.randint(5, 25),
                tzinfo=MSK_TZ,
            )
        else:
            # Active hours right now: schedule with a short lead (10-30 min)
            lead = max(10, min(interval_minutes // 2, 30))
            candidate_dt_msk = now_msk + datetime.timedelta(minutes=lead + random.randint(-2, 5))

    # 3. Strictly enforce daily capacity and active window (advance across days if day is full)
    # Loop until we find a calendar day that has available capacity and time within [start_h, end_h)
    max_days_forward = 45
    days_checked = 0

    while days_checked < max_days_forward:
        cand_date_str = candidate_dt_msk.strftime("%Y-%m-%d")
        posted_count = get_daily_posted_count(account_name=account_name, target_date=cand_date_str, db_path=db_path)
        scheduled_count = get_daily_scheduled_count(account_name=account_name, target_date=cand_date_str, db_path=db_path)
        total_on_day = posted_count + scheduled_count

        # If day is already full OR candidate time is at or beyond end_h:
        if total_on_day >= posts_per_day or candidate_dt_msk.hour >= end_h:
            next_day = candidate_dt_msk.date() + datetime.timedelta(days=1)
            candidate_dt_msk = datetime.datetime(
                year=next_day.year,
                month=next_day.month,
                day=next_day.day,
                hour=start_h,
                minute=random.randint(5, 25),
                tzinfo=MSK_TZ,
            )
            days_checked += 1
            continue

        # If candidate time is earlier than start_h on this day:
        if candidate_dt_msk.hour < start_h:
            candidate_dt_msk = candidate_dt_msk.replace(hour=start_h, minute=random.randint(5, 25))

        # Valid day and slot found
        break

    # 4. Final safety guard: ensure candidate_dt_msk is at least 3 minutes in the future
    if candidate_dt_msk <= now_msk:
        candidate_dt_msk = now_msk + datetime.timedelta(minutes=5)

    # 5. Convert to UTC ISO format for standard persistence and querying
    candidate_dt_utc = candidate_dt_msk.astimezone(timezone.utc)
    return candidate_dt_utc.isoformat()


def reschedule_overdue_videos(
    account_name: str,
    cfg: Optional[Dict[str, Any]] = None,
    min_overdue_minutes: int = 10,
    db_path: Optional[Path] = None,
    exclude_ids: Optional[List[int]] = None,
) -> List[Dict[str, Any]]:
    """
    Finds all APPROVED videos for account_name whose scheduled_at is in the past
    (earlier than now - min_overdue_minutes), sorted by scheduled_at ASC, id ASC.
    Reschedules them sequentially to future safe slots using schedule_video_time(account_name, cfg).
    Guarantees no bursts and preserves natural interval and active hours.
    Returns list of dicts: [{"id": vid_id, "scheduled_at": new_time, "human_time": format_scheduled_time_human(new_time)}]
    """
    if cfg is None:
        cfg = load_config()

    now_dt = datetime.datetime.now(timezone.utc)
    cutoff_dt = now_dt - datetime.timedelta(minutes=min_overdue_minutes)
    excluded = set(exclude_ids or [])

    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            rows = conn.execute(
                """
                SELECT id, scheduled_at FROM videos
                WHERE status = 'APPROVED'
                  AND account_name = ?
                ORDER BY scheduled_at ASC, id ASC
                """,
                (account_name,),
            ).fetchall()

            overdue_ids: List[int] = []
            for r in rows:
                if r["id"] in excluded:
                    continue
                sched_str = r["scheduled_at"]
                if not sched_str:
                    overdue_ids.append(r["id"])
                    continue
                dt = parse_iso_utc(sched_str)
                if dt is None or dt < cutoff_dt:
                    overdue_ids.append(r["id"])

            if not overdue_ids:
                return []

            # Temporarily clear scheduled_at for overdue videos so schedule_video_time computes clean slots
            placeholders = ",".join(["?"] * len(overdue_ids))
            conn.execute(
                f"UPDATE videos SET scheduled_at = NULL WHERE id IN ({placeholders})",
                overdue_ids,
            )
            conn.commit()

        results: List[Dict[str, Any]] = []
        for vid_id in overdue_ids:
            new_sched = schedule_video_time(account_name, cfg, db_path=db_path)
            update_video(vid_id, scheduled_at=new_sched, db_path=db_path)
            human_time = format_scheduled_time_human(new_sched)
            results.append({
                "id": vid_id,
                "scheduled_at": new_sched,
                "human_time": human_time,
            })

    return results


async def send_telegram_alert(message: str, parse_mode: Optional[str] = "HTML", is_alert: bool = False):
    """Sends alert or notification message to admin if bot_token and admin_id are configured."""
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    admin_id = os.getenv("ADMIN_CHAT_ID", "").strip()
    if not (bot_token and admin_id):
        return

    text = f"🚨 [Reels Factory Alert]\n{message}" if is_alert else message
    payload: Dict[str, Any] = {"chat_id": admin_id, "text": text}
    if parse_mode:
        payload["parse_mode"] = parse_mode

    try:
        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        await asyncio.to_thread(requests.post, url, json=payload, timeout=10)
    except Exception as e:
        logger.warning(f"Failed sending alert: {e}")


@contextmanager
def temp_public_video_url(local_path: Path) -> Generator[str, None, None]:
    """
    Yields a public URL for the video:
    - If Cloudflare R2 is configured (R2_BUCKET_NAME is set), uploads to R2 and auto-deletes.
    - Otherwise, registers with local Railway direct serving via PUBLIC_BASE_URL/public_media/{token}.mp4
      and auto-unregisters.
    """
    if is_r2_configured():
        with temp_r2_upload(local_path) as (public_url, obj_key):
            yield public_url
    else:
        public_base = _get_public_base_url()
        if not public_base:
            raise ValueError(
                "Neither Cloudflare R2 (R2_BUCKET_NAME) nor PUBLIC_BASE_URL is configured in .env. "
                "Specify PUBLIC_BASE_URL (e.g. https://your-app.up.railway.app) for direct MP4 serving."
            )
        from modules.studio_ui import register_public_media, unregister_public_media

        token = uuid.uuid4().hex
        register_public_media(token, local_path)
        public_url = f"{public_base}/public_media/{token}.mp4"
        try:
            yield public_url
        finally:
            unregister_public_media(token)


@contextmanager
def temp_public_cover_url(local_path: Path) -> Generator[str, None, None]:
    """
    Yields a public URL for a cover image:
    - If Cloudflare R2 is configured, uploads to R2 and auto-deletes.
    - Otherwise, registers with local Railway direct serving via PUBLIC_BASE_URL/public_media/{token}.jpg
      and auto-unregisters.
    """
    if is_r2_configured():
        with temp_r2_upload(local_path, content_type="image/jpeg") as (public_url, obj_key):
            yield public_url
    else:
        public_base = _get_public_base_url()
        if not public_base:
            raise ValueError(
                "Neither Cloudflare R2 nor PUBLIC_BASE_URL is configured in .env for direct media serving."
            )
        from modules.studio_ui import register_public_media, unregister_public_media

        token = uuid.uuid4().hex
        register_public_media(token, local_path)
        ext = local_path.suffix.lower() if local_path.suffix.lower() in (".jpg", ".jpeg", ".png") else ".jpg"
        public_url = f"{public_base}/public_media/{token}{ext}"
        try:
            yield public_url
        finally:
            unregister_public_media(token)


@asynccontextmanager
async def async_temp_public_video_url(local_path: Path):
    """Non-blocking async wrapper for temp_public_video_url (runs R2 I/O in worker thread)."""
    if is_r2_configured():
        public_url, obj_key = await asyncio.to_thread(upload_to_r2, local_path)
        try:
            yield public_url
        finally:
            await asyncio.to_thread(delete_from_r2, obj_key)
    else:
        with temp_public_video_url(local_path) as public_url:
            yield public_url


@asynccontextmanager
async def async_temp_public_cover_url(local_path: Path):
    """Non-blocking async wrapper for temp_public_cover_url (runs R2 I/O in worker thread)."""
    if is_r2_configured():
        public_url, obj_key = await asyncio.to_thread(upload_to_r2, local_path, None, "image/jpeg")
        try:
            yield public_url
        finally:
            await asyncio.to_thread(delete_from_r2, obj_key)
    else:
        with temp_public_cover_url(local_path) as public_url:
            yield public_url


async def publish_due_video(video_record: Dict[str, Any], cfg: Dict[str, Any], db_path: Optional[Path] = None) -> bool:
    """
    Publishes a single due video:
    Uploads to R2 / Direct server -> Instagram API -> Deletes temporary media.
    Guarantees atomic duplicate protection and non-blocking background thread execution.
    If Meta rejects cover thumbnail (code 2207052/2207050), automatically retries without cover.
    Temporary network errors leave video APPROVED for safe retry without pausing account.
    """
    vid_id = video_record["id"]
    account_name = video_record.get("account_name") or "acc1"
    rendered_path_str = video_record.get("rendered_path")
    caption = video_record.get("caption", "")

    # Atomic protection against double publication / race conditions
    cur_rec = get_video_by_id(vid_id, db_path=db_path)
    if not cur_rec or cur_rec.get("status") in ("PUBLISHING", "POSTED"):
        logger.info(f"⚠️ Video #{vid_id} is already in state '{cur_rec.get('status') if cur_rec else 'None'}'. Skipping.")
        return False

    # Immediately lock video in PUBLISHING state
    update_video(vid_id, status="PUBLISHING", db_path=db_path)

    rendered_path = resolve_project_path(rendered_path_str)
    if not rendered_path or not rendered_path.exists():
        update_video(vid_id, status="FAILED", error_msg="Rendered file does not exist", db_path=db_path)
        return False

    # Check account state
    acc_state = get_account_state(account_name, db_path=db_path)
    if acc_state and acc_state.get("is_paused"):
        logger.info(f"⏸️ Account {account_name} is paused. Skipping video ID {vid_id}")
        # Return to APPROVED so it can be published after unpausing
        update_video(vid_id, status="APPROVED", db_path=db_path)
        return False

    # Get credentials for this account (aligned with collector.is_account_configured)
    def _get_acc_env(key_suffix: str) -> str:
        val = os.getenv(f"IG_{account_name.upper()}_{key_suffix}", "").strip()
        if not val:
            sanitized = account_name.upper().replace(".", "_").replace("-", "_")
            val = os.getenv(f"IG_{sanitized}_{key_suffix}", "").strip()
        return val

    all_accounts = cfg.get("accounts", {})
    acc_dict = all_accounts.get(account_name, {})
    creds_dict = acc_dict.get("credentials", {}) if isinstance(acc_dict.get("credentials"), dict) else {}

    ig_user_id = (
        _get_acc_env("USER_ID")
        or str(acc_dict.get("instagram_account_id", "")).strip()
        or str(acc_dict.get("ig_user_id", "")).strip()
        or str(creds_dict.get("ig_user_id", "")).strip()
        or (os.getenv("IG_USER_ID", "").strip() if len(all_accounts) == 1 else "")
    )
    access_token = (
        await asyncio.to_thread(check_and_refresh_token, account_name, db_path)
        or _get_acc_env("ACCESS_TOKEN")
        or str(acc_dict.get("access_token", "")).strip()
        or str(creds_dict.get("access_token", "")).strip()
        or (os.getenv("IG_ACCESS_TOKEN", "").strip() if len(all_accounts) == 1 else "")
    )

    if not (ig_user_id and access_token):
        logger.warning(f"⚠️ Instagram credentials for {account_name} not configured in .env (IG_{account_name.upper()}_USER_ID/ACCESS_TOKEN)")
        update_video(vid_id, status="APPROVED", error_msg=f"Instagram credentials missing for {account_name}", db_path=db_path)
        return False

    if not is_r2_configured() and not _get_public_base_url():
        logger.warning(f"⚠️ Neither Cloudflare R2 nor PUBLIC_BASE_URL configured, cannot publish video ID {vid_id}")
        update_video(vid_id, status="APPROVED", error_msg="Public media serving not configured", db_path=db_path)
        return False

    # Check if a custom cover is available (video-specific -> account-specific -> global default)
    from modules.config import get_effective_cover_path
    effective_cover = get_effective_cover_path(video_record, account_name, cfg)
    meta_cover_path: Optional[Path] = None
    temp_cover_files: List[Path] = []
    if effective_cover and effective_cover.exists():
        norm_cover = await asyncio.to_thread(prepare_meta_compliant_cover, effective_cover, (1080, 1920))
        if norm_cover and norm_cover.exists():
            meta_cover_path = norm_cover
            if norm_cover != effective_cover:
                temp_cover_files.append(norm_cover)

    logger.info(f"📤 [Publisher] Starting publish flow for video ID {vid_id} -> {account_name}...")
    cover_rejected_fallback = False
    cover_aspect_used = "9:16"
    last_cover_err = ""
    cover_hits_total = 0

    def _is_cover_rejection(err_str: str) -> bool:
        err_lower = err_str.lower()
        return any(
            marker in err_lower
            for marker in (
                "2207052",
                "2207050",
                "2207009",
                "36003",
                "36001",
                "media upload has failed",
                "aspect ratio",
                "cover_url",
            )
        )

    def _count_hits_for_url(url: str) -> int:
        if "/public_media/" not in url:
            return 0
        try:
            from modules.studio_ui import get_public_media_hits
            tok = url.rsplit("/public_media/", 1)[-1].split(".")[0]
            return len(get_public_media_hits(tok))
        except Exception:
            return 0

    try:
        # Context manager guarantees cleanup in finally block without blocking event loop on R2 transfers
        async with async_temp_public_video_url(rendered_path) as public_url:
            logger.info(f"   Public Video URL: {public_url}")
            media_id: Optional[str] = None
            if meta_cover_path and meta_cover_path.exists():
                logger.info(f"   🖼️ [Publisher] Using custom Reel cover: {effective_cover.name} ({meta_cover_path})")
                should_try_4_5 = False
                async with async_temp_public_cover_url(meta_cover_path) as public_cover_url:
                    logger.info(f"   Public Cover URL: {public_cover_url}")
                    try:
                        media_id = await asyncio.to_thread(
                            publish_reel,
                            ig_user_id=ig_user_id,
                            access_token=access_token,
                            video_public_url=public_url,
                            caption=caption,
                            cover_public_url=public_cover_url,
                        )
                    except InstagramPublishError as cov_err:
                        err_str = str(cov_err)
                        if not _is_cover_rejection(err_str):
                            raise
                        last_cover_err = err_str
                        hits_1 = _count_hits_for_url(public_cover_url)
                        cover_hits_total += hits_1
                        logger.warning(
                            f"⚠️ [Publisher] Meta rejected 9:16 cover (public_media hits={hits_1}): {err_str}"
                        )
                        should_try_4_5 = (
                            is_r2_configured()
                            or hits_1 > 0
                            or ("2207009" in err_str)
                            or ("36003" in err_str)
                            or ("aspect ratio" in err_str.lower())
                        )

                if media_id is None and should_try_4_5 and effective_cover and effective_cover.exists():
                    cover_4_5 = await asyncio.to_thread(prepare_meta_compliant_cover, effective_cover, (1080, 1350))
                    if cover_4_5 and cover_4_5.exists():
                        if cover_4_5 != effective_cover:
                            temp_cover_files.append(cover_4_5)
                        logger.info(f"   🔄 [Publisher] Retrying cover with 4:5 (1080x1350) crop for Meta validator: {cover_4_5}")
                        async with async_temp_public_cover_url(cover_4_5) as public_cover_45_url:
                            try:
                                media_id = await asyncio.to_thread(
                                    publish_reel,
                                    ig_user_id=ig_user_id,
                                    access_token=access_token,
                                    video_public_url=public_url,
                                    caption=caption,
                                    cover_public_url=public_cover_45_url,
                                )
                                cover_aspect_used = "4:5"
                            except InstagramPublishError as cov_err_45:
                                err_str_45 = str(cov_err_45)
                                if not _is_cover_rejection(err_str_45):
                                    raise
                                last_cover_err = err_str_45
                                cover_hits_total += _count_hits_for_url(public_cover_45_url)
                                logger.warning(f"⚠️ [Publisher] Meta rejected 4:5 cover too: {err_str_45}")

                if media_id is None:
                    logger.warning(
                        f"⚠️ [Publisher] Cover upload rejected by Meta ({last_cover_err}). "
                        f"Retrying publication WITHOUT cover thumbnail..."
                    )
                    cover_rejected_fallback = True
                    media_id = await asyncio.to_thread(
                        publish_reel,
                        ig_user_id=ig_user_id,
                        access_token=access_token,
                        video_public_url=public_url,
                        caption=caption,
                        cover_public_url=None,
                    )
            else:
                logger.info(f"   ℹ️ [Publisher] No custom cover image found for Reel #{vid_id} (account: {account_name}). Publishing with first video frame.")
                media_id = await asyncio.to_thread(
                    publish_reel,
                    ig_user_id=ig_user_id,
                    access_token=access_token,
                    video_public_url=public_url,
                    caption=caption,
                    cover_public_url=None,
                )

        now_str = datetime.datetime.now(timezone.utc).isoformat()
        update_video(vid_id, status="POSTED", ig_media_id=media_id, db_path=db_path)
        update_account_state(account_name, last_post_at=now_str, db_path=db_path)
        logger.info(f"🎉 Successfully published Reel! IG Media ID: {media_id}")

        # Immediately delete rendered_path and thumbnail to save 500 MB Volume space
        rendered_path.unlink(missing_ok=True)
        rendered_path.with_suffix(".thumb.jpg").unlink(missing_ok=True)

        # Notify admin of publication progress and daily quota
        try:
            posted_today = get_daily_posted_count(account_name=account_name, db_path=db_path)
            target_ppd = max(1, int(cfg.get("accounts", {}).get(account_name, {}).get("posts_per_day", 3)))
            if cover_rejected_fallback:
                escaped_err = html.escape(last_cover_err[:180]) if last_cover_err else "2207052"
                if not is_r2_configured() and cover_hits_total == 0:
                    diag_hint = (
                        " (Meta crawler не дошёл до /public_media/ — 0 запросов; "
                        "вероятна блокировка Edge Railway для facebookexternalhit, рекомендуется Cloudflare R2)"
                    )
                else:
                    diag_hint = f" (запросов к /public_media/: {cover_hits_total})" if not is_r2_configured() else ""
                cover_info = (
                    f"\n⚠️ <i>Обложка отклонена Meta, ролик выложен со стандартным кадром.</i>\n"
                    f"<i>Причина: <code>{escaped_err}</code>{html.escape(diag_hint)}</i>"
                )
            elif meta_cover_path and effective_cover:
                cover_info = f"\n🖼️ Обложка: <code>{html.escape(effective_cover.name)}</code> ({cover_aspect_used})"
            else:
                cover_info = ""

            alert_text = (
                f"🎬 <b>Новый Reel #{vid_id} опубликован!</b>\n"
                f"Профиль: <code>{html.escape(account_name)}</code>\n"
                f"IG Media ID: <code>{html.escape(str(media_id))}</code>{cover_info}\n\n"
                f"📊 <b>Выложено сегодня:</b> {posted_today} из {target_ppd} роликов."
            )
            if posted_today >= target_ppd:
                alert_text += f"\n🏆 <i>Дневная норма для {html.escape(account_name)} выполнена на 100%!</i>"
            await send_telegram_alert(alert_text)
        except Exception as e:
            logger.warning(f"Failed to send publish notification: {e}")

        return True

    except InstagramTransientError as e:
        err_msg = str(e)
        logger.warning(f"⏳ [Publisher] Transient Meta API error (video #{vid_id} kept APPROVED for retry, account NOT paused): {err_msg}")
        update_video(vid_id, status="APPROVED", error_msg=err_msg, db_path=db_path)
        return False

    except InstagramPublishError as e:
        err_msg = str(e)
        logger.error(f"❌ [Publisher] InstagramPublishError: {err_msg}")
        # Pause ONLY this account
        set_account_paused(account_name, True, reason=err_msg, db_path=db_path)
        # Keep video APPROVED so it can be retried once resumed
        update_video(vid_id, status="APPROVED", error_msg=err_msg, db_path=db_path)
        # Alert admin in Telegram
        await send_telegram_alert(
            f"Аккаунт <code>{html.escape(account_name)}</code> поставлен на паузу из-за ошибки публикации:\n"
            f"<code>{html.escape(err_msg[:500])}</code>"
        )
        return False

    except Exception as e:
        err_msg = str(e)
        logger.error(f"❌ [Publisher] Unexpected error: {err_msg}", exc_info=True)
        update_video(vid_id, status="FAILED", error_msg=err_msg, db_path=db_path)
        rendered_path.unlink(missing_ok=True)
        rendered_path.with_suffix(".thumb.jpg").unlink(missing_ok=True)
        await send_telegram_alert(
            f"❌ <b>Неожиданная ошибка публикации Reel #{vid_id}</b> (<code>{html.escape(account_name)}</code>):\n"
            f"<code>{html.escape(err_msg[:300])}</code>"
        )
        return False

    finally:
        for tmp_cov in temp_cover_files:
            try:
                if tmp_cov and tmp_cov.exists():
                    tmp_cov.unlink(missing_ok=True)
            except Exception:
                pass


async def run_publisher_cycle(db_path: Optional[Path] = None, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Executes a single pass of the publisher worker across all accounts:
    - Verifies account state (skips paused accounts)
    - Checks active hours in MSK (skips if outside active window)
    - Checks daily limit (posts_per_day); if reached, reschedules overdue videos to tomorrow
    - Fetches due approved videos:
        * Publishes the earliest overdue video (first_vid = due_videos[0])
        * If len(due_videos) > 1, reschedules the remaining overdue videos into the future
    - Anti-burst protection: respects min_gap_minutes from last_post_at
    - Updates PUBLISHER_HEALTH and logs all decisions clearly.
    """
    global _LAST_ALERT_TIME
    now_utc = datetime.datetime.now(timezone.utc)
    PUBLISHER_HEALTH["last_tick_at"] = now_utc.isoformat()

    published_list: List[Dict[str, Any]] = []
    rescheduled_list: List[Dict[str, Any]] = []
    skipped_list: List[Dict[str, Any]] = []

    try:
        if cfg is None:
            cfg = load_config()
        accounts = list(cfg.get("accounts", {}).keys())

        for acc in accounts:
            # 1. Token refresh check
            try:
                await asyncio.to_thread(check_and_refresh_token, acc, db_path)
            except Exception as e:
                logger.warning(f"Token refresh check failed for '{acc}': {e}")

            # 2. Check paused state
            acc_state = get_account_state(acc, db_path=db_path)
            if acc_state and acc_state.get("is_paused"):
                logger.debug(f"Account '{acc}' is paused. Skipping scheduled publishing.")
                skipped_list.append({"account": acc, "reason": "paused"})
                continue

            # 3. Check active hours (MSK)
            acc_cfg = cfg.get("accounts", {}).get(acc, {})
            hours_str = acc_cfg.get("active_hours", "09:00-23:00")
            posts_per_day = max(1, int(acc_cfg.get("posts_per_day", 3)))
            start_h, end_h = _parse_active_hours(hours_str)

            now_msk = get_now_msk()
            if now_msk.hour < start_h or now_msk.hour >= end_h:
                logger.info(
                    f"🌙 Outside active hours for '{acc}' ({hours_str}, current MSK: {now_msk.strftime('%H:%M')}). Skipping."
                )
                skipped_list.append({"account": acc, "reason": "outside_active_hours", "hours": hours_str})
                continue

            # 4. Check daily posted limit
            today_date_str = now_msk.strftime("%Y-%m-%d")
            posted_today = get_daily_posted_count(account_name=acc, target_date=today_date_str, db_path=db_path)
            if posted_today >= posts_per_day:
                logger.info(f"🏆 Daily limit reached for '{acc}' ({posted_today}/{posts_per_day} posts).")
                resched_overdue = reschedule_overdue_videos(acc, cfg, min_overdue_minutes=0, db_path=db_path)
                if resched_overdue:
                    rescheduled_list.extend(resched_overdue)
                    logger.info(f"⏰ Rescheduled {len(resched_overdue)} overdue videos for '{acc}' to future.")
                skipped_list.append({"account": acc, "reason": "daily_limit_reached", "posted": posted_today, "target": posts_per_day})
                continue

            # 5. Fetch due approved videos
            due_videos = get_due_approved_videos(acc, db_path=db_path)
            if not due_videos:
                skipped_list.append({"account": acc, "reason": "no_due_videos"})
                continue

            # 6. Anti-burst protection: check last_post_at
            total_active_minutes = max(60, (end_h - start_h) * 60)
            interval_minutes = max(15, total_active_minutes // posts_per_day)
            min_gap_minutes = max(15, min(30, interval_minutes // 2))

            last_post_at_str = acc_state.get("last_post_at") if acc_state else None
            if last_post_at_str:
                lp_dt = parse_iso_utc(last_post_at_str)
                if lp_dt:
                    elapsed_sec = (now_utc - lp_dt).total_seconds()
                    if elapsed_sec < min_gap_minutes * 60:
                        wait_min = int(min_gap_minutes - (elapsed_sec / 60)) + 1
                        logger.info(
                            f"⏳ Anti-burst: last post for '{acc}' was {int(elapsed_sec // 60)}m ago "
                            f"(< {min_gap_minutes}m min gap). Waiting ~{wait_min}m. Skipping tick."
                        )
                        skipped_list.append({"account": acc, "reason": "anti_burst", "wait_min": wait_min})
                        continue

            # 7. PROPER OVERDUE PUBLISHING (CRITICAL):
            # Take the earliest video and publish it immediately
            first_vid = due_videos[0]
            logger.info(f"🚀 Publishing due video #{first_vid['id']} for account '{acc}'...")
            published = await publish_due_video(first_vid, cfg, db_path=db_path)

            if published:
                published_list.append({"account": acc, "video_id": first_vid["id"]})
                logger.info(f"✅ Video #{first_vid['id']} successfully published to Instagram!")

                # Reschedule remaining overdue videos into future slots with safe intervals
                if len(due_videos) > 1:
                    logger.info(f"⏰ Rescheduling {len(due_videos) - 1} remaining overdue videos for '{acc}'...")
                    rescheduled = reschedule_overdue_videos(acc, cfg, min_overdue_minutes=0, db_path=db_path, exclude_ids=[first_vid["id"]])
                    if rescheduled:
                        rescheduled_list.extend(rescheduled)
                        await send_telegram_alert(
                            f"⏰ <b>График публикаций для {acc} автоматически обновлён</b>\n\n"
                            f"Перенесено просроченных роликов: <b>{len(rescheduled)}</b> шт.\n"
                            f"Ближайший выйдет: <code>{rescheduled[0]['human_time']}</code>",
                            is_alert=False,
                        )

                # Check daily completion across all accounts
                try:
                    total_target = sum(
                        max(1, int(cfg.get("accounts", {}).get(a, {}).get("posts_per_day", 3)))
                        for a in accounts
                    )
                    total_posted = get_daily_posted_count(target_date=today_date_str, db_path=db_path)
                    if total_posted >= total_target and total_target > 0:
                        if getattr(run_publisher_cycle, "_last_completed_day", None) != today_date_str:
                            run_publisher_cycle._last_completed_day = today_date_str
                            await send_telegram_alert(
                                f"🏆 <b>Все ролики на сегодня успешно опубликованы!</b>\n\n"
                                f"📊 Выложено за сегодня: <b>{total_posted} из {total_target}</b> роликов.\n"
                                f"Все подключённые аккаунты выполнили суточную норму! 🎉\n\n"
                                f"Следующие публикации запланированы на завтра в активные часы (09:00 - 23:00 МСК)."
                            )
                except Exception as e:
                    logger.warning(f"Error checking daily completion alert: {e}")

            # Strictly at most 1 publication per account per cycle
            continue

        PUBLISHER_HEALTH["last_error"] = None
        return {
            "status": "ok",
            "published": published_list,
            "rescheduled": rescheduled_list,
            "skipped": skipped_list,
            "error": None,
        }

    except Exception as e:
        err_msg = str(e)
        PUBLISHER_HEALTH["last_error"] = err_msg
        PUBLISHER_HEALTH["last_error_at"] = datetime.datetime.now(timezone.utc).isoformat()
        logger.error(f"💥 Error in publisher cycle: {e}", exc_info=True)

        now_ts = time.time()
        if (now_ts - _LAST_ALERT_TIME) > 1800:
            _LAST_ALERT_TIME = now_ts
            try:
                import html
                await send_telegram_alert(
                    f"⚠️ <b>Сбой фонового публикатора:</b>\n<code>{html.escape(err_msg)}</code>",
                    is_alert=True,
                )
            except Exception:
                pass

        return {
            "status": "error",
            "published": published_list,
            "rescheduled": rescheduled_list,
            "skipped": skipped_list,
            "error": err_msg,
        }


async def run_publisher_tick(db_path: Optional[Path] = None, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Backwards-compatible alias for run_publisher_cycle."""
    return await run_publisher_cycle(db_path=db_path, cfg=cfg)
