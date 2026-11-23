import asyncio
import hashlib
import os
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import uvicorn

# Ensure root directory is on PYTHONPATH
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from modules.bot_control import get_bot, is_bot_configured, send_video_for_review, start_bot_polling
from modules.collector import collect_from_all_channels, scan_input_local
from modules.config import (
    cleanup_volume_storage,
    ensure_data_dirs,
    get_available_backgrounds,
    get_available_music,
    get_ffmpeg_bin,
    get_ffprobe_bin,
    get_logger,
    get_volume_stats,
    load_config,
)
from modules.database import (
    count_active_queue,
    get_account_state,
    get_due_approved_videos,
    get_video_by_id,
    get_videos_by_status,
    init_db,
    update_video,
)
from modules.publisher import (
    check_and_refresh_token,
    publish_due_video,
    reschedule_overdue_videos,
    schedule_video_time,
    send_telegram_alert,
)
from modules.renderer import RENDER_LOCK, get_duration, render_reel
from modules.reviewer import review_video
from modules.studio_ui import app as studio_app, cleanup_old_test_renders

logger = get_logger("main")


def compute_banner_hash() -> str:
    """Computes SHA256 of banner_green.mp4 + prep_banner.py to avoid rebuilding on every restart."""
    hasher = hashlib.sha256()
    for p in (PROJECT_ROOT / "assets" / "banner_green.mp4", PROJECT_ROOT / "scripts" / "prep_banner.py"):
        if p.exists():
            with open(p, "rb") as f:
                while chunk := f.read(65536):
                    hasher.update(chunk)
    return hasher.hexdigest()


