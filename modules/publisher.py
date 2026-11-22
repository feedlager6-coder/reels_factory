import datetime
import os
import random
import time
import uuid
from contextlib import contextmanager
from datetime import timezone
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional
import requests

from modules.config import load_config
from modules.database import (
    get_account_state,
    get_due_approved_videos,
    init_account,
    set_account_paused,
    update_account_state,
    update_video,
)
from modules.storage_r2 import is_r2_configured, temp_r2_upload

GRAPH_BASE = "https://graph.instagram.com/v24.0"


class InstagramPublishError(Exception):
    pass


def publish_reel(ig_user_id: str, access_token: str, video_public_url: str, caption: str) -> str:
    """
    Official 3-step Reels publishing on graph.instagram.com/v24.0 (Instagram Login).
    """
    # Step 1: Create media container
    r1 = requests.post(
        f"{GRAPH_BASE}/{ig_user_id}/media",
        data={
            "media_type": "REELS",
            "video_url": video_public_url,
            "caption": caption,
            "share_to_feed": "true",
            "access_token": access_token,
        },
        timeout=30,
    )
    d1 = r1.json()
    if not r1.ok or "id" not in d1:
        raise InstagramPublishError(f"Create container failed: {d1}")
    container_id = d1["id"]

    # Step 2: Poll container status
    for _ in range(20):
        time.sleep(15)
        r2 = requests.get(
            f"{GRAPH_BASE}/{container_id}",
            params={"fields": "status_code,status", "access_token": access_token},
            timeout=20,
        )
        d2 = r2.json()
        code = d2.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise InstagramPublishError(f"Container failed: {d2}")
    else:
        raise InstagramPublishError("Container polling timeout (5 min)")

    # Step 3: Publish container
    r3 = requests.post(
        f"{GRAPH_BASE}/{ig_user_id}/media_publish",
        data={"creation_id": container_id, "access_token": access_token},
        timeout=30,
    )
    d3 = r3.json()
    if not r3.ok or "id" not in d3:
        raise InstagramPublishError(f"Publish failed: {d3}")
    return d3["id"]


def refresh_long_lived_token(access_token: str) -> dict:
    """Refreshes Instagram long-lived user token."""
    r = requests.get(
        "https://graph.instagram.com/refresh_access_token",
        params={"grant_type": "ig_refresh_token", "access_token": access_token},
        timeout=20,
    )
    data = r.json()
    if not r.ok or "access_token" not in data:
        raise InstagramPublishError(f"Token refresh failed: {data}")
    return data


def check_and_refresh_token(account_name: str) -> Optional[str]:
    """Auto-refreshes long-lived access token after 45 days."""
    state = get_account_state(account_name)
    if not state or not state.get("access_token"):
        return None

    token = state["access_token"]
    updated_str = state.get("token_updated_at")

    if updated_str:
        try:
            updated_dt = datetime.datetime.fromisoformat(updated_str)
            now = datetime.datetime.now(timezone.utc)
            days_old = (now - updated_dt).total_seconds() / 86400
            if days_old >= 45:
                print(f"🔄 Token for {account_name} is {days_old:.1f} days old. Refreshing...")
                res = refresh_long_lived_token(token)
                new_token = res["access_token"]
                now_str = now.isoformat()
                update_account_state(account_name, access_token=new_token, token_updated_at=now_str)
                print(f"✅ Token for {account_name} refreshed successfully.")
                return new_token
        except Exception as e:
            print(f"⚠️ Failed checking token age for {account_name}: {e}")

    return token


def schedule_video_time(account_name: str, cfg: Optional[Dict[str, Any]] = None) -> str:
    """
    Computes scheduled_at ISO UTC time based on active hours, posts_per_day and jitter.
    """
    if cfg is None:
        cfg = load_config()
    acc_cfg = cfg.get("accounts", {}).get(account_name, {})
    hours_str = acc_cfg.get("active_hours", "09:00-23:00")
    jitter_min = acc_cfg.get("jitter_minutes", 25)

    try:
        start_h, end_h = [int(x.split(":")[0]) for x in hours_str.split("-")]
    except Exception:
        start_h, end_h = 9, 23

    now = datetime.datetime.now(timezone.utc)
    target_date = now.date()

    # If current hour is past active hours, schedule for tomorrow
    if now.hour >= end_h:
        target_date += datetime.timedelta(days=1)
        sched_hour = start_h
    elif now.hour < start_h:
        sched_hour = start_h
    else:
        sched_hour = now.hour + 1

    jitter = random.randint(-jitter_min, jitter_min)
    sched_dt = datetime.datetime(
        year=target_date.year,
        month=target_date.month,
        day=target_date.day,
        hour=sched_hour,
        minute=random.randint(0, 59),
        tzinfo=timezone.utc,
    ) + datetime.timedelta(minutes=jitter)

    if sched_dt <= now:
        sched_dt = now + datetime.timedelta(minutes=random.randint(15, 60))

    return sched_dt.isoformat()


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
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"Failed sending alert: {e}")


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
        public_base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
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


