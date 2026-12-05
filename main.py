import asyncio
import hashlib
import os
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict

import uvicorn

# Ensure root directory is on PYTHONPATH
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from modules.bot_control import get_bot, is_bot_configured, send_autopilot_forward_notice, send_video_for_review, start_bot_polling
from modules.collector import collect_from_all_channels, scan_input_local
from modules.config import (
    cleanup_volume_storage,
    ensure_data_dirs,
    get_available_backgrounds,
    get_available_music,
    get_ffmpeg_bin,
    get_ffprobe_bin,
    get_logger,
    get_volume_breakdown,
    get_volume_stats,
    load_config,
    resolve_project_path,
    save_config,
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
    run_publisher_cycle,
    schedule_video_time,
    send_telegram_alert,
)
from modules.renderer import RENDER_LOCK, get_duration, render_reel
from modules.reviewer import generate_hook_title, review_video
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
def _resolve_render_caption(vid: Dict[str, Any], acc_cfg: Dict[str, Any], cfg: Dict[str, Any], qa: Dict[str, Any]) -> str:
    """Chooses caption prioritizing manual user caption, then AI SEO keywords (+ profile footer), capped at 2200 chars."""
    import random as _rnd
    max_len = 2200
    existing_caption = str(vid.get("caption") or "").strip()
    if existing_caption:
        return existing_caption[:max_len]
    acc_default_caption = str(acc_cfg.get("default_caption") or "").strip()
    raw_ai_cap = qa.get("caption")
    ai_cap = raw_ai_cap.strip() if isinstance(raw_ai_cap, str) else ""
    if qa.get("ai_used") and ai_cap and acc_default_caption and acc_cfg.get("ai_seo_append", True):
        footer = acc_default_caption[:800]
        sep = "\n\n"
        budget = max(0, max_len - len(footer) - len(sep))
        return f"{ai_cap[:budget].rstrip()}{sep}{footer}"[:max_len]
    if qa.get("ai_used") and ai_cap:
        return ai_cap[:max_len]
    cfg_captions = cfg.get("default_captions") or ["Новый Reel! 🔥"]
    fallback_caption = str(_rnd.choice(cfg_captions) or "Новый Reel! 🔥").strip()
    return (acc_default_caption or ai_cap or fallback_caption)[:max_len]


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
        rendered_file: Optional[Path] = None
        try:
            cfg = load_config()
            new_videos = get_videos_by_status("NEW")

            if not new_videos:
                # Periodically recover any PROCESSING/PUBLISHING rows stuck >20m at runtime
                if int(time.time()) % 60 < 5:
                    from modules.database import recover_stuck_videos
                    await asyncio.to_thread(recover_stuck_videos, None, 20)
                await asyncio.sleep(5)
                continue

            # Pick the oldest NEW video
            vid = new_videos[0]
            vid_id = vid["id"]
            raw_path_str = vid.get("raw_path")
            acc_name = vid.get("account_name") or "acc1"

            raw_path = resolve_project_path(raw_path_str)
            if not raw_path or not raw_path.exists():
                logger.warning(f"⚠️ Video #{vid_id} raw file not found: {raw_path_str}")
                update_video(vid_id, status="FAILED", error_msg="Raw input file missing")
                continue

            logger.info(f"⏳ [Render Worker] Starting render for Video #{vid_id} (profile: {acc_name})...")
            update_video(vid_id, status="PROCESSING")

            # Resolve account profile configuration (null-safe)
            accs_dict = (cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}
            acc_cfg = accs_dict.get(acc_name)
            if not isinstance(acc_cfg, dict):
                acc_cfg = {}
            paths_dict = (cfg.get("paths") or {}) if isinstance(cfg, dict) else {}
            bg_candidates = get_available_backgrounds(acc_name, cfg)

            if not bg_candidates:
                logger.error(f"❌ No background video found for {acc_name}. Video #{vid_id} paused.")
                update_video(vid_id, status="FAILED", error_msg=f"No background video found for {acc_name}")
                await asyncio.sleep(5)
                continue

            pref_bg = str(acc_cfg.get("preferred_bg") or "").strip()
            bg_path = next((p for p in bg_candidates if p.name == pref_bg), None) if pref_bg else None
            if bg_path is None:
                bg_path = random.choice(bg_candidates)

            # Custom banner in paths.banner_custom/banner_alpha takes priority, then default assets/banner_alpha.mov
            banner_alpha_path = None
            custom_b_str = str(paths_dict.get("banner_custom") or "").strip()
            if custom_b_str:
                cand_custom = resolve_project_path(custom_b_str)
                if cand_custom and cand_custom.exists():
                    banner_alpha_path = cand_custom
            if banner_alpha_path is None:
                default_banner = PROJECT_ROOT / "assets" / "banner_alpha.mov"
                if default_banner.exists():
                    banner_alpha_path = default_banner
                else:
                    banner_alpha_cfg = resolve_project_path(paths_dict.get("banner_alpha") or "assets/banner_alpha.mov")
                    if banner_alpha_cfg and banner_alpha_cfg.exists():
                        banner_alpha_path = banner_alpha_cfg

            if not banner_alpha_path or not banner_alpha_path.exists():
                logger.error(f"❌ Alpha banner {banner_alpha_path} missing! Run scripts/prep_banner.py first.")
                update_video(vid_id, status="FAILED", error_msg="Banner alpha file missing")
                await asyncio.sleep(5)
                continue

            # Music (respects music_mode, preferred_music, and music_volume)
            music_mode = str(acc_cfg.get("music_mode") or "auto").lower()
            music_vol = float(acc_cfg.get("music_volume", 0.25))
            music_path = None
            if music_mode != "off" and music_vol > 0.0:
                music_candidates = get_available_music(cfg)
                if music_candidates:
                    pref_mus = str(acc_cfg.get("preferred_music") or "").strip()
                    music_path = next((m for m in music_candidates if m.name == pref_mus), None) if pref_mus else None
                    if music_path is None:
                        music_path = random.choice(music_candidates)
                else:
                    logger.info(f"ℹ️ No music files found; Video #{vid_id} rendering with voice audio only.")
            else:
                logger.info(f"🔇 Music disabled (mode={music_mode}, volume={music_vol}); Video #{vid_id} rendering voice audio only.")

            # Output path (even circle size matches renderer scaling & mask)
            timestamp_str = int(time.time())
            output_path = rendered_dir / f"reel_{acc_name}_{vid_id}_{timestamp_str}.mp4"
            raw_csize = int(acc_cfg.get("circle_size", 800) or 800)
            even_csize = max(2, (raw_csize // 2) * 2)
            mask_path = masks_dir / f"mask_{acc_cfg.get('shape', 'circle')}_{even_csize}_{acc_cfg.get('corner_radius', 120)}.png"

            # Check free disk space before running FFmpeg to prevent crash / disk I/O error
            vbreak = get_volume_breakdown()
            if vbreak.get("free_mb", 500) < 60:
                logger.warning(f"⚠️ Low disk space before render ({vbreak.get('free_mb')} MB free). Triggering cleanup...")
                await asyncio.to_thread(cleanup_volume_storage)
                vbreak = get_volume_breakdown()

            if vbreak.get("free_mb", 500) < 50:
                now_ts = time.time()
                if now_ts - last_disk_full_alert_ts > 3600:
                    last_disk_full_alert_ts = now_ts
                    await send_telegram_alert(
                        f"🚨 <b>Авария: Диск Volume переполнен!</b>\n\n"
                        f"Свободно всего <b>{vbreak.get('free_mb'):.1f} МБ</b> (занято {vbreak.get('used_mb'):.1f} / 500 МБ).\n"
                        f"Рендеринг ролика #{vid_id} приостановлен, чтобы не повредить базу данных SQLite.\n\n"
                        f"💡 Откройте в боте <b>«⚙️ Управление → 💾 Диск и очистка»</b> и освободите место."
                    )
                update_video(vid_id, status="NEW")
                await asyncio.sleep(60)
                continue

            # Resolve optional 0-3.2s retention hook text and safer encoding quality
            hook_text_val = None
            if bool(acc_cfg.get("hook_enabled", False)):
                hook_pool = acc_cfg.get("hook_texts")
                if isinstance(hook_pool, list) and hook_pool:
                    hook_text_val = str(random.choice(hook_pool) or "").strip() or None
                elif isinstance(hook_pool, str) and hook_pool.strip():
                    opts = [ln.strip() for ln in hook_pool.splitlines() if ln.strip()]
                    if opts:
                        hook_text_val = random.choice(opts)
                if not hook_text_val:
                    hook_text_val = await asyncio.to_thread(generate_hook_title, raw_path, cfg)

            hq_encode = bool(acc_cfg.get("high_quality_encode", True))
            uniq_on = bool(acc_cfg.get("uniquify_enabled", True))
            eff_crf = int(acc_cfg.get("video_crf") or (23 if hq_encode else 25))
            if uniq_on and hq_encode:
                eff_crf = random.choice([max(20, eff_crf - 1), eff_crf, min(24, eff_crf + 1)])
            eff_maxrate = random.randint(3900, 4400) if uniq_on else 4000
            eff_profile = "main" if hq_encode else ""

            # Execute FFmpeg render in separate thread with timeout so hung FFmpeg never freezes worker
            t0 = time.time()
            async with RENDER_LOCK:
                rendered_file = await asyncio.wait_for(
                    asyncio.to_thread(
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
                    uniquify_enabled=uniq_on,
                    mirror_circle=bool(acc_cfg.get("mirror_circle", False)),
                    crf=eff_crf,
                    maxrate_kbps=eff_maxrate,
                    video_profile=eff_profile,
                    hook_text=hook_text_val,
                ),
                timeout=300,
            )
            render_elapsed = time.time() - t0
            logger.info(f"✨ Video #{vid_id} rendered in {render_elapsed:.1f}s -> {rendered_file.name}")

            # Check if admin rejected this video while it was rendering
            cur_rec = get_video_by_id(vid_id)
            if cur_rec and cur_rec.get("status") == "REJECTED":
                logger.info(f"🗑️ Video #{vid_id} was rejected mid-render; discarding rendered file.")
                if rendered_file and rendered_file.exists():
                    rendered_file.unlink(missing_ok=True)
                continue

            # Run Quality Review
            dur = await asyncio.to_thread(get_duration, rendered_file)
            qa = await asyncio.to_thread(review_video, rendered_file)
            logger.info(f"🔍 Video #{vid_id} QA result: {qa.get('status')} ({qa.get('reason')})")

            # Reload config AFTER FFmpeg/QA so mid-render changes (autopilot off, posts_per_day) apply immediately
            cfg = load_config()
            accs_after = (cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}
            acc_cfg = accs_after.get(acc_name) if isinstance(accs_after.get(acc_name), dict) else {}
            tg_after = (cfg.get("telegram") or {}) if isinstance(cfg, dict) else {}
            autopilot = bool(cfg.get("autopilot", False) or tg_after.get("autopilot", False))
            is_manual_forward = str(vid.get("source_key") or "").startswith("fwd_")

            def _log_bg_task(t: asyncio.Task) -> None:
                try:
                    exc = t.exception()
                    if exc:
                        logger.warning(f"Background notification task failed: {exc}")
                except asyncio.CancelledError:
                    pass

            if qa.get("passed"):
                # Clean up source raw file immediately after QA pass to protect 500 MB Volume
                if raw_path and str(raw_path.resolve()).startswith(str((PROJECT_ROOT / "data" / "raw").resolve())):
                    try:
                        raw_path.unlink(missing_ok=True)
                        logger.info(f"🧹 Cleaned up source raw file: {raw_path.name}")
                    except Exception as e:
                        logger.warning(f"Could not delete raw file {raw_path}: {e}")

                caption = _resolve_render_caption(vid, acc_cfg, cfg, qa)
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
                    if is_manual_forward and is_bot_configured():
                        bot = get_bot()
                        if bot:
                            updated_rec = get_video_by_id(vid_id)
                            if updated_rec:
                                t_notif = asyncio.create_task(send_autopilot_forward_notice(bot, updated_rec))
                                t_notif.add_done_callback(_log_bg_task)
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
                            if updated_rec:
                                t_rev = asyncio.create_task(send_video_for_review(bot, updated_rec))
                                t_rev.add_done_callback(_log_bg_task)
            elif qa.get("status") == "NEEDS_REVIEW":
                caption = _resolve_render_caption(vid, acc_cfg, cfg, qa)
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
                        if updated_rec:
                            t_rev = asyncio.create_task(send_video_for_review(bot, updated_rec))
                            t_rev.add_done_callback(_log_bg_task)
            else:
                fail_reason = qa.get("reason") or "QA failed"
                if rendered_file and rendered_file.exists():
                    try:
                        rendered_file.unlink(missing_ok=True)
                    except Exception:
                        pass
                update_video(
                    vid_id,
                    status="FAILED",
                    duration=dur,
                    qa_score=2.0,
                    error_msg=fail_reason,
                )
                logger.warning(f"❌ Video #{vid_id} failed QA: {fail_reason}")
                if is_manual_forward:
                    import html as _html
                    await send_telegram_alert(
                        f"❌ <b>Ролик #{vid_id} не прошёл проверку качества</b>\n"
                        f"Причина: <code>{_html.escape(str(fail_reason)[:250])}</code>\n\n"
                        f"<i>Вы можете переслать другой ролик или повторить отправку этого.</i>"
                    )

        except Exception as e:
            logger.error(f"💥 Error in render worker: {e}", exc_info=True)
            if rendered_file and rendered_file.exists():
                try:
                    rendered_file.unlink(missing_ok=True)
                except Exception:
                    pass
            if vid_id is not None:
                try:
                    update_video(vid_id, status="FAILED", error_msg=str(e)[:500])
                except Exception:
                    pass
                try:
                    failed_rec = get_video_by_id(vid_id)
                    if failed_rec and str(failed_rec.get("source_key") or "").startswith("fwd_"):
                        import html as _html
                        await send_telegram_alert(
                            f"❌ <b>Ошибка рендера ролика #{vid_id}</b>\n"
                            f"<code>{_html.escape(str(e)[:250])}</code>\n\n"
                            f"<i>Вы можете переслать кружок повторно.</i>"
                        )
                except Exception:
                    pass
            await asyncio.sleep(5)


# --- Background Worker 2: Scheduled Publishing ---
async def publisher_worker_loop():
    """
    Checks the database every 60 seconds for APPROVED videos whose scheduled_at <= now.
    Delegates publication cycle and overdue rescheduling to run_publisher_cycle().
    """
    logger.info("📤 [Publisher Worker] Started. Monitoring APPROVED videos for publication...")
    while True:
        try:
            await run_publisher_cycle()
        except Exception as e:
            logger.error(f"Unexpected error in publisher worker loop: {e}", exc_info=True)
        await asyncio.sleep(60)


# --- Background Worker 3: Local Input Folder Scanner ---
async def local_scanner_loop():
    """Periodically scans data/input_local/ for manually dropped videos."""
    logger.info("📥 [Local Scanner] Started. Monitoring data/input_local/...")
    while True:
        try:
            count = await asyncio.to_thread(scan_input_local)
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

                report = await asyncio.to_thread(get_daily_summary_text)
                sent_ok = await send_telegram_alert(f"🏁 <b>Итоги дня (23:00 МСК):</b>\n\n{report}")
                if sent_ok is not False:
                    last_sent_date = today_str
                    logger.info(f"📊 Daily summary report sent for {today_str} at 23:00 MSK")
        except Exception as e:
            logger.error(f"Error in daily report worker: {e}")
        await asyncio.sleep(300)


async def run_collector_iteration(last_empty_alert_ts: float = 0.0, last_manual_off_alert_ts: float = 0.0):
    """Executes one collector check cycle; auto-enables channel collection when autopilot is active unless manually disabled."""
    cfg = load_config()
    tg_cfg = cfg.get("telegram")
    if not isinstance(tg_cfg, dict):
        tg_cfg = {}
        cfg["telegram"] = tg_cfg
    autopilot = bool(cfg.get("autopilot", False) or tg_cfg.get("autopilot", False))
    collect_enabled = bool(tg_cfg.get("channel_collection_enabled", False))
    manual_off = bool(tg_cfg.get("channel_collection_manual_off", False))

    if autopilot and not collect_enabled and not manual_off:
        tg_cfg["channel_collection_enabled"] = True
        import modules.config as _cfg_mod
        _cfg_mod.save_config(cfg)
        collect_enabled = True
        logger.info("⚡ [Collector Task] Autopilot is ON — automatically enabling Telegram channel collection.")

    if not collect_enabled:
        logger.info("⏸️ [Collector Task] Channel collection is disabled in settings. Skipping.")
        active_q = count_active_queue()
        if autopilot and active_q == 0:
            now_ts = time.time()
            if now_ts - last_manual_off_alert_ts > 21600:
                last_manual_off_alert_ts = now_ts
                await send_telegram_alert(
                    "⚠️ <b>Автопилот включён, но очередь пуста (0 роликов), а автосбор из каналов отключён!</b>\n\n"
                    "Нажмите <b>«⚙️ Управление → 📢 Каналы-доноры → ▶️ Включить автосбор»</b> "
                    "(или включите тумблер <b>📡 Автосбор из ТГ-каналов</b> в Studio), чтобы ролики начали собираться автоматически."
                )
        return last_empty_alert_ts, last_manual_off_alert_ts

    logger.info("🔍 [Collector Task] Checking Telegram channels for new round videos...")
    res = await asyncio.to_thread(collect_from_all_channels, return_details=True)
    if isinstance(res, tuple):
        count, details_msg = res
    else:
        count, details_msg = int(res or 0), ""

    active_q = count_active_queue()
    if count > 0:
        logger.info(f"📥 [Collector Task] Successfully collected {count} new round videos. (Queue: {active_q})")
    elif active_q == 0 and collect_enabled:
        now_ts = time.time()
        if now_ts - last_empty_alert_ts > 10800:
            last_empty_alert_ts = now_ts
            detail_hint = f"\n\n{details_msg}" if details_msg else ""
            await send_telegram_alert(
                "⚠️ <b>Внимание: кружки для публикации не найдены!</b>\n\n"
                "Очередь видео пуста (0 роликов)."
                f"{detail_hint}\n\n"
                "💡 <b>Как возобновить работу:</b>\n"
                "• Добавьте новые публичные каналы: <code>/add_channel &lt;имя&gt;</code>\n"
                "• Или перешлите кружок прямо в этот чат с ботом!"
            )
            logger.warning("🚨 Alert sent to admin: Queue is empty after collector pass.")
    return last_empty_alert_ts, last_manual_off_alert_ts


# --- Main Application Orchestrator ---
async def collector_worker_loop():
    """Background collector task running public channel collector every 15 minutes."""
    await asyncio.sleep(10)
    last_empty_alert_ts = 0.0
    last_manual_off_alert_ts = 0.0
    while True:
        try:
            last_empty_alert_ts, last_manual_off_alert_ts = await run_collector_iteration(
                last_empty_alert_ts=last_empty_alert_ts,
                last_manual_off_alert_ts=last_manual_off_alert_ts,
            )
        except Exception as e:
            logger.error(f"Error in collector worker loop: {e}", exc_info=True)
        await asyncio.sleep(15 * 60)


async def main():
    logger.info("=" * 60)
    logger.info("🚀 REELS FACTORY — High-Performance Automation Farm")
    logger.info("=" * 60)

    # 0. Ensure persistent volume directories exist and purge heavy volume files
    ensure_data_dirs()
    clean_res = await asyncio.to_thread(cleanup_volume_storage)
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
    scan_count = await asyncio.to_thread(scan_input_local)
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
    server_task = asyncio.create_task(server.serve())

    # Wait for banner_alpha before starting render_worker_loop so renders never see a missing/partial banner
    await ensure_banner_prepared()

    # 5. Prepare worker tasks
    tasks = [
        server_task,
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

    # Wait until server exits or a critical task fails, then cancel siblings cleanly
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for d in done:
            exc = d.exception()
            if exc:
                logger.error(f"💥 Critical service exited with error: {exc}", exc_info=exc)
    except (asyncio.CancelledError, KeyboardInterrupt):
        logger.info("🛑 Shutting down Reels Factory...")
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nReels Factory terminated by user.")