# --- Background Worker 1: Video Rendering (Strictly 1 at a time) ---
async def render_worker_loop():
    """
    Picks 'NEW' video circles from the database and renders them through FFmpeg.
    Enforces strictly 1 render job at a time to keep RAM under 4-8 GB.
    """
    logger.info("🎬 [Render Worker] Started. Monitoring NEW videos in SQLite...")
    masks_dir = PROJECT_ROOT / "assets" / "masks"
    masks_dir.mkdir(parents=True, exist_ok=True)
    rendered_dir = PROJECT_ROOT / "data" / "rendered"
    rendered_dir.mkdir(parents=True, exist_ok=True)
    last_disk_full_alert_ts = 0.0

    while True:
        vid_id = None
        try:
            cfg = load_config()
            new_videos = get_videos_by_status("NEW")

            if not new_videos:
                await asyncio.sleep(5)
                continue

            # Pick the oldest NEW video
            vid = new_videos[0]
            vid_id = vid["id"]
            raw_path_str = vid.get("raw_path")
            acc_name = vid.get("account_name") or "acc1"

            if not raw_path_str or not Path(raw_path_str).exists():
                logger.warning(f"⚠️ Video #{vid_id} raw file not found: {raw_path_str}")
                update_video(vid_id, status="FAILED", error_msg="Raw input file missing")
                continue

            raw_path = Path(raw_path_str)
            logger.info(f"⏳ [Render Worker] Starting render for Video #{vid_id} (profile: {acc_name})...")
            update_video(vid_id, status="PROCESSING")

            # Resolve account profile configuration
            acc_cfg = cfg.get("accounts", {}).get(acc_name, {})
            bg_candidates = get_available_backgrounds(acc_name, cfg)

            if not bg_candidates:
                logger.error(f"❌ No background video found for {acc_name}. Video #{vid_id} paused.")
                update_video(vid_id, status="FAILED", error_msg=f"No background video found for {acc_name}")
                await asyncio.sleep(5)
                continue

            bg_path = random.choice(bg_candidates)

            # Banner Alpha (assets/ first, container storage, not on 500MB Volume)
            banner_alpha_path = PROJECT_ROOT / "assets" / "banner_alpha.mov"
            if not banner_alpha_path.exists():
                banner_alpha_cfg = PROJECT_ROOT / cfg.get("paths", {}).get("banner_alpha", "assets/banner_alpha.mov")
                if banner_alpha_cfg.exists():
                    banner_alpha_path = banner_alpha_cfg

            if not banner_alpha_path.exists():
                logger.error(f"❌ Alpha banner {banner_alpha_path} missing! Run scripts/prep_banner.py first.")
                update_video(vid_id, status="FAILED", error_msg="Banner alpha file missing")
                await asyncio.sleep(5)
                continue

            # Music (Volume data/ first, then config/assets, excluding hidden_assets)
            music_vol = float(acc_cfg.get("music_volume", 0.25))
            music_path = None
            if music_vol > 0.0:
                music_candidates = get_available_music(cfg)
                if music_candidates:
                    music_path = random.choice(music_candidates)
                else:
                    logger.info(f"ℹ️ No music files found; Video #{vid_id} rendering with voice audio only.")
            else:
                logger.info(f"🔇 Music disabled (volume={music_vol}); Video #{vid_id} rendering voice audio only.")

            # Output path
            timestamp_str = int(time.time())
            output_path = rendered_dir / f"reel_{acc_name}_{vid_id}_{timestamp_str}.mp4"
            mask_path = masks_dir / f"mask_{acc_cfg.get('shape', 'circle')}_{acc_cfg.get('circle_size', 800)}_{acc_cfg.get('corner_radius', 120)}.png"

            # Check free disk space before running FFmpeg to prevent crash / disk I/O error
            from modules.config import get_volume_breakdown, cleanup_volume_storage
            vbreak = get_volume_breakdown()
            if vbreak.get("free_mb", 500) < 60:
                logger.warning(f"⚠️ Low disk space before render ({vbreak.get('free_mb')} MB free). Triggering cleanup...")
                cleanup_volume_storage()
                vbreak = get_volume_breakdown()

            if vbreak.get("free_mb", 500) < 50:
                now_ts = time.time()
                if now_ts - last_disk_full_alert_ts > 3600:
                    last_disk_full_alert_ts = now_ts
                    from modules.publisher import send_telegram_alert
                    await send_telegram_alert(
                        f"🚨 <b>Авария: Диск Volume переполнен!</b>\n\n"
                        f"Свободно всего <b>{vbreak.get('free_mb'):.1f} МБ</b> (занято {vbreak.get('used_mb'):.1f} / 500 МБ).\n"
                        f"Рендеринг ролика #{vid_id} приостановлен, чтобы не повредить базу данных SQLite.\n\n"
                        f"💡 Откройте в боте <b>«⚙️ Управление → 💾 Диск и очистка»</b> и освободите место."
                    )
                update_video(vid_id, status="NEW")
                await asyncio.sleep(60)
                continue

            # Execute FFmpeg render in separate thread to avoid blocking asyncio loop
            t0 = time.time()
            async with RENDER_LOCK:
                rendered_file = await asyncio.to_thread(
                    render_reel,
                    circle_path=raw_path,
                    bg_path=bg_path,
                    banner_alpha_path=banner_alpha_path,
                    music_path=music_path,
                    output_path=output_path,
                    mask_path=mask_path,
                    banner_y=acc_cfg.get("banner_y", 0),
                    banner_scale=acc_cfg.get("banner_scale", 1.0),
                    banner_x_offset=acc_cfg.get("banner_x_offset", 0),
                    circle_size=acc_cfg.get("circle_size", 800),
                    circle_y=acc_cfg.get("circle_y", 680),
                    circle_x_offset=acc_cfg.get("circle_x_offset", 0),
                    shape=acc_cfg.get("shape", "circle"),
                    corner_radius=acc_cfg.get("corner_radius", 120),
                    circle_border_px=acc_cfg.get("circle_border_px", 3),
                    circle_shadow=acc_cfg.get("circle_shadow", True),
                    bg_dim=acc_cfg.get("bg_dim", 0.15),
                    bg_blur=acc_cfg.get("bg_blur", 0),
                    trim_start_silence=acc_cfg.get("trim_start_silence", False),
                    music_volume=float(acc_cfg.get("music_volume", 0.25)),
                    ducking_strength=int(acc_cfg.get("ducking_strength", 4)),
                    music_start_offset=float(acc_cfg.get("music_start_offset", 0.0)),
                    auto_music_by_loudness=bool(acc_cfg.get("auto_music_by_loudness", False)),
                    loudness_threshold_db=float(acc_cfg.get("loudness_threshold_db", -28.0)),
                    end_fade_video=float(acc_cfg.get("end_fade_video", 0.4)),
                    end_fade_audio=float(acc_cfg.get("end_fade_audio", 0.4)),
                    uniquify_enabled=bool(acc_cfg.get("uniquify_enabled", True)),
                )
            render_elapsed = time.time() - t0
            logger.info(f"✨ Video #{vid_id} rendered in {render_elapsed:.1f}s -> {rendered_file.name}")

            # Run Quality Review
            dur = get_duration(rendered_file)
            qa = await asyncio.to_thread(review_video, rendered_file)
            logger.info(f"🔍 Video #{vid_id} QA result: {qa.get('status')} ({qa.get('reason')})")

            autopilot = cfg.get("autopilot", cfg.get("telegram", {}).get("autopilot", False))

            if qa.get("passed"):
                # Clean up source raw file immediately after QA pass to protect 500 MB Volume
                if raw_path and str(raw_path.resolve()).startswith(str((PROJECT_ROOT / "data" / "raw").resolve())):
                    try:
                        raw_path.unlink(missing_ok=True)
                        logger.info(f"🧹 Cleaned up source raw file: {raw_path.name}")
                    except Exception as e:
                        logger.warning(f"Could not delete raw file {raw_path}: {e}")

                existing_caption = vid.get("caption")
                acc_default_caption = acc_cfg.get("default_caption")
                cfg_captions = cfg.get("default_captions", [])
                fallback_caption = (
                    random.choice(cfg_captions) if cfg_captions else "Новый Reel! 🔥"
                )
                caption = existing_caption or acc_default_caption or qa.get("caption") or fallback_caption
                if autopilot:
                    scheduled_at = schedule_video_time(acc_name, cfg)
                    update_video(
                        vid_id,
                        status="APPROVED",
                        rendered_path=str(rendered_file),
                        caption=caption,
                        scheduled_at=scheduled_at,
                        duration=dur,
                        qa_score=10.0,
                    )
                    logger.info(f"⚡ [Autopilot] Video #{vid_id} approved and scheduled for {scheduled_at}")
                else:
                    update_video(
                        vid_id,
                        status="NEEDS_REVIEW",
                        rendered_path=str(rendered_file),
                        caption=caption,
                        duration=dur,
                        qa_score=9.0,
                    )
                    logger.info(f"⏳ Video #{vid_id} moved to NEEDS_REVIEW queue.")
                    if is_bot_configured():
                        bot = get_bot()
                        if bot:
                            updated_rec = get_video_by_id(vid_id)
                            asyncio.create_task(send_video_for_review(bot, updated_rec))
            elif qa.get("status") == "NEEDS_REVIEW":
                existing_caption = vid.get("caption")
                acc_default_caption = acc_cfg.get("default_caption")
                cfg_captions = cfg.get("default_captions", [])
                fallback_caption = (
                    random.choice(cfg_captions) if cfg_captions else "Новый Reel! 🔥"
                )
                caption = existing_caption or acc_default_caption or qa.get("caption") or fallback_caption
                update_video(
                    vid_id,
                    status="NEEDS_REVIEW",
                    rendered_path=str(rendered_file),
                    caption=caption,
                    duration=dur,
                    qa_score=6.0,
                    error_msg=qa.get("reason"),
                )
                if is_bot_configured():
                    bot = get_bot()
                    if bot:
                        updated_rec = get_video_by_id(vid_id)
                        asyncio.create_task(send_video_for_review(bot, updated_rec))
            else:
                update_video(
                    vid_id,
                    status="FAILED",
                    duration=dur,
                    qa_score=2.0,
                    error_msg=qa.get("reason"),
                )
                logger.warning(f"❌ Video #{vid_id} failed QA: {qa.get('reason')}")

        except Exception as e:
            logger.error(f"💥 Error in render worker: {e}", exc_info=True)
            if vid_id is not None:
                try:
                    update_video(vid_id, status="FAILED", error_msg=str(e)[:500])
                except Exception:
                    pass
            await asyncio.sleep(5)