async def publish_due_video(video_record: Dict[str, Any], cfg: Dict[str, Any]) -> bool:
    """
    Publishes a single due video:
    Uploads to R2 / Direct server -> Instagram API -> Deletes temporary media.
    """
    vid_id = video_record["id"]
    account_name = video_record.get("account_name", "acc1")
    rendered_path_str = video_record.get("rendered_path")
    caption = video_record.get("caption", "")

    if not rendered_path_str or not Path(rendered_path_str).exists():
        update_video(vid_id, status="FAILED", error_msg="Rendered file does not exist")
        return False

    rendered_path = Path(rendered_path_str)

    # Check account state
    acc_state = get_account_state(account_name)
    if acc_state and acc_state.get("is_paused"):
        print(f"⏸️ Account {account_name} is paused. Skipping video ID {vid_id}")
        return False

    # Get credentials for this account
    ig_user_id = os.getenv(f"IG_{account_name.upper()}_USER_ID", "").strip()
    access_token = check_and_refresh_token(account_name) or os.getenv(f"IG_{account_name.upper()}_ACCESS_TOKEN", "").strip()

    if not (ig_user_id and access_token):
        print(f"⚠️ Instagram credentials for {account_name} not configured in .env (IG_{account_name.upper()}_USER_ID/ACCESS_TOKEN)")
        return False

    if not is_r2_configured() and not os.getenv("PUBLIC_BASE_URL", "").strip():
        print(f"⚠️ Neither Cloudflare R2 nor PUBLIC_BASE_URL configured, cannot publish video ID {vid_id}")
        return False

    print(f"📤 [Publisher] Starting publish flow for video ID {vid_id} -> {account_name}...")

    try:
        # Context manager guarantees cleanup in finally block
        with temp_public_video_url(rendered_path) as public_url:
            print(f"   Public Video URL: {public_url}")
            media_id = publish_reel(
                ig_user_id=ig_user_id,
                access_token=access_token,
                video_public_url=public_url,
                caption=caption,
            )

        now_str = datetime.datetime.now(timezone.utc).isoformat()
        update_video(vid_id, status="POSTED", ig_media_id=media_id)
        update_account_state(account_name, last_post_at=now_str)
        print(f"🎉 Successfully published Reel! IG Media ID: {media_id}")

        # Immediately delete rendered_path to save 500 MB Volume space
        rendered_path.unlink(missing_ok=True)

        # Notify admin of publication progress and daily quota
        try:
            from modules.database import get_daily_posted_count
            posted_today = get_daily_posted_count(account_name=account_name)
            target_ppd = int(cfg.get("accounts", {}).get(account_name, {}).get("posts_per_day", 3))
            alert_text = (
                f"🎬 <b>Новый Reel #{vid_id} опубликован!</b>\n"
                f"Профиль: <code>{account_name}</code>\n"
                f"IG Media ID: <code>{media_id}</code>\n\n"
                f"📊 <b>Выложено сегодня:</b> {posted_today} из {target_ppd} роликов."
            )
            if posted_today >= target_ppd:
                alert_text += f"\n🏆 <i>Дневная норма для {account_name} выполнена на 100%!</i>"
            await send_telegram_alert(alert_text)
        except Exception as e:
            print(f"Failed to send publish notification: {e}")

        return True

    except InstagramPublishError as e:
        err_msg = str(e)
        print(f"❌ [Publisher] InstagramPublishError: {err_msg}")
        # Pause ONLY this account
        set_account_paused(account_name, True, reason=err_msg)
        # Keep video APPROVED so it can be retried once resumed
        update_video(vid_id, status="APPROVED", error_msg=err_msg)
        # Alert admin in Telegram
        await send_telegram_alert(f"Аккаунт {account_name} поставлен на паузу из-за ошибки публикации:\n{err_msg}")
        return False

    except Exception as e:
        err_msg = str(e)
        print(f"❌ [Publisher] Unexpected error: {err_msg}")
        update_video(vid_id, status="FAILED", error_msg=err_msg)
        rendered_path.unlink(missing_ok=True)
        return False


async def run_publisher_tick():
    """Checks all accounts and publishes due approved videos."""
    cfg = load_config()
    accounts = list(cfg.get("accounts", {}).keys())

    for acc in accounts:
        # Initialize account in DB if not exists
        token_env = os.getenv(f"IG_{acc.upper()}_ACCESS_TOKEN", "")
        init_account(acc, access_token=token_env)

        due_videos = get_due_approved_videos(acc)
        for vid in due_videos:
            await publish_due_video(vid, cfg)
            # 1 video per loop tick to keep system load minimal
            break