# --- Background Worker 2: Scheduled Publishing ---
async def publisher_worker_loop():
    """
    Checks the database every 60 seconds for APPROVED videos whose scheduled_at <= now.
    Uploads them to Cloudflare R2, publishes via Instagram Graph API, and deletes R2 files.
    """
    logger.info("📤 [Publisher Worker] Started. Monitoring APPROVED videos for publication...")
    while True:
        try:
            cfg = load_config()
            accounts = list(cfg.get("accounts", {}).keys())

            for acc in accounts:
                try:
                    check_and_refresh_token(acc)
                except Exception as e:
                    logger.warning(f"Token refresh check failed for {acc}: {e}")

                acc_state = get_account_state(acc)
                if acc_state and acc_state.get("is_paused"):
                    logger.debug(f"Account '{acc}' is paused. Skipping scheduled publishing.")
                    continue

                # 1. Overdue queue check: if >= 2 videos are overdue (> 20 min), reschedule safely to avoid burst
                now_utc = datetime.datetime.now(timezone.utc)
                cutoff_20m = (now_utc - datetime.timedelta(minutes=20)).isoformat()
                from modules.database import get_db_connection
                with get_db_connection() as conn:
                    overdue_rows = conn.execute(
                        "SELECT id FROM videos WHERE status = 'APPROVED' AND account_name = ? AND scheduled_at < ?",
                        (acc, cutoff_20m),
                    ).fetchall()

                if len(overdue_rows) >= 2:
                    logger.info(f"⏰ Found {len(overdue_rows)} overdue approved videos for '{acc}' (>20m). Rescheduling...")
                    rescheduled = reschedule_overdue_videos(acc, cfg, min_overdue_minutes=20)
                    if rescheduled:
                        await send_telegram_alert(
                            f"⏰ <b>График публикаций для {acc} автоматически обновлён</b>\n\n"
                            f"Перенесено просроченных роликов: <b>{len(rescheduled)}</b> шт.\n"
                            f"Ближайший выйдет: <code>{rescheduled[0]['human_time']}</code>",
                            is_alert=False,
                        )

                # 2. Anti-burst protection: check last_post_at from account state
                acc_cfg = cfg.get("accounts", {}).get(acc, {})
                hours_str = acc_cfg.get("active_hours", "09:00-23:00")
                posts_per_day = max(1, int(acc_cfg.get("posts_per_day", 3)))
                try:
                    start_h, end_h = [int(x.split(":")[0]) for x in hours_str.split("-")]
                except Exception:
                    start_h, end_h = 9, 23
                total_active_minutes = max(60, (end_h - start_h) * 60)
                interval_minutes = max(15, total_active_minutes // posts_per_day)
                min_gap_minutes = max(15, min(30, interval_minutes // 2))

                last_post_at_str = acc_state.get("last_post_at") if acc_state else None
                if last_post_at_str:
                    try:
                        lp_dt = datetime.datetime.fromisoformat(last_post_at_str.replace("Z", "+00:00"))
                        if lp_dt.tzinfo is None:
                            lp_dt = lp_dt.replace(tzinfo=timezone.utc)
                        elapsed_sec = (now_utc - lp_dt).total_seconds()
                        if elapsed_sec < min_gap_minutes * 60:
                            logger.info(f"⏳ Anti-burst: last post for '{acc}' was {int(elapsed_sec // 60)}m ago (< {min_gap_minutes}m min gap). Postponing next post.")
                            reschedule_overdue_videos(acc, cfg, min_overdue_minutes=0)
                            continue
                    except Exception as ex:
                        logger.warning(f"Error checking last_post_at anti-burst for {acc}: {ex}")

                due_videos = get_due_approved_videos(acc)
                if due_videos:
                    for vid in due_videos:
                        logger.info(f"🚀 Publishing due video #{vid['id']} for account '{acc}'...")
                        published = await publish_due_video(vid, cfg)
                        if published:
                            logger.info(f"✅ Video #{vid['id']} successfully published to Instagram!")
                            try:
                                from modules.publisher import get_now_msk, send_telegram_alert
                                from modules.database import get_daily_posted_count
                                from modules.bot_control import sync_and_get_accounts
                                accounts_list = sync_and_get_accounts(cfg)
                                total_target = sum(a.get("posts_per_day", 3) for a in accounts_list)
                                total_posted = get_daily_posted_count()
                                today_date_str = get_now_msk().strftime("%Y-%m-%d")
                                if total_posted >= total_target and total_target > 0:
                                    if getattr(publisher_worker_loop, "_last_completed_day", None) != today_date_str:
                                        publisher_worker_loop._last_completed_day = today_date_str
                                        await send_telegram_alert(
                                            f"🏆 <b>Все ролики на сегодня успешно опубликованы!</b>\n\n"
                                            f"📊 Выложено за сегодня: <b>{total_posted} из {total_target}</b> роликов.\n"
                                            f"Все подключённые аккаунты выполнили суточную норму! 🎉\n\n"
                                            f"Следующие публикации запланированы на завтра в активные часы (09:00 - 23:00 МСК)."
                                        )
                            except Exception as e:
                                logger.warning(f"Error checking daily completion alert: {e}")
                        # Process 1 video per loop tick to maintain low memory & network impact
                        break

            await asyncio.sleep(60)
        except Exception as e:
            logger.error(f"Error in publisher worker: {e}", exc_info=True)
            await asyncio.sleep(60)


# --- Background Worker 3: Local Input Folder Scanner ---
async def local_scanner_loop():
    """Periodically scans data/input_local/ for manually dropped videos."""
    logger.info("📥 [Local Scanner] Started. Monitoring data/input_local/...")
    while True:
        try:
            count = scan_input_local()
            if count > 0:
                logger.info(f"📥 [Local Scanner] Added {count} new videos from data/input_local/")
            await asyncio.sleep(30)
        except Exception as e:
            logger.error(f"Error in local scanner: {e}")
            await asyncio.sleep(30)


async def ensure_banner_prepared():
    """Checks and prepares banner alpha MOV in container filesystem (assets/) without exhausting 500 MB Volume."""
    banner_alpha = PROJECT_ROOT / "assets" / "banner_alpha.mov"
    hash_file = PROJECT_ROOT / "assets" / "banner_alpha.hash"
    banner_green = PROJECT_ROOT / "assets" / "banner_green.mp4"

    if not banner_green.exists():
        logger.warning(f"⚠️ Source banner file not found at {banner_green}")
        return

    current_hash = compute_banner_hash()
    cached_hash = ""
    if hash_file.exists():
        try:
            cached_hash = hash_file.read_text(encoding="utf-8").strip()
        except Exception:
            cached_hash = ""

    needs_rebuild = (not banner_alpha.exists()) or (cached_hash != current_hash)
    if needs_rebuild:
        logger.info(f"🎬 Preparing alpha banner (container disk) -> {banner_alpha} ...")
        try:
            from scripts.prep_banner import prep_banner
            banner_alpha.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(prep_banner, input_banner=banner_green, output_alpha=banner_alpha, test_frame=False, duration=14.0)
            hash_file.write_text(current_hash, encoding="utf-8")
            logger.info("✅ Alpha banner created and cached successfully!")
        except Exception as e:
            logger.error(f"❌ Failed to prepare banner: {e}")
    else:
        logger.info("✨ Cached banner_alpha.mov is up to date (hash match).")


# --- Background Worker 4: Daily Summary Report ---
async def daily_report_worker_loop():
    """Sends full daily summary report to admin at 23:00 MSK."""
    logger.info("📊 [Daily Report Worker] Monitoring daily publication stats (MSK timezone)...")
    last_sent_date = ""
    while True:
        try:
            from modules.publisher import get_now_msk
            now_msk = get_now_msk()
            today_str = now_msk.strftime("%Y-%m-%d")

            # Send once per day at 23:00 MSK (end of active publication window)
            if now_msk.hour == 23 and last_sent_date != today_str:
                from modules.bot_control import get_daily_summary_text
                from modules.publisher import send_telegram_alert

                report = get_daily_summary_text()
                await send_telegram_alert(f"🏁 <b>Итоги дня (23:00 МСК):</b>\n\n{report}")
                last_sent_date = today_str
                logger.info(f"📊 Daily summary report sent for {today_str} at 23:00 MSK")
        except Exception as e:
            logger.error(f"Error in daily report worker: {e}")
        await asyncio.sleep(300)


# --- Main Application Orchestrator ---
async def collector_worker_loop():
    """Background collector task running public channel collector every 15 minutes."""
    await asyncio.sleep(10)
    last_empty_alert_ts = 0.0
    while True:
        try:
            cfg = load_config()
            collect_enabled = cfg.get("telegram", {}).get("channel_collection_enabled", False)
            if not collect_enabled:
                logger.info("⏸️ [Collector Task] Channel collection is disabled in settings. Skipping.")
                await asyncio.sleep(15 * 60)
                continue

            logger.info("🔍 [Collector Task] Checking Telegram channels for new round videos...")
            count = await asyncio.to_thread(collect_from_all_channels)
            active_q = count_active_queue()
            if count > 0:
                logger.info(f"📥 [Collector Task] Successfully collected {count} new round videos. (Queue: {active_q})")
            elif active_q == 0 and collect_enabled:
                # Active queue is completely empty AND collector found 0 new circles!
                now_ts = time.time()
                # Cooldown of 3 hours (10800s) to avoid spamming admin
                if now_ts - last_empty_alert_ts > 10800:
                    last_empty_alert_ts = now_ts
                    from modules.publisher import send_telegram_alert

                    await send_telegram_alert(
                        "⚠️ <b>Внимание: кружки для публикации закончились!</b>\n\n"
                        "Очередь видео пуста (0 роликов). Во всех подключённых Telegram-каналах закончились новые кружки или исчерпан архив.\n\n"
                        "💡 <b>Как возобновить работу:</b>\n"
                        "• Добавьте новые публичные каналы командой: <code>/add_channel &lt;имя&gt;</code>\n"
                        "• Или перешлите любой кружок прямо в этот чат с ботом для публикации!"
                    )
                    logger.warning("🚨 Alert sent to admin: Queue is empty and no new circles in channels.")
        except Exception as e:
            logger.error(f"Error in collector worker loop: {e}", exc_info=True)
        await asyncio.sleep(15 * 60)


async def main():
    logger.info("=" * 60)
    logger.info("🚀 REELS FACTORY — High-Performance Automation Farm")
    logger.info("=" * 60)

    # 0. Ensure persistent volume directories exist and purge heavy volume files
    ensure_data_dirs()
    clean_res = cleanup_volume_storage()
    if clean_res.get("freed_mb", 0) > 0:
        logger.info(f"🧹 Volume cleaned on startup: freed {clean_res['freed_mb']} MB ({len(clean_res.get('cleaned_files', []))} files)")
    vol_stats = get_volume_stats()
    for p, s in vol_stats.items():
        logger.info(f"💾 Storage [{p}]: {s['used_mb']} / {s['total_mb']} MB ({s['used_pct']}%)")

    # 1. Verify binaries
    try:
        ffmpeg_bin = get_ffmpeg_bin()
        ffprobe_bin = get_ffprobe_bin()
        logger.info(f"🔧 FFmpeg:  {ffmpeg_bin}")
        logger.info(f"🔧 FFprobe: {ffprobe_bin}")
    except Exception as e:
        logger.error(f"❌ FFmpeg check failed: {e}")
        sys.exit(1)

    # 2. Initialize Database and recover stuck jobs
    init_db()
    logger.info(f"🗄️ Database initialized at {PROJECT_ROOT / 'data' / 'state.db'}")
    from modules.database import recover_stuck_videos
    rec_res = recover_stuck_videos()
    if any(rec_res.values()):
        logger.info(f"🔄 Recovered stuck videos on startup: {rec_res}")

    # 3. Initial local scan
    scan_count = scan_input_local()
    if scan_count > 0:
        logger.info(f"📥 Initial local scan added {scan_count} videos to queue.")

    # 4. Launch FastAPI Studio Server IMMEDIATELY so healthcheck & Railway proxy respond in <1s
    port = int(os.getenv("PORT", 8080))
    logger.info(f"🌐 Launching Apple Studio & Control Center on http://0.0.0.0:{port} ...")
    server_config = uvicorn.Config(
        studio_app,
        host="0.0.0.0",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(server_config)

    # 5. Prepare task list (with async banner prep)
    tasks = [
        asyncio.create_task(server.serve()),
        asyncio.create_task(ensure_banner_prepared()),
        asyncio.create_task(render_worker_loop()),
        asyncio.create_task(publisher_worker_loop()),
        asyncio.create_task(local_scanner_loop()),
    ]

    # 6. Telegram Control Bot
    if is_bot_configured():
        logger.info("🤖 Starting Telegram Management Bot (aiogram)...")
        tasks.append(asyncio.create_task(start_bot_polling()))
    else:
        logger.info("ℹ️ Telegram Bot token not configured in .env. Skipping bot polling.")

    # 7. Telegram Web Scraper Collector (every 15 min, smart buffer protection)
    logger.info("📡 Starting Telegram Collector worker (web scraper without keys, 15m interval)...")
    tasks.append(asyncio.create_task(collector_worker_loop()))

    # 8. Daily Summary Report Task
    tasks.append(asyncio.create_task(daily_report_worker_loop()))

    logger.info("✅ All Reels Factory services are running smoothly.")

    # Wait for all background tasks
    try:
        await asyncio.gather(*tasks)
    except (asyncio.CancelledError, KeyboardInterrupt):
        logger.info("🛑 Shutting down Reels Factory...")
        for t in tasks:
            t.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nReels Factory terminated by user.")
