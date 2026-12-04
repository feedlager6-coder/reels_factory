import asyncio
import datetime
from datetime import timezone
import html
import os
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from aiogram import Bot, Dispatcher, F, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    BotCommand,
    CopyTextButton,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from modules.config import (
    PROJECT_ROOT,
    add_allowed_tg_user,
    add_telegram_channel,
    get_account_platform,
    get_admin_chat_ids,
    get_allowed_tg_usernames,
    get_config_path,
    get_distribution_mode,
    get_ffmpeg_bin,
    get_logger,
    get_platform_badge,
    get_telegram_channels,
    get_volume_breakdown,
    get_volume_stats,
    load_config,
    register_resolved_admin_username,
    remove_allowed_tg_user,
    remove_telegram_channel,
    resolve_project_path,
    save_config,
    update_env_file,
)
from modules.database import (
    DB_WRITE_LOCK,
    add_video,
    clear_history,
    clone_ready_videos_to_account,
    compute_file_sha256,
    demote_approved_to_review,
    exists_content_hash,
    exists_source_key,
    get_account_state,
    get_channel_cursor,
    get_daily_posted_count,
    get_daily_scheduled_count,
    get_db_connection,
    get_video_by_content_hash,
    get_video_by_id,
    get_video_by_source_key,
    get_videos_by_status,
    init_account,
    init_db,
    mark_source_seen,
    prepare_video_for_immediate_publish,
    purge_queue_scope,
    reject_all_pending,
    set_account_paused,
    update_account_state,
    update_video,
)
from modules.publisher import (
    MSK_TZ,
    format_scheduled_time_human,
    get_now_msk,
    schedule_video_time,
)
from modules.uniquifier import (
    TG_MAX_DOWNLOAD_BYTES,
    TG_MAX_UPLOAD_BYTES,
    UNIQUIFIER_TMP_DIR,
    cleanup_uniquifier_job_dir,
    uniquify_video,
)

logger = get_logger("bot_control")
dp = Dispatcher()
RAW_DIR = PROJECT_ROOT / "data" / "raw"

# User interaction state buffers
user_waiting_caption: Dict[int, int] = {}       # user_id -> video_id (editing specific Reel caption)
user_waiting_base_caption: Dict[int, str] = {}  # user_id -> account_name (editing default caption)
user_waiting_channel: Dict[int, bool] = {}      # user_id -> True (awaiting channel username/link)
user_waiting_vk_token: Dict[int, str] = {}      # user_id -> account_name (awaiting VK access token / URL)
user_uniquifier_mode: Dict[int, bool] = {}      # user_id -> True (standalone Uniquifier mode active)
_UNIQUIFIER_BG_TASKS: Set[asyncio.Task] = set()
_PENDING_REFORWARD: Dict[int, Dict[str, Any]] = {}  # old_video_id -> {file_id, is_video_note, duration, caption}

_bot_instance: Optional[Bot] = None


_SUPPORTS_BTN_STYLE = "style" in getattr(InlineKeyboardButton, "model_fields", {})


def _btn(text: str, callback_data: str, style: Optional[str] = None) -> InlineKeyboardButton:
    """Builds InlineKeyboardButton with official Telegram Bot API button style ('primary'|'success'|'danger') when supported."""
    if style and _SUPPORTS_BTN_STYLE and style in ("primary", "success", "danger"):
        return InlineKeyboardButton(text=text, callback_data=callback_data, style=style)
    return InlineKeyboardButton(text=text, callback_data=callback_data)


def _cb_fits(cb_data: str) -> bool:
    """Telegram strictly limits InlineKeyboardButton.callback_data to <= 64 UTF-8 bytes."""
    return len(cb_data.encode("utf-8")) <= 64


def _find_clone_source_for_account(
    target_account: str,
    cfg: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[str, int]]:
    """
    Finds the best other account that currently has already-rendered APPROVED/NEEDS_REVIEW
    videos on disk which are not yet cloned to target_account. Returns (source_acc, count) or None.
    """
    if cfg is None:
        cfg = load_config()
    target_plat = get_account_platform(target_account, cfg)
    counts_by_src: Dict[str, int] = {}
    try:
        with get_db_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, account_name, rendered_path, source_key, content_hash
                FROM videos
                WHERE status IN ('APPROVED', 'NEEDS_REVIEW')
                  AND COALESCE(NULLIF(account_name, ''), 'acc1') != ?
                ORDER BY id ASC LIMIT 60
                """,
                (target_account,),
            ).fetchall()
            if not rows:
                return None
            seen_rows = conn.execute("SELECT source_key FROM seen_sources").fetchall()
            seen_set = {str(r["source_key"]) for r in seen_rows}
            tgt_hashes = {
                str(r["content_hash"])
                for r in conn.execute(
                    "SELECT content_hash FROM videos WHERE account_name = ? AND status != 'REJECTED' AND content_hash IS NOT NULL",
                    (target_account,),
                ).fetchall()
            }
        known_accs = sorted(set((cfg.get("accounts") or {}).keys()) | {target_account}, key=len, reverse=True)
        for r in rows:
            rp = resolve_project_path(r["rendered_path"])
            if not rp or not rp.exists():
                continue
            orig_id = int(r["id"])
            raw_sk = str(r["source_key"] or f"vid_{orig_id}")
            base_src = re.sub(r"(?:__to_[A-Za-z0-9_-]+)+$", "", raw_sk)
            for ka in known_accs:
                if base_src.endswith(f"__{ka}"):
                    base_src = base_src[: -len(f"__{ka}")]
                    break
            if f"{base_src}__to_{target_account}" in seen_set or f"clone:{orig_id}:{target_account}" in seen_set:
                continue
            ch = r["content_hash"]
            if ch and (f"hash:{target_plat}:{ch}" in seen_set or str(ch) in tgt_hashes):
                continue
            src_acc = str(r["account_name"] or "acc1")
            counts_by_src[src_acc] = counts_by_src.get(src_acc, 0) + 1
    except Exception:
        return None
    if not counts_by_src:
        return None
    best_src = max(counts_by_src.items(), key=lambda kv: kv[1])
    return best_src if best_src[1] > 0 else None


def _fit_tg_html_escaped(raw_text: Any, max_escaped_len: int) -> str:
    """Escapes text to Telegram HTML and trims safely so escaped length <= max_escaped_len without breaking entities."""
    s = str(raw_text or "")
    esc = html.escape(s)
    if len(esc) <= max_escaped_len:
        return esc
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(html.escape(s[:mid])) <= max_escaped_len:
            lo = mid
        else:
            hi = mid - 1
    return html.escape(s[:lo])


def _clear_waiting_inputs(user_id: int) -> None:
    """Clears all active interactive text prompt states for user_id to prevent stale input hijacking."""
    user_waiting_caption.pop(user_id, None)
    user_waiting_base_caption.pop(user_id, None)
    user_waiting_channel.pop(user_id, None)
    user_waiting_vk_token.pop(user_id, None)


def _safe_cb_err(err: Any, prefix: str = "Ошибка: ") -> str:
    """Truncates callback error text to stay well below Telegram's 200-char answerCallbackQuery limit."""
    return f"{prefix}{str(err)}"[:180]


async def _launch_immediate_publish(
    bot: Bot,
    vid_id: int,
    video_record: Dict[str, Any],
    cfg: Dict[str, Any],
    chat_id: int,
) -> None:
    """Runs publish_due_video and reports immediate skips (paused account, missing creds, errors) to admin."""
    from modules.publisher import publish_due_video
    live_bot = _ensure_live_bot(bot)
    try:
        ok = await publish_due_video(video_record, cfg)
    except Exception as e:
        logger.error(f"Immediate publish crashed for #{vid_id}: {e}", exc_info=True)
        if live_bot:
            try:
                await live_bot.send_message(
                    chat_id=chat_id,
                    text=f"⚠️ <b>Не удалось опубликовать видео #{vid_id}:</b>\n<code>{html.escape(str(e)[:300])}</code>",
                    parse_mode="HTML",
                )
            except Exception:
                pass
        return

    if not ok and live_bot:
        cur = get_video_by_id(vid_id)
        acc = (video_record.get("account_name") or "acc1")
        acc_st = get_account_state(acc)
        if acc_st and acc_st.get("is_paused"):
            reason = f"аккаунт <code>{html.escape(acc)}</code> на паузе"
        elif cur and cur.get("error_msg"):
            reason = f"<code>{html.escape(str(cur.get('error_msg'))[:250])}</code>"
        elif cur and cur.get("status") == "POSTED":
            return
        else:
            reason = f"статус остался <code>{html.escape(str(cur.get('status') if cur else 'unknown'))}</code> (проверьте токены и настройки профиля)"
        try:
            await live_bot.send_message(
                chat_id=chat_id,
                text=f"⏸️ <b>Немедленная публикация #{vid_id} не выполнена:</b> {reason}.",
                parse_mode="HTML",
            )
        except Exception:
            pass


def is_admin(user_id: int) -> bool:
    if not isinstance(user_id, int) or user_id == 0:
        return False
    return user_id in get_admin_chat_ids()


def _is_tg_admin(from_user: Any) -> bool:
    """Checks both numeric admin IDs (via is_admin) and allowed @usernames (caching resolved user_id)."""
    if not from_user:
        return False
    uid = getattr(from_user, "id", None)
    if uid is None:
        return False
    try:
        uid_int = int(uid)
    except (TypeError, ValueError):
        return False
    try:
        if is_admin(uid_int):
            return True
    except Exception:
        pass
    uname = (getattr(from_user, "username", None) or "").strip().lstrip("@").lower()
    if uname and uname in get_allowed_tg_usernames():
        register_resolved_admin_username(uname, uid_int)
        return True
    return False


def is_bot_configured() -> bool:
    token = os.getenv("BOT_TOKEN", "").strip()
    return bool(token and (get_admin_chat_ids() or get_allowed_tg_usernames()))


def get_bot() -> Optional[Bot]:
    """Returns singleton Bot instance to prevent connection leaks across tasks."""
    global _bot_instance
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        return None
    if _bot_instance is None:
        _bot_instance = Bot(token=token)
    return _bot_instance


async def close_bot():
    """Safely closes the bot aiohttp session."""
    global _bot_instance
    bot_to_close = _bot_instance
    _bot_instance = None
    if bot_to_close is not None:
        try:
            await bot_to_close.session.close()
        except Exception:
            pass


def _ensure_live_bot(bot: Optional[Bot]) -> Optional[Bot]:
    """Returns a non-closed Bot instance (recreating singleton if polling closed its session)."""
    if bot is None:
        return get_bot()
    try:
        sess = getattr(bot, "session", None)
        if sess is not None and getattr(sess, "closed", False) is True:
            global _bot_instance
            if _bot_instance is bot:
                _bot_instance = None
            return get_bot()
    except Exception:
        pass
    return bot


def sync_and_get_accounts(cfg: Optional[Dict[str, Any]] = None, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """
    Synchronizes accounts between config.yaml and SQLite accounts_state.
    Any account added or deleted in Studio UI automatically synchronizes immediately.
    Purges deleted rows only when syncing live config or an explicit db_path so partial test cfg calls are non-destructive.
    """
    purge_stale = (cfg is None) or (db_path is not None)
    if cfg is None:
        cfg = load_config()
    cfg_accs = (cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}
    init_db(db_path)
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            for acc_name in cfg_accs.keys():
                conn.execute(
                    "INSERT OR IGNORE INTO accounts_state (account_name, is_paused) VALUES (?, 0)",
                    (acc_name,),
                )
            if purge_stale:
                if cfg_accs:
                    placeholders = ",".join(["?"] * len(cfg_accs))
                    conn.execute(
                        f"DELETE FROM accounts_state WHERE account_name NOT IN ({placeholders})",
                        list(cfg_accs.keys()),
                    )
                else:
                    conn.execute("DELETE FROM accounts_state")
            conn.commit()
            rows = conn.execute("SELECT * FROM accounts_state").fetchall()
            db_accs = {r["account_name"]: dict(r) for r in rows}

    result = []
    for acc_name, raw_a_cfg in cfg_accs.items():
        a_cfg = raw_a_cfg if isinstance(raw_a_cfg, dict) else {}
        state = db_accs.get(acc_name, {"is_paused": 0})
        plat = get_account_platform(acc_name, cfg)
        try:
            ppd_val = int(a_cfg.get("posts_per_day") or 3)
        except (TypeError, ValueError):
            ppd_val = 3
        raw_cap = a_cfg.get("default_caption")
        cap_str = "" if raw_cap is None else str(raw_cap)
        result.append(
            {
                "name": acc_name,
                "platform": plat,
                "badge": get_platform_badge(plat),
                "is_paused": bool(state.get("is_paused", 0)),
                "pause_reason": str(state.get("pause_reason") or ""),
                "posts_per_day": ppd_val,
                "default_caption": cap_str,
                "ig_reel_mode": str(a_cfg.get("ig_reel_mode") or "regular").lower(),
                "vk_upload_mode": str(a_cfg.get("vk_upload_mode") or "video").lower(),
                "yt_privacy": str(a_cfg.get("yt_privacy") or "public").lower(),
                "uniquify_enabled": bool(a_cfg.get("uniquify_enabled", True)),
                "mirror_circle": bool(a_cfg.get("mirror_circle", False)),
            }
        )
    return result


def _count_accounts_by_platform(accounts: List[Dict[str, Any]], cfg: Optional[Dict[str, Any]] = None) -> Tuple[int, int, int]:
    """Returns exact account counts as (instagram_count, vk_count, youtube_count)."""
    ig_cnt = vk_cnt = yt_cnt = 0
    for a in accounts:
        plat = (a.get("platform") or get_account_platform(a["name"], cfg)).lower()
        if plat == "vk":
            vk_cnt += 1
        elif plat == "youtube":
            yt_cnt += 1
        else:
            ig_cnt += 1
    return ig_cnt, vk_cnt, yt_cnt


def _format_account_mode_label(acc: Dict[str, Any], cfg: Optional[Dict[str, Any]] = None) -> str:
    """Returns concise human-readable mode badge for an account."""
    plat = (acc.get("platform") or get_account_platform(acc["name"], cfg)).lower()
    accs_dict = (cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}
    raw_acfg = accs_dict.get(acc["name"])
    a_cfg = raw_acfg if isinstance(raw_acfg, dict) else {}
    if plat == "vk":
        vk_mode = str(acc.get("vk_upload_mode") or a_cfg.get("vk_upload_mode") or "video").lower()
        return "VK Клипы" if vk_mode == "clips" else "VK Видео"
    if plat == "youtube":
        priv = str(acc.get("yt_privacy") or a_cfg.get("yt_privacy") or "public").lower()
        priv_map = {"public": "открытый", "unlisted": "по ссылке", "private": "приватный"}
        return html.escape(priv_map.get(priv, priv))
    ig_mode = str(acc.get("ig_reel_mode") or a_cfg.get("ig_reel_mode") or "regular").lower()
    if ig_mode == "trial_auto":
        return "🧪 Пробный Авто"
    if ig_mode == "trial_manual":
        return "🧪 Пробный Ручной"
    return "Обычный Reel"


def get_main_reply_keyboard() -> ReplyKeyboardMarkup:
    """Returns compact 2x2 reply keyboard (collapsible and closeable by user in Telegram)."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="📊 Статус"),
                KeyboardButton(text="🎬 На проверке"),
            ],
            [
                KeyboardButton(text="📅 Очередь"),
                KeyboardButton(text="⚙️ Управление"),
            ],
        ],
        resize_keyboard=True,
        is_persistent=False,
    )


def _get_uniquifier_reply_keyboard() -> ReplyKeyboardMarkup:
    """Returns minimal 1-button reply keyboard for exiting Uniquifier mode."""
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="❌ Выйти из режима")]],
        resize_keyboard=True,
        is_persistent=False,
    )


def get_settings_view(cfg: Optional[Dict[str, Any]] = None) -> Tuple[str, InlineKeyboardMarkup]:
    """Generates clean, streamlined settings hub with color-coded actions."""
    if cfg is None:
        cfg = load_config()
    accounts = sync_and_get_accounts(cfg)
    ig_cnt, vk_cnt, yt_cnt = _count_accounts_by_platform(accounts, cfg)
    tg_cfg = (cfg.get("telegram") or {}) if isinstance(cfg, dict) else {}
    ai_cfg = (cfg.get("ai_reviewer") or {}) if isinstance(cfg, dict) else {}
    autopilot = bool(tg_cfg.get("autopilot", False) or cfg.get("autopilot", False))
    collect_enabled = bool(tg_cfg.get("channel_collection_enabled", False))
    ai_enabled = bool(ai_cfg.get("enabled", False))
    has_gemini_key = bool(os.getenv("GEMINI_API_KEY", "").strip())

    ap_btn_text = "⚡ Автопилот: ВКЛ" if autopilot else "🛡️ Режим: Ручная проверка"
    dist_mode = get_distribution_mode(cfg)
    dist_btn_text = (
        "🔄 Раздача: 🌐 Кросспост (все площадки)"
        if dist_mode == "crosspost_platforms"
        else "🔄 Раздача: 🔁 По очереди"
    )
    ai_state = "ВКЛ ✅" if (ai_enabled and has_gemini_key) else ("ВКЛ ⚠️ нет ключа GEMINI_API_KEY" if ai_enabled else "ВЫКЛ")

    text = (
        "⚙️ <b>Панель управления Reels Factory</b>\n\n"
        f"• <b>Площадки:</b> 📸 IG: <b>{ig_cnt}</b> · 💙 VK: <b>{vk_cnt}</b> · ▶️ YT: <b>{yt_cnt}</b>\n"
        f"• <b>Автопилот:</b> <code>{'ВКЛ (автопубликация)' if autopilot else 'ВЫКЛ (ручная проверка)'}</code>\n"
        f"• <b>Распределение:</b> <code>{'Кросспост (IG+VK+YT)' if dist_mode == 'crosspost_platforms' else 'По очереди'}</code>\n"
        f"• <b>Автосбор:</b> <code>{'ВКЛ (раз в 15 мин)' if collect_enabled else 'ВЫКЛ'}</code> · "
        f"<b>AI-описания:</b> <code>{ai_state}</code>\n"
    )
    buttons = [
        [_btn(ap_btn_text, "toggle_autopilot_quick", style="success" if autopilot else "primary")],
        [_btn(dist_btn_text, "toggle_distribution_mode", style="primary" if dist_mode == "crosspost_platforms" else None)],
        [
            _btn(f"🌐 Площадки (IG:{ig_cnt} · VK:{vk_cnt} · YT:{yt_cnt})", "menu_platforms", style="primary"),
            _btn("📢 Каналы-доноры", "menu_channels"),
        ],
        [
            _btn(f"🤖 AI-описания: {'ВКЛ' if ai_enabled else 'ВЫКЛ'}", "toggle_ai_reviewer"),
            _btn("🧬 Уникализатор", "open_uniquifier"),
        ],
        [
            _btn("⚙️ Постов/день", "menu_posts"),
            _btn("✏️ Подписи", "menu_base_caption"),
            _btn("⏸️ Паузы", "menu_pause"),
        ],
        [
            _btn("💾 Диск и очистка", "menu_disk"),
            _btn("⚠️ Ошибки", "view_failed_errors"),
            _btn("📖 Гайд", "open_guide"),
        ],
        [_btn("◀️ Назад в Статус", "refresh_status")],
    ]
    return text, InlineKeyboardMarkup(inline_keyboard=buttons)


def _persist_bot_env_vars(updates: Dict[str, str]) -> None:
    """Safely updates keys in data/.env and os.environ from bot handlers."""
    update_env_file(updates, env_path=PROJECT_ROOT / "data" / ".env", strip_values=True)


def get_platforms_view(cfg: Optional[Dict[str, Any]] = None) -> Tuple[str, InlineKeyboardMarkup]:
    """Generates multi-platform overview (Instagram, VK Video/Clips, YouTube Shorts) with setup actions."""
    if cfg is None:
        cfg = load_config()
    from modules.collector import is_account_configured

    accounts = sync_and_get_accounts(cfg)
    ig_cnt, vk_cnt, yt_cnt = _count_accounts_by_platform(accounts, cfg)
    dist_mode = get_distribution_mode(cfg)
    mode_lbl = (
        "Кросспост (1 кружок → выходит на IG + VK + YT)"
        if dist_mode == "crosspost_platforms"
        else "По очереди (1 кружок → 1 следующий аккаунт)"
    )
    pub_url = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if not pub_url:
        dom = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
        if dom:
            pub_url = dom if dom.startswith("http") else f"https://{dom}"

    text = (
        f"🌐 <b>Площадки и аккаунты (всего {len(accounts)})</b>\n"
        f"📸 Instagram: <b>{ig_cnt}</b> · 💙 VK: <b>{vk_cnt}</b> · ▶️ YouTube: <b>{yt_cnt}</b>\n"
        f"🔄 <b>Распределение:</b> <code>{html.escape(mode_lbl)}</code>\n\n"
        "<i>Нажмите на профиль ниже, чтобы настроить режим Reels (Trial/Обычный), уникализацию, зеркало, лимит и токен:</i>\n\n"
    )
    buttons: List[List[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="➕ VK Видео", callback_data="add_plat_vk"),
            InlineKeyboardButton(text="➕ YouTube Shorts", callback_data="add_plat_youtube"),
            InlineKeyboardButton(text="➕ Instagram", callback_data="add_plat_instagram"),
        ]
    ]

    shown = 0
    for a in accounts[:18]:
        acc = a["name"]
        plat = a.get("platform") or get_account_platform(acc, cfg)
        badge = a.get("badge") or get_platform_badge(plat)
        ready = is_account_configured(acc, cfg)
        key_st = "✅ Ключ задан" if ready else "⚠️ Нет ключа"
        pause_st = " ⏸️ Пауза" if a["is_paused"] else ""
        mode_hint = _format_account_mode_label(a, cfg)
        uniq_hint = "✨Уник" if a.get("uniquify_enabled", True) else "без уник."
        mirror_hint = " 🪞Зерк." if a.get("mirror_circle", False) else ""
        line = (
            f"• {badge} <code>{html.escape(acc)}</code> [{mode_hint}]: "
            f"{key_st}{pause_st} · {a['posts_per_day']}/д · {uniq_hint}{mirror_hint}\n"
        )
        if len(text) + len(line) > 3350:
            break
        text += line
        shown += 1
        card_cb = f"acc_card_{acc}"
        if _cb_fits(card_cb):
            buttons.append([
                InlineKeyboardButton(
                    text=f"⚙️ Настроить {acc[:16]} ({badge} · {mode_hint})",
                    callback_data=card_cb,
                )
            ])

    if len(accounts) > shown:
        text += f"\n<i>… показаны первые {shown} из {len(accounts)} профилей.</i>\n"

    text += (
        "\n<b>Как подключить ключи:</b>\n"
        "• <b>📸 Instagram</b> — Long-lived Token + IG User ID вводятся на сайте («🌐 Площадки и API»).\n"
        "• <b>💙 VK Видео / Клипы</b> — токен можно вставить прямо здесь в карточке профиля.\n"
        "• <b>▶️ YouTube Shorts</b> — вход через Google в 1 клик на сайте («🌐 Площадки и API»)."
    )
    if pub_url:
        text += f"\n🔗 Сайт: {html.escape(pub_url)}"

    buttons.append([InlineKeyboardButton(text="🔄 Переключить (Очередь / Кросспост)", callback_data="toggle_distribution_mode")])
    buttons.append([
        InlineKeyboardButton(text="🧪 Про Trial и просмотры", callback_data="open_growth_guide"),
        InlineKeyboardButton(text="⚙️ Управление", callback_data="open_settings"),
        InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status"),
    ])
    return text, InlineKeyboardMarkup(inline_keyboard=buttons)


def _get_account_pipeline_stats(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """Returns per-account DB video counts (NEW, PROCESSING, NEEDS_REVIEW, APPROVED, POSTED, FAILED) and next scheduled time."""
    if cfg is None:
        cfg = load_config()
    stats: Dict[str, Dict[str, Any]] = {}
    try:
        with get_db_connection() as conn:
            rows = conn.execute(
                "SELECT COALESCE(NULLIF(account_name, ''), 'acc1') AS acc, status, COUNT(*) AS cnt, MIN(scheduled_at) AS min_sched "
                "FROM videos GROUP BY acc, status"
            ).fetchall()
        for r in rows:
            acc = str(r["acc"] or "acc1")
            st = str(r["status"] or "")
            cnt = int(r["cnt"] or 0)
            entry = stats.setdefault(
                acc,
                {"NEW": 0, "PROCESSING": 0, "NEEDS_REVIEW": 0, "APPROVED": 0, "POSTED": 0, "FAILED": 0, "next_scheduled_at": None},
            )
            entry[st] = entry.get(st, 0) + cnt
            if st == "APPROVED" and r["min_sched"]:
                cur_min = entry.get("next_scheduled_at")
                if not cur_min or str(r["min_sched"]) < str(cur_min):
                    entry["next_scheduled_at"] = r["min_sched"]
    except Exception as e:
        logger.warning(f"Failed reading per-account stats: {e}")
    return stats


def get_account_card_view(acc_name: str, cfg: Optional[Dict[str, Any]] = None) -> Tuple[str, InlineKeyboardMarkup]:
    """Single-account plain-Russian control card for non-technical users."""
    if cfg is None:
        cfg = load_config()
    from modules.collector import is_account_configured

    accounts = sync_and_get_accounts(cfg)
    acc_obj = next((a for a in accounts if a["name"] == acc_name), None)
    if not acc_obj:
        return (
            f"⚠️ Профиль <code>{html.escape(acc_name)}</code> не найден.",
            InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🌐 Все площадки", callback_data="menu_platforms")]]),
        )

    plat = acc_obj["platform"]
    badge = acc_obj["badge"]
    ready = is_account_configured(acc_name, cfg)
    key_st = "✅ Ключ/токен подключён" if ready else "⚠️ Нет ключа (нажмите на настройку или откройте сайт)"
    pause_st = "⏸️ НА ПАУЗЕ (не публикует)" if acc_obj["is_paused"] else "✅ АКТИВЕН (публикует по расписанию)"
    pause_reason = str(acc_obj.get("pause_reason") or "").strip()
    uniq_on = bool(acc_obj.get("uniquify_enabled", True))
    mirror_on = bool(acc_obj.get("mirror_circle", False))
    delivery_mode = str(acc_obj.get("delivery_mode", "api")).strip().lower()
    hook_on = bool(acc_obj.get("hook_enabled", False))
    if delivery_mode == "manual_tg":
        key_st = "📱 Ручная доставка в Telegram (без API)"
    ppd = acc_obj["posts_per_day"]
    cap = acc_obj["default_caption"].strip()
    cap_preview = (cap[:60] + "…") if len(cap) > 60 else (cap or "не задана (подставит общий шаблон или AI)")

    all_stats = _get_account_pipeline_stats(cfg)
    acc_st = all_stats.get(acc_name, {})
    in_work = int(acc_st.get("NEW", 0)) + int(acc_st.get("PROCESSING", 0))
    in_review = int(acc_st.get("NEEDS_REVIEW", 0))
    in_queue = int(acc_st.get("APPROVED", 0))
    posted_total = int(acc_st.get("POSTED", 0))
    failed_cnt = int(acc_st.get("FAILED", 0))
    posted_today = get_daily_posted_count(account_name=acc_name)
    next_sched = acc_st.get("next_scheduled_at")
    next_sched_txt = format_scheduled_time_human(next_sched) if next_sched else "—"

    mode_desc = ""
    buttons: List[List[InlineKeyboardButton]] = []

    if plat == "instagram":
        ig_mode = acc_obj.get("ig_reel_mode", "regular")
        if ig_mode == "trial_auto":
            mode_line = "🧪 <b>Пробный режим → Автовыход</b> (<code>SS_PERFORMANCE</code>)"
            mode_desc = "Сначала покажет ролик ТОЛЬКО не-подписчикам. Если людям зайдёт — Instagram сам выведет его в основной профиль. Если аккаунт ещё без Trial — выйдет как обычный Reel."
        elif ig_mode == "trial_manual":
            mode_line = "🧪 <b>Пробный режим (Ручной)</b> (<code>MANUAL</code>)"
            mode_desc = "Показывает ролик только не-подписчикам как тест. В основной профиль выводите вручную в приложении Instagram."
        else:
            mode_line = "📸 <b>Обычный Reel</b>"
            mode_desc = "Публикуется сразу в основную ленту и рекомендации подписчикам и новым зрителям."
        if _cb_fits(f"card_ig_mode_{acc_name}"):
            buttons.append([InlineKeyboardButton(text="🧪 Сменить режим Reels (Обычный / Пробный)", callback_data=f"card_ig_mode_{acc_name}")])
    elif plat == "vk":
        vk_mode = acc_obj.get("vk_upload_mode", "video")
        mode_line = "🎬 <b>VK Клипы (shortVideo)</b>" if vk_mode == "clips" else "💙 <b>VK Видео (video.save)</b>"
        mode_desc = "Клипы — вертикальная лента коротких роликов VK; Видео — загрузка в видеозаписи группы/профиля."
        if _cb_fits(f"card_vk_mode_{acc_name}"):
            buttons.append([InlineKeyboardButton(text="🎬 Сменить формат (VK Видео / VK Клипы)", callback_data=f"card_vk_mode_{acc_name}")])
        if _cb_fits(f"set_vk_tok_{acc_name}"):
            buttons.append([InlineKeyboardButton(text="🔑 Ввести / обновить токен VK", callback_data=f"set_vk_tok_{acc_name}")])
    else:
        priv = acc_obj.get("yt_privacy", "public")
        priv_ru = {"public": "Открытый всем", "unlisted": "Доступ по ссылке", "private": "Приватный"}.get(priv, html.escape(str(priv)))
        mode_line = f"▶️ <b>YouTube Shorts ({priv_ru})</b>"
        mode_desc = "Подключается 1 кнопкой через Google на сайте во вкладке «🌐 Площадки и API»."
        if _cb_fits(f"card_yt_priv_{acc_name}"):
            buttons.append([InlineKeyboardButton(text="👁️ Видимость Shorts (public/unlisted/private)", callback_data=f"card_yt_priv_{acc_name}")])

    if _cb_fits(f"card_uniq_{acc_name}"):
        buttons.append([
            InlineKeyboardButton(
                text=f"✨ Уникализация (зум/цвет/скорость): {'ВКЛ ✅' if uniq_on else 'ВЫКЛ ⏸️'}",
                callback_data=f"card_uniq_{acc_name}",
            )
        ])
    if _cb_fits(f"card_mirror_{acc_name}"):
        buttons.append([
            InlineKeyboardButton(
                text=f"🪞 Зеркало кружка: {'ВКЛ ✅' if mirror_on else 'ВЫКЛ'}",
                callback_data=f"card_mirror_{acc_name}",
            )
        ])
    if _cb_fits(f"card_delivery_{acc_name}"):
        buttons.append([
            _btn(
                f"📤 Подача: {'📱 Вручную в ТГ' if delivery_mode == 'manual_tg' else '🤖 Авто (API)'}",
                f"card_delivery_{acc_name}",
                style="primary" if delivery_mode == "manual_tg" else None,
            )
        ])
    if _cb_fits(f"card_hook_{acc_name}"):
        buttons.append([
            InlineKeyboardButton(
                text=f"🪝 Хук-заголовок 0–3с: {'ВКЛ ✅' if hook_on else 'ВЫКЛ'}",
                callback_data=f"card_hook_{acc_name}",
            )
        ])

    row_opts: List[InlineKeyboardButton] = [
        InlineKeyboardButton(text=f"⚙️ Постов/день ({ppd})", callback_data="menu_posts")
    ]
    if _cb_fits(f"set_base_cap_{acc_name}"):
        row_opts.append(InlineKeyboardButton(text="✏️ Подпись профиля", callback_data=f"set_base_cap_{acc_name}"))
    buttons.append(row_opts)

    queue_acc_row: List[InlineKeyboardButton] = []
    if _cb_fits(f"queue_acc_{acc_name}"):
        queue_acc_row.append(_btn(f"📅 Очередь профиля ({in_queue})", f"queue_acc_{acc_name}", style="primary"))
    total_acc_active = in_queue + in_review + in_work
    if total_acc_active > 0 and _cb_fits(f"ask_clr_acc_{acc_name}"):
        queue_acc_row.append(_btn(f"🗑️ Очистить ({total_acc_active})", f"ask_clr_acc_{acc_name}", style="danger"))
    if queue_acc_row:
        buttons.append(queue_acc_row)

    clone_src = _find_clone_source_for_account(acc_name, cfg) if ready and not acc_obj["is_paused"] else None
    if clone_src:
        src_name, clone_cnt = clone_src
        clone_cb = f"clone_acc_{src_name}|{acc_name}"
        if _cb_fits(clone_cb):
            buttons.append([
                _btn(f"📤 Перелить готовые из {src_name} ({clone_cnt} шт.)", clone_cb, style="success"),
            ])

    if _cb_fits(f"card_pause_{acc_name}"):
        buttons.append([
            _btn(
                "▶️ Возобновить публикации" if acc_obj["is_paused"] else "⏸️ Поставить на паузу",
                f"card_pause_{acc_name}",
                style="success" if acc_obj["is_paused"] else "danger",
            )
        ])
    buttons.append([
        InlineKeyboardButton(text="⬅️ Все площадки", callback_data="menu_platforms"),
        InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status"),
    ])

    pause_note = f"\n  <i>Причина паузы: {html.escape(pause_reason[:140])}</i>" if (acc_obj["is_paused"] and pause_reason) else ""
    fail_note = f" · ⚠️ Ошибки: <b>{failed_cnt}</b>" if failed_cnt > 0 else ""

    text = (
        f"⚙️ <b>Настройки профиля {badge} <code>{html.escape(acc_name)}</code></b>\n\n"
        f"• <b>Подключение:</b> {key_st}\n"
        f"• <b>Статус:</b> {pause_st}{pause_note}\n"
        f"• <b>Лимит в день:</b> <b>{ppd}</b> роликов\n"
        f"• <b>Режим:</b> {mode_line}\n"
        f"  <i>{mode_desc}</i>\n"
        f"• <b>📊 Статус роликов профиля:</b>\n"
        f"  📅 В очереди: <b>{in_queue}</b> (ближ.: <code>{html.escape(str(next_sched_txt))}</code>)\n"
        f"  👀 На проверке: <b>{in_review}</b> · ⏳ Рендер: <b>{in_work}</b>\n"
        f"  ✅ Выложено сегодня: <b>{posted_today}/{ppd}</b> (всего: {posted_total}){fail_note}\n"
        f"• <b>✨ Уникализация:</b> {'<b>ВКЛ</b> (микро-зум, цвет, скорость ±1.5%, смещение макета, свежий timestamp)' if uniq_on else '<b>ВЫКЛ</b>'}\n"
        f"• <b>🪝 Хук-плашка 0–3с:</b> {'<b>ВКЛ</b> (заголовок удержания)' if hook_on else '<b>ВЫКЛ</b>'}\n"
        f"• <b>📤 Способ выхода:</b> {'<b>📱 Вручную с телефона (доставка в Telegram)</b>' if delivery_mode == 'manual_tg' else '<b>🤖 Автопубликация по API</b>'}\n"
        f"• <b>🪞 Отзеркалить кружок:</b> {'<b>ВКЛ</b> (перевёрнут только кружок, текст плашки ровный)' if mirror_on else '<b>ВЫКЛ</b> (оригинальная ориентация)'}\n"
        f"• <b>✏️ Базовая подпись:</b> <i>{html.escape(cap_preview)}</i>\n"
    )
    return text, InlineKeyboardMarkup(inline_keyboard=buttons)


def get_disk_view() -> Tuple[str, InlineKeyboardMarkup]:
    """Generates detailed disk space breakdown and cleanup options."""
    from modules.config import get_volume_breakdown
    vb = get_volume_breakdown()
    total_mb = vb.get("total_mb", 500)
    text = (
        f"💾 <b>Состояние диска Volume ({total_mb:.0f} МБ)</b>\n\n"
        f"• 🎬 Отрендеренные видео: <b>{vb['rendered_mb']} МБ</b>\n"
        f"• 📥 Исходники (raw): <b>{vb['raw_mb']} МБ</b>\n"
        f"• 🎵 Фоны и музыка: <b>{vb['uploads_mb']} МБ</b>\n"
        f"• 🗄️ База и кэш: <b>{vb['db_mb']} МБ</b>\n"
        f"• 📄 Прочее (логи, конфиг): <b>{vb['other_mb']} МБ</b>\n\n"
        f"📊 <b>Всего занято:</b> <code>{vb['used_mb']} / {total_mb} МБ ({vb['used_pct']}%)</code>\n"
        f"🟢 <b>Свободно:</b> <code>{vb['free_mb']} МБ</code>\n\n"
        "💡 <i>Если свободно менее 50 МБ, рендеринг приостанавливается для защиты базы данных. "
        "Очистить очередь отдельной площадки можно в её карточке или в «📅 Очередь».</i>"
    )
    buttons = [
        [_btn("🧹 Очистить мусор и историю", "clean_disk_garbage", style="primary")],
        [_btn("🗑️ Очистить ВСЮ очередь", "clean_disk_all_queue", style="danger")],
        [_btn("◀️ Назад в управление", "open_settings")],
    ]
    return text, InlineKeyboardMarkup(inline_keyboard=buttons)


def get_daily_summary_text(cfg: Optional[Dict[str, Any]] = None) -> str:
    """Generates daily publication report for all accounts (MSK calendar day)."""
    if cfg is None:
        cfg = load_config()
    today_msk = get_now_msk().strftime("%Y-%m-%d")
    accounts = sync_and_get_accounts(cfg)
    ig_cnt, vk_cnt, yt_cnt = _count_accounts_by_platform(accounts, cfg)
    total_posted = get_daily_posted_count(target_date=today_msk)
    total_target = sum(a["posts_per_day"] for a in accounts)

    text = (
        f"📊 <b>Ежедневный отчёт Reels Factory ({today_msk} МСК)</b>\n\n"
        f"🌐 Площадки: 📸 IG: <b>{ig_cnt}</b> · 💙 VK: <b>{vk_cnt}</b> · ▶️ YT: <b>{yt_cnt}</b>\n"
        f"Всего опубликовано сегодня: <b>{total_posted} / {total_target}</b> роликов\n\n"
        f"<b>По аккаунтам:</b>\n"
    )

    shown_accs = 0
    for a in accounts[:25]:
        acc = a["name"]
        badge = a.get("badge") or ""
        posted = get_daily_posted_count(account_name=acc, target_date=today_msk)
        target = a["posts_per_day"]
        scheduled = get_daily_scheduled_count(account_name=acc, target_date=today_msk)
        status_icon = "🏆" if posted >= target else ("⏳" if scheduled > 0 else "💤")
        entry = (
            f"• {badge} <code>{html.escape(acc)}</code>: {status_icon} <b>{posted} из {target}</b> выложено "
            f"(в очереди на сегодня: {scheduled})\n"
        )
        if len(text) + len(entry) > 3500:
            break
        text += entry
        shown_accs += 1
    if len(accounts) > shown_accs:
        text += f"\n<i>… показаны первые {shown_accs} из {len(accounts)} аккаунтов.</i>\n"

    # Disk usage breakdown
    vb = get_volume_breakdown()
    if vb:
        text += f"\n💾 <b>Диск Volume:</b> {vb.get('used_mb', 0)} / {vb.get('total_mb', 500)} MB ({vb.get('used_pct', 0)}%)\n"

    autopilot = cfg.get("telegram", {}).get("autopilot", False) or cfg.get("autopilot", False)
    text += f"⚡ Режим: <b>{'АВТОПИЛОТ (автопостинг)' if autopilot else 'РУЧНАЯ ПРОВЕРКА'}</b>\n"
    return text


def get_channels_view(cfg: Optional[Dict[str, Any]] = None) -> Tuple[str, InlineKeyboardMarkup]:
    """Generates text and inline keyboard for Telegram channels."""
    if cfg is None:
        cfg = load_config()
    from modules.collector import is_telethon_configured
    channels = get_telegram_channels(cfg)
    collect_enabled = bool(cfg.get("telegram", {}).get("channel_collection_enabled", False))
    telethon_ok = is_telethon_configured()
    mode_text = "✅ Автосбор ВКЛЮЧЁН (раз в 15 мин)" if collect_enabled else "⏸️ Автосбор ОТКЛЮЧЁН (только ручная загрузка)"
    scope_text = "🔐 Публичные + закрытые (Telethon активен)" if telethon_ok else "🔓 Только публичные (t.me/s/)"

    text = (
        f"📢 <b>Каналы для сбора кружков ({len(channels)}):</b>\n"
        f"Режим: <code>{mode_text}</code>\n"
        f"Доступ: <code>{scope_text}</code>\n\n"
    )
    if not channels:
        text += "⚠️ <i>Каналы не настроены! Нажмите «➕ Добавить канал» ниже.</i>\n"
    else:
        shown_ch = 0
        for ch in channels:
            cursor = get_channel_cursor(ch)
            newest = cursor.get("newest_id", 0)
            oldest = cursor.get("oldest_id", 0)
            exhausted = " [архив исчерпан]" if cursor.get("history_exhausted") else ""
            ch_line = f"• <b>@{html.escape(ch)}</b> (сообщений: #{oldest}..#{newest}){exhausted}\n"
            if len(text) + len(ch_line) > 3450:
                break
            text += ch_line
            shown_ch += 1
        if len(channels) > shown_ch:
            text += f"<i>… показаны первые {shown_ch} из {len(channels)} каналов.</i>\n"

    text += (
        "\n<i>При нескольких каналах кружки берутся по очереди из каждого канала.</i>\n"
        "<b>Управление:</b>\n"
        "➕ Добавить: кнопка ниже или <code>/add_channel &lt;имя&gt;</code>\n"
        "➖ Удалить: <code>/del_channel &lt;имя&gt;</code>\n"
    )

    buttons = [
        [InlineKeyboardButton(text="➕ Добавить канал", callback_data="add_channel_prompt")],
    ]
    for ch in channels[:25]:
        del_cb = f"delch_{ch}"
        if _cb_fits(del_cb):
            buttons.append([
                InlineKeyboardButton(text=f"🗑️ Удалить @{ch[:32]}", callback_data=del_cb),
            ])
    toggle_text = "⏸️ Отключить автосбор" if collect_enabled else "▶️ Включить автосбор"
    buttons.append([
        InlineKeyboardButton(text=toggle_text, callback_data="toggle_channel_collect"),
    ])
    buttons.append([
        InlineKeyboardButton(text="📥 Собрать кружки сейчас", callback_data="trigger_collect"),
        InlineKeyboardButton(text="🔄 Обновить", callback_data="menu_channels"),
    ])
    buttons.append([
        InlineKeyboardButton(text="◀️ Управление", callback_data="open_settings"),
        InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status"),
    ])
    return text, InlineKeyboardMarkup(inline_keyboard=buttons)


def get_status_view(cfg: Optional[Dict[str, Any]] = None) -> Tuple[str, InlineKeyboardMarkup]:
    """Generates comprehensive plain-Russian status text and interactive action buttons."""
    if cfg is None:
        cfg = load_config()
    accounts = sync_and_get_accounts(cfg)
    ig_cnt, vk_cnt, yt_cnt = _count_accounts_by_platform(accounts, cfg)
    tg_cfg = (cfg.get("telegram") or {}) if isinstance(cfg, dict) else {}
    autopilot = bool(tg_cfg.get("autopilot", False) or cfg.get("autopilot", False))
    collect_enabled = bool(tg_cfg.get("channel_collection_enabled", False))
    channels_count = len(get_telegram_channels(cfg))
    dist_mode = get_distribution_mode(cfg)
    dist_text = "🌐 Кросспост (на все площадки)" if dist_mode == "crosspost_platforms" else "🔁 По очереди (1 ролик → 1 акк)"
    mode_text = (
        "⚡ Автопилот ВКЛ (сам рендерит и сам выкладывает)"
        if autopilot
        else "🛡️ Ручная проверка (ролики приходят вам на одобрение)"
    )
    collect_text = (
        f"✅ ВКЛ (раз в 15 мин, {channels_count} кан.)"
        if collect_enabled
        else f"⏸️ ОТКЛЮЧЁН ({channels_count} кан. — только ручной сбор/пересылка)"
    )

    total_posted_today = get_daily_posted_count()
    total_target_today = sum(a["posts_per_day"] for a in accounts)
    acc_stats = _get_account_pipeline_stats(cfg)

    with get_db_connection() as conn:
        rows = conn.execute("SELECT status, count(*) as cnt FROM videos GROUP BY status").fetchall()
        counts = {r["status"]: r["cnt"] for r in rows}
        approved_rows = conn.execute(
            "SELECT id, account_name, scheduled_at, caption, duration FROM videos WHERE status = 'APPROVED' ORDER BY scheduled_at ASC LIMIT 5"
        ).fetchall()
        active_render_rows = conn.execute(
            "SELECT id, account_name, status FROM videos WHERE status IN ('NEW', 'PROCESSING') ORDER BY id ASC LIMIT 5"
        ).fetchall()

    needs_review_count = counts.get("NEEDS_REVIEW", 0)
    approved_count = counts.get("APPROVED", 0)
    processing_count = counts.get("PROCESSING", 0)

    # Aggregate pipeline counts per platform so IG/YT/VK status is visible at a glance
    plat_totals: Dict[str, Dict[str, int]] = {}
    for a in accounts:
        p = a.get("platform") or get_account_platform(a["name"], cfg)
        st = acc_stats.get(a["name"], {})
        bucket = plat_totals.setdefault(p, {"APPROVED": 0, "NEEDS_REVIEW": 0, "WORK": 0, "POSTED": 0})
        bucket["APPROVED"] += int(st.get("APPROVED", 0))
        bucket["NEEDS_REVIEW"] += int(st.get("NEEDS_REVIEW", 0))
        bucket["WORK"] += int(st.get("NEW", 0)) + int(st.get("PROCESSING", 0))
        bucket["POSTED"] += int(st.get("POSTED", 0))

    msg = (
        f"📊 <b>Статус Reels Factory</b>\n\n"
        f"🌐 <b>Площадки ({len(accounts)}):</b> "
        f"📸 IG: <b>{ig_cnt}</b> · 💙 VK: <b>{vk_cnt}</b> · ▶️ YT: <b>{yt_cnt}</b>\n"
        f"⚙️ <code>{html.escape('Автопилот' if autopilot else 'Ручная проверка')}</code> · "
        f"<code>{html.escape('Кросспост' if dist_mode == 'crosspost_platforms' else 'По очереди')}</code> · "
        f"Автосбор каналов: <code>{html.escape('ВКЛ' if collect_enabled else 'ОТКЛЮЧЁН')}</code>\n"
        f"📈 <b>Выложено сегодня:</b> <b>{total_posted_today} из {total_target_today}</b>\n\n"
        f"<b>Очередь и обработка:</b>\n"
        f"• ⏳ Рендерятся сейчас (PROCESSING): <b>{processing_count}</b> (новых: {counts.get('NEW', 0)})\n"
        f"• 👀 На проверке: <b>{needs_review_count}</b> · 📅 В расписании: <b>{approved_count}</b> · ✅ Всего вышло: <code>{counts.get('POSTED', 0)}</code>\n\n"
    )
    if len(plat_totals) > 1:
        msg += "<b>По площадкам сейчас:</b>\n"
        plat_names = [("instagram", "📸 Instagram"), ("youtube", "▶️ YouTube"), ("vk", "💙 VK")]
        for pk, plabel in plat_names:
            if pk in plat_totals:
                pt = plat_totals[pk]
                msg += (
                    f"• {plabel}: 📅 в очереди <b>{pt['APPROVED']}</b> · "
                    f"👀 проверка <b>{pt['NEEDS_REVIEW']}</b> · ⏳ рендер {pt['WORK']} · ✅ всего {pt['POSTED']}\n"
                )
        msg += "\n"

    if active_render_rows:
        msg += "⏳ <b>Сейчас в работе (рендер):</b>\n"
        for rr in active_render_rows[:3]:
            st_lbl = "рендерится..." if rr["status"] == "PROCESSING" else "в очереди на рендер"
            msg += f"• <b>#{rr['id']}</b> [<code>{html.escape(rr['account_name'] or 'acc1')}</code>] — <i>{st_lbl}</i>\n"
        msg += "\n"
    if autopilot and not collect_enabled:
        msg += "⚠️ <i>Автопилот включён, но автосбор выключен — новые кружки сами не скачиваются (работают пересланные вручную).</i>\n\n"

    if approved_rows:
        msg += "⏰ <b>Ближайшие выходы:</b>\n"
        for ar in approved_rows[:3]:
            ar_id = ar["id"]
            ar_acc = ar["account_name"] or "acc1"
            ar_badge = get_platform_badge(get_account_platform(ar_acc, cfg))
            ar_time = format_scheduled_time_human(ar["scheduled_at"])
            ar_cap = (ar["caption"] or "—")[:24]
            msg += f"• <b>#{ar_id}</b> [{ar_badge} <code>{html.escape(str(ar_acc))}</code>] <b>{html.escape(str(ar_time))}</b> — <i>{html.escape(ar_cap)}</i>\n"
        msg += "\n"

    from modules.collector import is_account_configured

    msg += f"👥 <b>Профили ({len(accounts)}):</b>\n"

    plats_present = set()
    empty_ready_accs: List[str] = []
    shown_status_accs = 0
    for a in accounts[:25]:
        state_icon = "⏸️ Пауза" if a["is_paused"] else "✅"
        plat = a.get("platform") or get_account_platform(a["name"], cfg)
        plats_present.add(plat)
        badge = a.get("badge") or get_platform_badge(plat)
        configured = is_account_configured(a["name"], cfg)
        ready_mark = "" if configured else " ⚠️ нет ключа"
        mode_lbl = _format_account_mode_label(a, cfg)
        posted_acc = get_daily_posted_count(account_name=a["name"])
        st = acc_stats.get(a["name"], {})
        q_acc = int(st.get("APPROVED", 0))
        rev_acc = int(st.get("NEEDS_REVIEW", 0))
        wrk_acc = int(st.get("NEW", 0)) + int(st.get("PROCESSING", 0))
        next_s = format_scheduled_time_human(st.get("next_scheduled_at")) if st.get("next_scheduled_at") else "—"
        if configured and not a["is_paused"] and (q_acc + rev_acc + wrk_acc) == 0:
            empty_ready_accs.append(a["name"])
        acc_line = (
            f"• {badge} <code>{html.escape(a['name'])}</code> [{mode_lbl}]: {state_icon}{ready_mark} · "
            f"📅 очер.: <b>{q_acc}</b> · 👀 пров.: {rev_acc} · ✅ <b>{posted_acc}/{a['posts_per_day']}</b>/д"
            + (f" (ближ.: {html.escape(str(next_s))})" if q_acc > 0 else "")
            + "\n"
        )
        if len(msg) + len(acc_line) > 3560:
            break
        msg += acc_line
        shown_status_accs += 1
    if len(accounts) > shown_status_accs:
        msg += f"<i>... и ещё {len(accounts) - shown_status_accs} профилей</i>\n"

    clone_offer: Optional[Tuple[str, str, int]] = None
    for empty_acc in empty_ready_accs:
        found = _find_clone_source_for_account(empty_acc, cfg)
        if found:
            cand_cb = f"clone_acc_{found[0]}|{empty_acc}"
            if _cb_fits(cand_cb):
                clone_offer = (found[0], empty_acc, found[1])
                break

    if empty_ready_accs and (approved_count + needs_review_count + processing_count) > 0:
        empty_str = ", ".join(f"<code>{html.escape(n)}</code>" for n in empty_ready_accs[:3])
        if clone_offer:
            msg += (
                f"\n💡 <b>У {empty_str} пока 0 роликов:</b> можно в 1 клик перелить готовые ролики с <code>{html.escape(clone_offer[0])}</code> "
                f"или переслать/собрать новые.\n"
            )
        elif dist_mode != "crosspost_platforms":
            msg += (
                f"\n💡 <b>Почему у {empty_str} пока 0:</b> включён режим «По очереди». Включите <b>Кросспост</b> — новые кружки пойдут сразу на все площадки.\n"
            )
    if "vk" not in plats_present or "youtube" not in plats_present:
        msg += "\n💡 <i>Чтобы добавить VK Видео или YouTube Shorts, нажмите «🌐 Площадки» ниже.</i>\n"

    try:
        from modules.publisher import PUBLISHER_HEALTH, parse_iso_utc
        last_err = PUBLISHER_HEALTH.get("last_error")
        last_err_at = PUBLISHER_HEALTH.get("last_error_at")
        if last_err and last_err_at:
            err_dt = parse_iso_utc(last_err_at)
            now_dt = datetime.datetime.now(timezone.utc)
            if err_dt and (now_dt - err_dt).total_seconds() < 7200:
                msg += f"\n⚠️ <b>Последний сбой:</b> <code>{html.escape(str(last_err)[:110])}</code>\n"
    except Exception:
        pass

    buttons = []
    top_row: List[InlineKeyboardButton] = []
    if needs_review_count > 0:
        top_row.append(_btn(f"👀 На проверке ({needs_review_count})", "view_reviews", style="primary"))
    if approved_count > 0 or len(plat_totals) > 1:
        top_row.append(_btn(f"📅 Очередь ({approved_count})", "view_approved_queue", style="primary" if needs_review_count == 0 else None))
    if top_row:
        buttons.append(top_row)

    if len(plat_totals) > 1:
        plat_row: List[InlineKeyboardButton] = []
        if ig_cnt > 0:
            plat_row.append(_btn(f"📸 IG ({plat_totals.get('instagram', {}).get('APPROVED', 0)})", "queue_plat_instagram"))
        if yt_cnt > 0:
            plat_row.append(_btn(f"▶️ YouTube ({plat_totals.get('youtube', {}).get('APPROVED', 0)})", "queue_plat_youtube"))
        if vk_cnt > 0:
            plat_row.append(_btn(f"💙 VK ({plat_totals.get('vk', {}).get('APPROVED', 0)})", "queue_plat_vk"))
        if plat_row:
            buttons.append(plat_row)

    if clone_offer:
        src_c, tgt_c, cnt_c = clone_offer
        cb_cl = f"clone_acc_{src_c}|{tgt_c}"
        if _cb_fits(cb_cl):
            buttons.append([_btn(f"📤 Залить готовые {src_c} → {tgt_c} ({cnt_c} шт.)", cb_cl, style="success")])

    if empty_ready_accs and dist_mode != "crosspost_platforms" and len(plat_totals) > 1:
        buttons.append([_btn("🌐 Включить Кросспост (IG + VK + YT)", "enable_crosspost_mode", style="primary")])

    if autopilot and not collect_enabled:
        buttons.append([_btn("▶️ Включить автосбор каналов", "toggle_channel_collect", style="success")])

    buttons.append([
        _btn("📥 Собрать кружки", "trigger_collect", style="success"),
        _btn(f"🌐 Площадки ({len(accounts)})", "menu_platforms"),
    ])
    buttons.append([
        _btn("⚙️ Управление", "open_settings"),
        _btn("🧬 Уникализатор", "open_uniquifier"),
    ])
    buttons.append([
        _btn("🔄 Обновить", "refresh_status"),
        _btn("📖 Гайд", "open_guide"),
    ])
    if counts.get("FAILED", 0) > 0:
        buttons.append([_btn(f"⚠️ Ошибки ({counts.get('FAILED', 0)})", "view_failed_errors", style="danger")])

    kb = InlineKeyboardMarkup(inline_keyboard=buttons)
    return msg, kb


def get_status_text() -> str:
    """Backwards-compatible string helper."""
    text, _ = get_status_view()
    return text


async def show_needs_review_list(target: types.Message | types.CallbackQuery):
    """Displays detailed list of videos awaiting review with individual and bulk actions."""
    try:
        with get_db_connection() as conn:
            rows = conn.execute("SELECT * FROM videos WHERE status = 'NEEDS_REVIEW' ORDER BY id DESC LIMIT 15").fetchall()

        if not rows:
            text = "🎉 <b>На проверке нет роликов!</b>\nОчередь чиста."
            if isinstance(target, types.CallbackQuery):
                await target.message.answer(text, parse_mode="HTML")
                await target.answer()
            else:
                await target.answer(text, parse_mode="HTML")
            return

        text = f"📋 <b>Ролики на проверке ({len(rows)} шт.):</b>\n\n"
        buttons = [
            [InlineKeyboardButton(text=f"📤 Прислать видео на проверку (до {min(len(rows), 5)} шт.)", callback_data="send_all_pending_videos")]
        ]
        for r in rows:
            v = dict(r)
            vid_id = v["id"]
            acc = v.get("account_name", "acc1")
            dur = f"{v.get('duration', 0):.0f}с" if v.get("duration") else "?"
            cap = (v.get("caption") or "—")[:40]
            text += f"• <b>#{vid_id}</b> [<code>{html.escape(str(acc))}</code>] ({dur})\n  <i>{html.escape(cap)}</i>\n\n"
            buttons.append([
                InlineKeyboardButton(text=f"#{vid_id} 🎬 Видео", callback_data=f"sendfile_{vid_id}"),
                InlineKeyboardButton(text=f"#{vid_id} ✅ В очередь", callback_data=f"approve_{vid_id}"),
                InlineKeyboardButton(text=f"#{vid_id} ❌", callback_data=f"reject_{vid_id}"),
            ])

        buttons.append([
            InlineKeyboardButton(text=f"✅ Одобрить все ({len(rows)} шт.)", callback_data="approve_all_pending"),
            InlineKeyboardButton(text=f"🗑️ Отклонить все ({len(rows)} шт.)", callback_data="reject_all_pending"),
        ])
        buttons.append([
            InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status"),
            InlineKeyboardButton(text="📅 Очередь", callback_data="view_approved_queue"),
        ])

        kb = InlineKeyboardMarkup(inline_keyboard=buttons)
        if isinstance(target, types.CallbackQuery):
            await target.message.answer(text, reply_markup=kb, parse_mode="HTML")
            await target.answer()
        else:
            await target.answer(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in show_needs_review_list: {e}", exc_info=True)
        err_msg = f"⚠️ Ошибка при открытии списка на проверке: {html.escape(str(e))}"
        if isinstance(target, types.CallbackQuery):
            await target.message.answer(err_msg, parse_mode="HTML")
            await target.answer()
        else:
            await target.answer(err_msg, parse_mode="HTML")


def _build_queue_platform_filter_row(
    cfg: Dict[str, Any],
    plat_counts: Dict[str, int],
    total_count: int,
    active_plat: str = "all",
    account_filter: Optional[str] = None,
) -> Optional[List[InlineKeyboardButton]]:
    """Builds 1-tap platform filter row for the Telegram queue view when multiple platforms exist."""
    accounts = sync_and_get_accounts(cfg)
    present = []
    for p_key, p_lbl in (("instagram", "📸 IG"), ("youtube", "▶️ YT"), ("vk", "💙 VK")):
        has_acc = any((a.get("platform") or get_account_platform(a["name"], cfg)) == p_key for a in accounts)
        if has_acc or plat_counts.get(p_key, 0) > 0:
            present.append((p_key, p_lbl))
    if len(present) <= 1 and not account_filter:
        return None
    row: List[InlineKeyboardButton] = []
    all_active = (active_plat == "all" and not account_filter)
    row.append(_btn(f"{'• ' if all_active else ''}🌐 Все ({total_count})", "queue_plat_all", style="primary" if all_active else None))
    for p_key, p_lbl in present:
        is_cur = (active_plat == p_key and not account_filter)
        cnt = plat_counts.get(p_key, 0)
        row.append(_btn(f"{'• ' if is_cur else ''}{p_lbl} ({cnt})", f"queue_plat_{p_key}", style="primary" if is_cur else None))
    return row


async def show_approved_queue_list(
    target: types.Message | types.CallbackQuery,
    platform_filter: str = "all",
    account_filter: Optional[str] = None,
    edit_in_place: bool = False,
    answer_callback: bool = True,
):
    """Displays scheduled APPROVED videos waiting for publication, with per-platform filtering and clear YouTube/VK/IG status."""
    try:
        cfg = load_config()
        norm_plat = str(platform_filter or "all").lower()
        if norm_plat not in ("all", "instagram", "youtube", "vk"):
            norm_plat = "all"

        with get_db_connection() as conn:
            all_approved_rows = conn.execute(
                "SELECT * FROM videos WHERE status = 'APPROVED' ORDER BY scheduled_at ASC LIMIT 200"
            ).fetchall()
            pending_rows = conn.execute(
                "SELECT id, account_name, status FROM videos WHERE status IN ('NEW', 'PROCESSING') ORDER BY id ASC LIMIT 50"
            ).fetchall()
            review_rows = conn.execute(
                "SELECT id, account_name FROM videos WHERE status = 'NEEDS_REVIEW' ORDER BY id ASC LIMIT 50"
            ).fetchall()

        all_items = [dict(r) for r in all_approved_rows]
        plat_counts: Dict[str, int] = {"instagram": 0, "youtube": 0, "vk": 0}
        for item in all_items:
            p = get_account_platform(item.get("account_name") or "acc1", cfg)
            plat_counts[p] = plat_counts.get(p, 0) + 1

        if account_filter:
            filtered_rows = [it for it in all_items if (it.get("account_name") or "acc1") == account_filter]
        elif norm_plat != "all":
            filtered_rows = [it for it in all_items if get_account_platform(it.get("account_name") or "acc1", cfg) == norm_plat]
        else:
            filtered_rows = all_items

        display_rows = filtered_rows[:60]

        async def _reply_queue(msg_text: str, reply_kb: InlineKeyboardMarkup) -> None:
            if isinstance(target, types.CallbackQuery):
                if edit_in_place and target.message:
                    try:
                        await target.message.edit_text(msg_text, reply_markup=reply_kb, parse_mode="HTML")
                        if answer_callback:
                            try:
                                await target.answer()
                            except Exception:
                                pass
                        return
                    except TelegramBadRequest as te:
                        if "message is not modified" in str(te).lower():
                            if answer_callback:
                                try:
                                    await target.answer()
                                except Exception:
                                    pass
                            return
                    except Exception:
                        pass
                if target.message:
                    await target.message.answer(msg_text, reply_markup=reply_kb, parse_mode="HTML")
                if answer_callback:
                    try:
                        await target.answer()
                    except Exception:
                        pass
            else:
                await target.answer(msg_text, reply_markup=reply_kb, parse_mode="HTML")

        plat_labels = {"instagram": "📸 Instagram", "youtube": "▶️ YouTube Shorts", "vk": "💙 VK"}
        scope_title = (
            f"профиль <code>{html.escape(account_filter)}</code>"
            if account_filter
            else (plat_labels.get(norm_plat, "Все площадки") if norm_plat != "all" else "Все площадки")
        )
        summary_line = (
            f"📸 IG: <b>{plat_counts.get('instagram', 0)}</b> · "
            f"▶️ YouTube: <b>{plat_counts.get('youtube', 0)}</b> · "
            f"💙 VK: <b>{plat_counts.get('vk', 0)}</b>\n"
        )

        clone_target_acc: Optional[str] = None
        if account_filter:
            from modules.collector import is_account_configured
            accs_map = {a["name"]: a for a in sync_and_get_accounts(cfg)}
            acc_meta = accs_map.get(account_filter) or {}
            if not acc_meta.get("is_paused") and is_account_configured(account_filter, cfg):
                clone_target_acc = account_filter
        elif norm_plat != "all":
            from modules.collector import is_account_configured
            accs_cfg = sync_and_get_accounts(cfg)
            ready_plat_accs = [
                a["name"]
                for a in accs_cfg
                if (a.get("platform") or get_account_platform(a["name"], cfg)) == norm_plat
                and not a["is_paused"]
                and is_account_configured(a["name"], cfg)
            ]
            if ready_plat_accs:
                clone_target_acc = ready_plat_accs[0]

        if not display_rows:
            def _matches_scope(acc_val: Optional[str]) -> bool:
                acc_s = acc_val or "acc1"
                if account_filter:
                    return acc_s == account_filter
                if norm_plat != "all":
                    return get_account_platform(acc_s, cfg) == norm_plat
                return True

            pending_scoped = [dict(r) for r in pending_rows if _matches_scope(r["account_name"])]
            review_scoped = [dict(r) for r in review_rows if _matches_scope(r["account_name"])]
            dist_mode = get_distribution_mode(cfg)
            acc_stats = _get_account_pipeline_stats(cfg)
            scoped_posted = sum(
                int(acc_stats.get(a["name"], {}).get("POSTED", 0))
                for a in sync_and_get_accounts(cfg)
                if _matches_scope(a["name"])
            )

            extra_lines = ""
            if pending_scoped:
                ids_str = ", ".join(f"#{r['id']}" for r in pending_scoped[:5])
                extra_lines += f"\n⏳ Сейчас рендерятся: <b>{ids_str}</b> (результат придёт через ~30–60 сек)."
            if review_scoped:
                extra_lines += f"\n👀 Ждут вашей проверки: <b>{len(review_scoped)} шт.</b> (раздел «🎬 На проверке»)."
            if scoped_posted > 0:
                extra_lines += f"\n✅ Уже опубликовано: <b>{scoped_posted}</b> рол."

            clone_cand = _find_clone_source_for_account(clone_target_acc, cfg) if clone_target_acc else None
            cb_cl = f"clone_acc_{clone_cand[0]}|{clone_target_acc}" if (clone_cand and clone_target_acc) else ""
            can_offer_clone = bool(clone_cand and clone_target_acc and _cb_fits(cb_cl))
            why_hint = ""
            if (norm_plat != "all" or account_filter) and len(all_items) > 0:
                if can_offer_clone and clone_cand and clone_target_acc:
                    why_hint = (
                        f"\n\n💡 <b>Можно за 1 клик перелить {clone_cand[1]} готовых роликов</b> с "
                        f"<code>{html.escape(clone_cand[0])}</code> в <code>{html.escape(clone_target_acc)}</code> (без перерендера), "
                        "либо переслать новые кружки боту."
                    )
                elif dist_mode != "crosspost_platforms":
                    why_hint = (
                        "\n\n💡 <b>Почему здесь пусто, когда в другой площадке есть ролики:</b>\n"
                        "Эта очередь собиралась раньше или включён режим <b>«По очереди»</b>.\n"
                        "Нажмите <b>«🌐 Включить Кросспост»</b> ниже или перешлите новый кружок боту — новые ролики автоматически пойдут сюда тоже."
                    )
                else:
                    why_hint = (
                        "\n\n💡 <i>Режим Кросспост уже включён — перешлите новый кружок или нажмите «📥 Собрать кружки сейчас», чтобы наполнить и эту площадку.</i>"
                    )
            elif not extra_lines:
                why_hint = "\nОдобрите ролики из раздела «📋 На проверке» или перешлите кружок в чат."

            text = (
                f"📋 <b>Очередь ({scope_title}): 0 шт.</b>\n"
                f"{summary_line}\n"
                f"Здесь пока нет роликов, запланированных к автоматическому выходу."
                f"{extra_lines}{why_hint}"
            )
            btns: List[List[InlineKeyboardButton]] = []
            filt_row = _build_queue_platform_filter_row(cfg, plat_counts, len(all_items), active_plat=norm_plat, account_filter=account_filter)
            if filt_row:
                btns.append(filt_row)
            if can_offer_clone and clone_cand and clone_target_acc:
                btns.append([_btn(f"📤 Залить готовые {clone_cand[0]} → {clone_target_acc} ({clone_cand[1]} шт.)", cb_cl, style="success")])
            if review_scoped:
                btns.append([_btn(f"📋 На проверке ({len(review_rows)})", "view_reviews", style="primary")])
            if (norm_plat != "all" or account_filter) and dist_mode != "crosspost_platforms":
                btns.append([_btn("🌐 Включить Кросспост (IG + VK + YT)", "enable_crosspost_mode", style="primary")])
            btns.append([
                _btn("📥 Собрать кружки", "trigger_collect"),
                _btn("◀️ Назад в Статус", "refresh_status"),
            ])
            await _reply_queue(text, InlineKeyboardMarkup(inline_keyboard=btns))
            return

        months = [
            "", "января", "февраля", "марта", "апреля", "мая", "июня",
            "июля", "августа", "сентября", "октября", "ноября", "декабря"
        ]
        now_msk = get_now_msk()
        groups: Dict[str, List[Dict[str, Any]]] = {}

        for v in display_rows:
            sched_str = v.get("scheduled_at")
            if sched_str:
                try:
                    dt = datetime.datetime.fromisoformat(sched_str.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    dt_msk = dt.astimezone(MSK_TZ)
                    diff_days = (dt_msk.date() - now_msk.date()).days
                    m_name = months[dt_msk.month]
                    if diff_days == 0:
                        day_header = f"📅 Сегодня, {dt_msk.day} {m_name}"
                    elif diff_days == 1:
                        day_header = f"📅 Завтра, {dt_msk.day} {m_name}"
                    elif diff_days == 2:
                        day_header = f"📅 Послезавтра, {dt_msk.day} {m_name}"
                    else:
                        day_header = f"📅 {dt_msk.day} {m_name}"
                    v["_time_str"] = dt_msk.strftime("%H:%M")
                except Exception:
                    day_header = "📅 Запланированные ролики"
                    v["_time_str"] = "??:??"
            else:
                day_header = "📅 Без точного времени"
                v["_time_str"] = "—"

            if day_header not in groups:
                groups[day_header] = []
            groups[day_header].append(v)

        total_filtered = len(filtered_rows)
        text = (
            f"📋 <b>Очередь к публикации ({scope_title}: {total_filtered} шт.):</b>\n"
            f"{summary_line}\n"
        )

        queue_truncated = False
        for day_title, vids in groups.items():
            day_hdr = f"<b>{day_title}</b> ({len(vids)} шт.):\n"
            if len(text) + len(day_hdr) > 3700:
                queue_truncated = True
                break
            text += day_hdr
            for v in vids:
                vid_id = v["id"]
                acc = v.get("account_name", "acc1")
                badge = get_platform_badge(get_account_platform(acc, cfg))
                t_str = v.get("_time_str", "")
                cap = (v.get("caption") or "—")[:35].strip()
                dur = f"({v.get('duration', 0):.0f}с)" if v.get("duration") else ""
                entry = f"• <b>#{vid_id}</b> [{badge} <code>{html.escape(str(acc))}</code>] ⏰ <b>{t_str}</b> (МСК) {dur}\n  <i>«{html.escape(cap)}»</i>\n"
                if len(text) + len(entry) > 3750:
                    queue_truncated = True
                    break
                text += entry
            if queue_truncated:
                break
            text += "\n"

        if queue_truncated:
            text += "\n<i>... часть очереди скрыта (лимит сообщения)</i>"

        buttons: List[List[InlineKeyboardButton]] = []
        filt_row = _build_queue_platform_filter_row(cfg, plat_counts, len(all_items), active_plat=norm_plat, account_filter=account_filter)
        if filt_row:
            buttons.append(filt_row)

        first_vid = display_rows[0]
        first_id = first_vid["id"]
        buttons.append([
            _btn(f"🚀 Опубликовать #{first_id} сейчас", f"pubnow_{first_id}", style="success")
        ])

        if len(display_rows) <= 3:
            for vid in display_rows:
                buttons.append([
                    _btn(f"❌ Отменить #{vid['id']}", f"reject_{vid['id']}", style="danger")
                ])

        use_acc_clr = bool(account_filter and _cb_fits(f"ask_clr_acc_{account_filter}"))
        clear_cb = (
            f"ask_clr_acc_{account_filter}"
            if use_acc_clr
            else (f"ask_clr_plat_{norm_plat}" if norm_plat != "all" else "ask_clr_all")
        )
        clear_lbl = (
            f"🗑️ Очистить {account_filter}"
            if use_acc_clr
            else (f"🗑️ Очистить {norm_plat.upper()}" if norm_plat != "all" else "🗑️ Очистить всю очередь")
        )
        refresh_cb = f"queue_acc_{account_filter}" if (account_filter and _cb_fits(f"queue_acc_{account_filter}")) else (f"queue_plat_{norm_plat}" if norm_plat != "all" else "view_approved_queue")
        buttons.append([
            _btn(clear_lbl, clear_cb, style="danger"),
            _btn("🔄 Обновить", refresh_cb),
            _btn("◀️ Статус", "refresh_status"),
        ])
        await _reply_queue(text, InlineKeyboardMarkup(inline_keyboard=buttons))
    except Exception as e:
        logger.error(f"Error in show_approved_queue_list: {e}", exc_info=True)
        err_msg = f"⚠️ Ошибка очереди: {html.escape(str(e))}"
        if isinstance(target, types.CallbackQuery):
            if target.message:
                await target.message.answer(err_msg, parse_mode="HTML")
            if answer_callback:
                try:
                    await target.answer()
                except Exception:
                    pass
        else:
            await target.answer(err_msg, parse_mode="HTML")


async def show_posts_menu(target: types.Message | types.CallbackQuery, answer_callback: bool = True):
    """Interactive inline menu to configure posts per day per account."""
    cfg = load_config()
    accounts = sync_and_get_accounts(cfg)

    text = (
        "⚙️ <b>Количество публикаций в день:</b>\n\n"
        "Настройте суточную норму для каждого аккаунта кнопками или установите любое число командой:\n"
        "<code>/set_posts &lt;acc&gt; &lt;число&gt;</code> (без ограничений, например <code>/set_posts acc1 15</code>)\n\n"
    )
    buttons = []
    for a in accounts[:20]:
        acc = a["name"]
        ppd = a["posts_per_day"]
        badge = a.get("badge") or ""
        text += f"• {badge} <code>{html.escape(acc)}</code>: <b>{ppd}</b> постов/день\n"
        if _cb_fits(f"ppd_{acc}_{ppd + 5}") and _cb_fits(f"ppd_{acc}_{max(1, ppd - 1)}"):
            buttons.append([
                InlineKeyboardButton(text=f"{acc[:20]}: -1", callback_data=f"ppd_{acc}_{max(1, ppd - 1)}"),
                InlineKeyboardButton(text=f"{ppd}/день", callback_data="noop"),
                InlineKeyboardButton(text="+1", callback_data=f"ppd_{acc}_{ppd + 1}"),
                InlineKeyboardButton(text="+5", callback_data=f"ppd_{acc}_{ppd + 5}"),
            ])
    if len(accounts) > 20:
        text += f"\n<i>Показаны первые 20 из {len(accounts)} профилей (остальные через /set_posts).</i>"

    buttons.append([
        InlineKeyboardButton(text="🌐 Площадки", callback_data="menu_platforms"),
        InlineKeyboardButton(text="⚙️ Назад в управление", callback_data="open_settings"),
    ])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)
    if isinstance(target, types.CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest as e:
            if "message is not modified" not in str(e).lower():
                await target.message.answer(text, reply_markup=kb, parse_mode="HTML")
        if answer_callback:
            await target.answer()
    else:
        await target.answer(text, reply_markup=kb, parse_mode="HTML")
async def show_base_caption_menu(target: types.Message | types.CallbackQuery):
    """Interactive inline menu to view and configure default captions per account."""
    cfg = load_config()
    accounts = sync_and_get_accounts(cfg)

    text = (
        "✏️ <b>Базовые описания Reels (подпись по умолчанию):</b>\n\n"
        "Это описание автоматически подставляется в каждый новый ролик профиля при рендеринге:\n\n"
    )
    buttons = []
    shown_cap = 0
    for a in accounts[:25]:
        acc = a["name"]
        badge = a.get("badge") or ""
        raw_cap = a["default_caption"] or "Не задано (используется общий шаблон)"
        cap = (raw_cap[:60] + "…") if len(raw_cap) > 60 else raw_cap
        entry = f"• {badge} <b>{html.escape(acc)}</b>:\n  <i>{html.escape(cap)}</i>\n\n"
        if len(text) + len(entry) > 3750:
            break
        text += entry
        shown_cap += 1
        if _cb_fits(f"clear_base_cap_{acc}") and _cb_fits(f"set_base_cap_{acc}"):
            buttons.append([
                InlineKeyboardButton(text=f"✏️ Изменить {acc[:20]}", callback_data=f"set_base_cap_{acc}"),
                InlineKeyboardButton(text=f"🗑️ Очистить {acc[:20]}", callback_data=f"clear_base_cap_{acc}"),
            ])
    if len(accounts) > shown_cap:
        text += f"\n<i>… показаны первые {shown_cap} из {len(accounts)} профилей (остальные через /set_default_caption).</i>"

    buttons.append([
        InlineKeyboardButton(text="◀️ Управление", callback_data="open_settings"),
        InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status"),
    ])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)
    if isinstance(target, types.CallbackQuery):
        await target.message.answer(text, reply_markup=kb, parse_mode="HTML")
        await target.answer()
    else:
        await target.answer(text, reply_markup=kb, parse_mode="HTML")
async def show_pause_menu(target: types.Message | types.CallbackQuery, answer_callback: bool = True):
    """Interactive inline menu to toggle account pause state."""
    cfg = load_config()
    accounts = sync_and_get_accounts(cfg)
    text = f"⏸️ <b>Управление публикацией аккаунтов (всего: {len(accounts)}):</b>\n\n"
    buttons = []
    shown_pause = 0
    for a in accounts[:25]:
        acc = a["name"]
        badge = a.get("badge") or get_platform_badge(get_account_platform(acc, cfg))
        is_paused = a["is_paused"]
        raw_reason = a.get("pause_reason", "").strip()
        reason = (raw_reason[:75] + "…") if len(raw_reason) > 75 else raw_reason
        if is_paused:
            status = f"⏸️ На паузе (<i>{html.escape(reason)}</i>)" if reason else "⏸️ На паузе"
        else:
            status = "✅ Активен"

        entry = f"• {badge} <code>{html.escape(acc)}</code>: {status}\n"
        if len(text) + len(entry) > 3750:
            break
        text += entry
        shown_pause += 1
        cb_p = f"resume_acc_{acc}" if is_paused else f"pause_acc_{acc}"
        if _cb_fits(cb_p):
            action_btn = (
                InlineKeyboardButton(text=f"▶️ Возобновить {acc[:24]}", callback_data=cb_p)
                if is_paused
                else InlineKeyboardButton(text=f"⏸️ Поставить на паузу {acc[:24]}", callback_data=cb_p)
            )
            buttons.append([action_btn])
    if len(accounts) > shown_pause:
        text += f"\n<i>… показаны первые {shown_pause} из {len(accounts)} аккаунтов. Для остальных используйте /pause &lt;имя&gt; или /resume &lt;имя&gt;.</i>\n"

    buttons.append([InlineKeyboardButton(text="⚙️ Назад в управление", callback_data="open_settings")])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)

    if isinstance(target, types.CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest as e:
            if "message is not modified" not in str(e).lower():
                await target.message.answer(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await target.message.answer(text, reply_markup=kb, parse_mode="HTML")
        finally:
            if answer_callback:
                try:
                    await target.answer()
                except Exception:
                    pass
    else:
        await target.answer(text, reply_markup=kb, parse_mode="HTML")
async def show_autopilot_menu(target: types.Message | types.CallbackQuery):
    """Interactive inline menu for autopilot toggling."""
    cfg = load_config()
    val = cfg.get("telegram", {}).get("autopilot", False) or cfg.get("autopilot", False)
    text = (
        f"⚡ <b>Режим автопилота:</b> <code>{'ВКЛЮЧЁН ⚡' if val else 'ВЫКЛЮЧЕН (Ручная модерация) 🛡️'}</code>\n\n"
        f"• <b>ВКЛЮЧЁН:</b> ролики после рендера сразу планируются в график (<code>APPROVED</code>), а для пересланных вами вручную приходит карточка с кнопками.\n"
        f"• <b>ВЫКЛЮЧЕН:</b> новые и ещё рендерящиеся ролики приходят вам на проверку в Telegram.\n"
        f"• <i>Уже запланированная очередь при выключении продолжает выходить по расписанию (при желании её можно перенести на проверку в 1 клик).</i>\n"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="⚡ Включить автопилот", callback_data="set_autopilot_on"),
                InlineKeyboardButton(text="🛡️ Выключить автопилот", callback_data="set_autopilot_off"),
            ]
        ]
    )
    if isinstance(target, types.CallbackQuery):
        await target.message.answer(text, reply_markup=kb, parse_mode="HTML")
        await target.answer()
    else:
        await target.answer(text, reply_markup=kb, parse_mode="HTML")
HELP_TEXT = (
    "👋 <b>Добро пожаловать в Reels Factory!</b>\n"
    "<i>Бот сам делает из кружков готовые вертикальные видео 9:16 и выкладывает их в Instagram, VK и YouTube Shorts.</i>\n\n"
    "<b>Как пользоваться за 10 секунд (кнопки внизу):</b>\n"
    "1️⃣ <b>📊 Статус</b> — главная панель: сколько у вас аккаунтов IG / VK / YT, что сейчас рендерится и вышло ли сегодня.\n"
    "2️⃣ <b>🎬 На проверке</b> — готовые ролики, которые ждут вашего «✅ В очередь» (если выключен Автопилот).\n"
    "3️⃣ <b>📅 Очередь</b> — список, во сколько (МСК) и на какой аккаунт выйдет каждый ролик.\n"
    "4️⃣ <b>⚙️ Управление</b> — включение Автопилота, Площадок, Каналов-доноров, AI-описаний, Лимитов и Очистки диска.\n\n"
    "💡 <i>Также можете просто переслать сюда любой кружок или короткое видео — бот сразу возьмёт его в работу!</i>"
)


def get_guide_view() -> Tuple[str, InlineKeyboardMarkup]:
    """Plain-Russian beginner guide explaining every menu and toggle."""
    text = (
        "📖 <b>Понятная инструкция по Reels Factory</b>\n\n"
        "<b>1. Откуда берутся видео?</b>\n"
        "• Автоматически каждые 15 мин из каналов в разделе <b>📢 Каналы-доноры</b> (если включён Автосбор).\n"
        "• Либо вы сами пересылаете кружок / короткое видео прямо в этот чат.\n\n"
        "<b>2. Автопилот vs Ручная проверка:</b>\n"
        "• <b>⚡ Автопилот ВКЛ:</b> бот сам собирает, монтирует и ставит в расписание.\n"
        "• <b>🛡️ Автопилот ВЫКЛ:</b> бот монтирует видео и присылает его вам на одобрение кнопками.\n\n"
        "<b>3. По очереди vs Кросспост:</b>\n"
        "• <b>🔁 По очереди:</b> 1 кружок → 1 аккаунт по кругу.\n"
        "• <b>🌐 Кросспост:</b> 1 кружок монтируется и выходит сразу во всех подключённых площадках (IG + VK + YT).\n\n"
        "<b>4. Где включить Trial Reels (Пробный режим), Уникализацию и Зеркало?</b>\n"
        "Откройте <b>🌐 Площадки</b> → нажмите на нужный аккаунт → там в 1 клик переключаются все режимы с пояснением."
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🧪 Про Trial Reels, Уникализацию и Хештеги", callback_data="open_growth_guide")],
        [
            InlineKeyboardButton(text="🌐 Площадки", callback_data="menu_platforms"),
            InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status"),
        ],
    ])
    return text, kb


def get_growth_guide_view() -> Tuple[str, InlineKeyboardMarkup]:
    """Explains Trial Reels, Uniqualization, SEO captions & hashtags simply."""
    text = (
        "🧪 <b>Как режимы и уникализация дают больше просмотров</b>\n\n"
        "<b>1. 🧪 Пробный режим Instagram (Trial Reels):</b>\n"
        "• Instagram сначала показывает ролик <b>только тем, кто НЕ подписан</b> на вас (тест на холодной аудитории).\n"
        "• <b>Trial Авто (SS_PERFORMANCE):</b> если зрители досматривают и пересылают — Instagram сам выводит ролик в ваш профиль.\n"
        "• <b>Trial Ручной (MANUAL):</b> вы сами решаете в приложении, какие тесты перенести в ленту.\n"
        "• <i>Если на аккаунте ещё нет Trial (мало подписчиков/ограничение Meta) — бот не упадёт, а автоматически выложит обычный Reel.</i>\n\n"
        "<b>2. ✨ Уникализация (включена по умолчанию):</b>\n"
        "• Каждый рендер чуть меняет скорость (±1.5%), делает микро-зум и легкую цветокоррекцию кружка, берёт случайный кусок фона и чистит все скрытые теги файла.\n"
        "• <b>🪞 Зеркало кружка:</b> опция по желанию — переворачивает только кружок, текст верхнего баннера не портится.\n\n"
        "<b>3. ✍️ Подписи и хештеги (как работает алгоритм в 2026):</b>\n"
        "• Длинные списки из 20–30 хештегов больше не работают — Instagram ограничивает их до 5 и считывает <b>смысловые ключевые слова</b>.\n"
        "• Наш Gemini AI слушает речь в кружке и пишет: 1–2 строки с точными ключами по теме + вопрос/призыв отправить другу в ЛС + 3–4 точных хештега."
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🌐 Перейти к настройке площадок", callback_data="menu_platforms")],
        [
            InlineKeyboardButton(text="📖 Общий гайд", callback_data="open_guide"),
            InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status"),
        ],
    ])
    return text, kb


# --- Handlers: Start & Help ---

@dp.message(Command("start"))
@dp.message(Command("help"))
@dp.message(F.text == "❓ Меню команд")
async def cmd_start_help(message: types.Message):
    if not message.from_user:
        return
    if not _is_tg_admin(message.from_user):
        await message.answer("⛔ Доступ запрещён.")
        return
    _clear_waiting_inputs(message.from_user.id)
    user_uniquifier_mode.pop(message.from_user.id, None)
    await message.answer(HELP_TEXT, reply_markup=get_main_reply_keyboard(), parse_mode="HTML")
    start_kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📊 Открыть Статус", callback_data="refresh_status"),
            InlineKeyboardButton(text="🌐 Площадки (IG/VK/YT)", callback_data="menu_platforms"),
        ],
        [
            InlineKeyboardButton(text="⚙️ Настройки и Автопилот", callback_data="open_settings"),
            InlineKeyboardButton(text="🧬 Уникализатор", callback_data="open_uniquifier"),
        ],
        [
            InlineKeyboardButton(text="📖 Подробный гайд", callback_data="open_guide"),
            InlineKeyboardButton(text="🧪 Как увеличить просмотры", callback_data="open_growth_guide"),
        ],
    ])
    await message.answer("🚀 <b>Быстрый переход:</b>", reply_markup=start_kb, parse_mode="HTML")


@dp.callback_query(F.data == "open_guide")
async def cb_open_guide(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    text, kb = get_guide_view()
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data == "open_growth_guide")
async def cb_open_growth_guide(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    text, kb = get_growth_guide_view()
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data == "toggle_ai_reviewer")
async def cb_toggle_ai_reviewer(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        cfg = load_config()
        ai_cfg = cfg.get("ai_reviewer")
        if not isinstance(ai_cfg, dict):
            ai_cfg = {}
            cfg["ai_reviewer"] = ai_cfg
        new_val = not bool(ai_cfg.get("enabled", False))
        ai_cfg["enabled"] = new_val
        save_config(cfg)
        await callback.answer(f"AI SEO-описания: {'ВКЛ ✅' if new_val else 'ВЫКЛ ⏸️'}")
        answered = True
        text, kb = get_settings_view(cfg)
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error toggling ai_reviewer: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.message(Command("settings"))
@dp.message(F.text == "⚙️ Управление")
@dp.callback_query(F.data == "open_settings")
async def cmd_settings(target: types.Message | types.CallbackQuery):
    if not _is_tg_admin(target.from_user):
        return
    _clear_waiting_inputs(target.from_user.id)
    text, kb = get_settings_view()
    if isinstance(target, types.CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await target.message.answer(text, reply_markup=kb, parse_mode="HTML")
        await target.answer()
    else:
        await target.answer(text, reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data == "toggle_distribution_mode")
async def cb_toggle_distribution_mode(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        cfg = load_config()
        cur = get_distribution_mode(cfg)
        new_mode = "crosspost_platforms" if cur == "round_robin" else "round_robin"
        cfg["distribution_mode"] = new_mode
        if not isinstance(cfg.get("telegram"), dict):
            cfg["telegram"] = {}
        cfg["telegram"]["distribution_mode"] = new_mode
        save_config(cfg)
        label = "Кросспост (IG + VK + YT)" if new_mode == "crosspost_platforms" else "По очереди (1 ролик -> 1 аккаунт)"
        await callback.answer(f"Режим: {label}")
        answered = True
        text, kb = get_settings_view(cfg)
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error toggling distribution mode: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


def _build_autopilot_toggle_feedback(enabled: bool, cfg: Dict[str, Any]) -> Tuple[str, Optional[InlineKeyboardMarkup]]:
    """Builds transparent explanation + queue transition buttons after toggling autopilot."""
    with get_db_connection() as conn:
        rows = conn.execute("SELECT status, count(*) as cnt FROM videos GROUP BY status").fetchall()
        counts = {r["status"]: r["cnt"] for r in rows}

    proc_cnt = counts.get("NEW", 0) + counts.get("PROCESSING", 0)
    review_cnt = counts.get("NEEDS_REVIEW", 0)
    approved_cnt = counts.get("APPROVED", 0)
    collect_enabled = bool(cfg.get("telegram", {}).get("channel_collection_enabled", False))
    channels = get_telegram_channels(cfg)
    buttons: List[List[InlineKeyboardButton]] = []

    if enabled:
        ch_hint = (
            f"Автосбор каналов (<code>{len(channels)} шт.</code>) активирован — ищу и загружаю новые кружки."
            if channels
            else "Добавьте каналы командой <code>/add_channel &lt;имя&gt;</code>, чтобы они собирались сами."
        )
        text = (
            f"⚡ <b>Автопилот ВКЛЮЧЁН!</b>\n\n"
            f"• Все новые и рендерящиеся сейчас ролики (<code>{proc_cnt} шт.</code>) после рендера сразу встанут в график публикации.\n"
            f"• {ch_hint}\n"
        )
        if review_cnt > 0:
            text += f"\n📋 На ручной проверке сейчас лежат <b>{review_cnt} шт.</b> — можете отправить их в очередь одной кнопкой:"
            buttons.append([InlineKeyboardButton(text=f"✅ Одобрить все ожидающие ({review_cnt})", callback_data="approve_all_pending")])
    else:
        col_line = "✅ ВКЛ (собранные ролики будут ждать вашей проверки)" if collect_enabled else "⏸️ ВЫКЛ"
        text = (
            f"🛡️ <b>Автопилот ВЫКЛЮЧЕН! Включена ручная проверка.</b>\n\n"
            f"• <b>Новые и рендерящиеся сейчас ({proc_cnt} шт.):</b> после рендера придут сюда в Telegram (с видеофайлом и кнопками) и <b>не</b> выйдут без вашего одобрения.\n"
            f"• <b>Уже в очереди ({approved_cnt} шт.):</b> остаются в графике и продолжат выходить по расписанию, если не перенести их на проверку.\n"
            f"• <b>Автосбор из каналов:</b> {col_line}."
        )
        if approved_cnt > 0:
            buttons.append([
                InlineKeyboardButton(
                    text=f"📋 Перенести всю очередь ({approved_cnt}) на проверку",
                    callback_data="demote_approved_to_review",
                )
            ])
            buttons.append([InlineKeyboardButton(text="📅 Посмотреть очередь", callback_data="view_approved_queue")])
        if collect_enabled:
            buttons.append([InlineKeyboardButton(text="⏸️ Отключить автосбор каналов", callback_data="toggle_channel_collect")])

    kb = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
    return text, kb


def _apply_autopilot_toggle(enabled: bool) -> Dict[str, Any]:
    """Updates autopilot flags in config, enables channel auto-collection when activated, and triggers immediate fetch."""
    cfg = load_config()
    tg_cfg = cfg.setdefault("telegram", {})
    tg_cfg["autopilot"] = bool(enabled)
    cfg["autopilot"] = bool(enabled)
    if enabled:
        tg_cfg["channel_collection_enabled"] = True
        tg_cfg["channel_collection_manual_off"] = False
    save_config(cfg)
    if enabled:
        try:
            from modules.collector import collect_from_all_channels
            loop = asyncio.get_running_loop()
            loop.create_task(asyncio.to_thread(collect_from_all_channels))
        except Exception as e:
            logger.debug(f"Deferred immediate collect after autopilot ON: {e}")
    return cfg


@dp.callback_query(F.data == "toggle_autopilot_quick")
async def cb_toggle_autopilot_quick(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        cfg = load_config()
        current = (cfg.get("telegram") or {}).get("autopilot", False) or cfg.get("autopilot", False)
        new_val = not current
        cfg = _apply_autopilot_toggle(new_val)
        await callback.answer(
            "Автопилот и автосбор: ВКЛ ✅" if new_val else "Автопилот: ВЫКЛ 🛡️"
        )
        answered = True
        text, kb = get_settings_view(cfg)
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
        fb_text, fb_kb = _build_autopilot_toggle_feedback(new_val, cfg)
        await callback.message.answer(fb_text, reply_markup=fb_kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error toggling autopilot quick: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data == "refresh_status")
async def cb_refresh_status(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    try:
        msg, kb = get_status_view()
        try:
            await callback.message.edit_text(msg, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(msg, reply_markup=kb, parse_mode="HTML")
        await callback.answer()
    except Exception as e:
        logger.error(f"Error in refresh_status: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data == "noop")
async def cb_noop(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    await callback.answer()


# --- Handlers: Status & Reviews ---

@dp.message(Command("status"))
@dp.message(F.text == "📊 Статус")
async def cmd_status(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    try:
        msg, kb = get_status_view()
        await message.answer(msg, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in /status command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка получения статуса: {html.escape(str(e))}", parse_mode="HTML")


@dp.message(Command("report"))
@dp.message(Command("today"))
@dp.message(F.text == "📊 Отчёт дня")
async def cmd_report(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    try:
        report_text = get_daily_summary_text()
        await message.answer(report_text, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in /report command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка формирования отчёта: {html.escape(str(e))}", parse_mode="HTML")


@dp.callback_query(F.data == "view_report")
async def cb_view_report(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    try:
        report_text = get_daily_summary_text()
        await callback.message.answer(report_text, parse_mode="HTML")
        await callback.answer()
    except Exception as e:
        logger.error(f"Error in view_report callback: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.message(Command("reviews"))
@dp.message(Command("pending"))
@dp.message(F.text == "📋 На проверке")
@dp.message(F.text == "🎬 На проверке")
async def cmd_reviews(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    try:
        await show_needs_review_list(message)
    except Exception as e:
        logger.error(f"Error in /reviews command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка: {html.escape(str(e))}", parse_mode="HTML")


@dp.callback_query(F.data == "view_reviews")
async def cb_view_reviews(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    try:
        await show_needs_review_list(callback)
    except Exception as e:
        logger.error(f"Error in cb_view_reviews: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data == "approve_all_pending")
async def cb_approve_all_pending(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        cfg = load_config()
        with get_db_connection() as conn:
            rows = conn.execute(
                "SELECT id, account_name, caption FROM videos WHERE status = 'NEEDS_REVIEW' ORDER BY id ASC"
            ).fetchall()

        if not rows:
            await callback.answer("На проверке нет роликов!")
            return

        await callback.answer(f"Планирую {len(rows)} роликов...")
        answered = True
        from modules.collector import pick_next_account

        approved_items = []
        for r in rows:
            v = dict(r)
            vid_id = v["id"]
            acc = v.get("account_name") or pick_next_account(cfg)
            sched_time = schedule_video_time(acc, cfg)
            update_video(vid_id, status="APPROVED", scheduled_at=sched_time)
            human_t = format_scheduled_time_human(sched_time)
            approved_items.append((vid_id, acc, human_t))

        msg = f"✅ <b>Все ролики ({len(approved_items)} шт.) одобрены и поставлены в очередь!</b>\n\n"
        msg += "📅 <b>Полный график выхода (МСК):</b>\n"
        app_truncated = False
        for vid_id, acc, human_t in approved_items:
            badge = get_platform_badge(get_account_platform(acc, cfg))
            line = f"• <b>#{vid_id}</b> [{badge} <code>{html.escape(str(acc))}</code>] ⏰ <b>{human_t}</b>\n"
            if len(msg) + len(line) > 3750:
                app_truncated = True
                break
            msg += line

        if app_truncated:
            msg += "\n<i>... и остальные ролики (см. раздел «📋 Очередь»)</i>"
        msg += "\n💡 <i>Ролики распределены по дням с учётом суточных лимитов площадок.</i>"
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📋 Посмотреть очередь", callback_data="view_approved_queue")],
                [InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status")],
            ]
        )
        await callback.message.answer(msg, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in approve_all_pending: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))
        elif callback.message:
            await callback.message.answer(f"⚠️ Ошибка при одобрении: <code>{html.escape(str(e)[:250])}</code>", parse_mode="HTML")


@dp.callback_query(F.data == "reject_all_pending")
async def cb_reject_all_pending(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    try:
        cnt = reject_all_pending()
        await callback.message.answer(f"🗑️ <b>Очищено!</b> Все ролики на проверке ({cnt} шт.) отклонены.", parse_mode="HTML")
        await callback.answer(f"Отклонено {cnt} роликов")
    except Exception as e:
        logger.error(f"Error in reject_all_pending: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.message(Command("queue"))
@dp.message(F.text == "📋 Очередь")
@dp.message(F.text == "📅 Очередь")
@dp.callback_query(F.data == "view_approved_queue")
async def cmd_queue(target: types.Message | types.CallbackQuery):
    if not _is_tg_admin(target.from_user):
        return
    _clear_waiting_inputs(target.from_user.id)
    await show_approved_queue_list(target)


@dp.callback_query(F.data.startswith("queue_plat_"))
async def cb_queue_platform(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    _clear_waiting_inputs(callback.from_user.id)
    plat = callback.data.removeprefix("queue_plat_")
    await show_approved_queue_list(callback, platform_filter=plat, edit_in_place=True)


@dp.callback_query(F.data.startswith("queue_acc_"))
async def cb_queue_account(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    _clear_waiting_inputs(callback.from_user.id)
    acc = callback.data.removeprefix("queue_acc_")
    await show_approved_queue_list(callback, account_filter=acc, edit_in_place=True)


@dp.callback_query(F.data == "enable_crosspost_mode")
async def cb_enable_crosspost_mode(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        cfg = load_config()
        if not isinstance(cfg, dict):
            cfg = {}
        cfg["distribution_mode"] = "crosspost_platforms"
        if not isinstance(cfg.get("telegram"), dict):
            cfg["telegram"] = {}
        cfg["telegram"]["distribution_mode"] = "crosspost_platforms"
        save_config(cfg)
        await callback.answer("🌐 Кросспост (IG + VK + YT) включён!")
        answered = True
        st_text, st_kb = get_status_view(cfg)
        try:
            await callback.message.edit_text(st_text, reply_markup=st_kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(st_text, reply_markup=st_kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error enabling crosspost mode: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data.startswith("clone_acc_"))
async def cb_clone_account_videos(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        payload = callback.data.removeprefix("clone_acc_")
        if "|" in payload:
            src_acc, tgt_acc = payload.split("|", 1)
        elif "__" in payload:
            src_acc, tgt_acc = payload.split("__", 1)
        else:
            await callback.answer("Некорректный формат запроса")
            return
        cfg = load_config()
        res = clone_ready_videos_to_account(src_acc, tgt_acc, cfg=cfg, limit=10)
        cloned_cnt = int(res.get("cloned", 0))
        if cloned_cnt > 0:
            await callback.answer(f"✅ Перелито {cloned_cnt} рол. в {tgt_acc}!")
            answered = True
            await show_approved_queue_list(callback, account_filter=tgt_acc, edit_in_place=True, answer_callback=False)
        else:
            await callback.answer("Нет новых готовых роликов для переноса (уже есть или файлы удалены).")
            answered = True
    except Exception as e:
        logger.error(f"Error cloning videos: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data.startswith("ask_clr_"))
async def cb_ask_clear_queue(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    raw = callback.data
    if raw.startswith("ask_clr_acc_"):
        acc = raw.removeprefix("ask_clr_acc_")
        scope_lbl = f"профиля <code>{html.escape(acc)}</code>"
        do_cb = f"do_clr_acc_{acc}"
        cancel_cb = f"queue_acc_{acc}" if _cb_fits(f"queue_acc_{acc}") else "view_approved_queue"
    elif raw.startswith("ask_clr_plat_"):
        plat = raw.removeprefix("ask_clr_plat_")
        plat_ru = {"instagram": "📸 Instagram", "youtube": "▶️ YouTube", "vk": "💙 VK"}.get(plat, html.escape(plat))
        scope_lbl = f"площадки <b>{plat_ru}</b>"
        do_cb = f"do_clr_plat_{plat}"
        cancel_cb = f"queue_plat_{plat}"
    else:
        scope_lbl = "<b>ВСЕХ площадок</b>"
        do_cb = "do_clr_all"
        cancel_cb = "view_approved_queue"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            _btn("✅ Да, очистить", do_cb, style="danger"),
            _btn("❌ Отмена", cancel_cb),
        ]
    ])
    msg = (
        f"🗑️ <b>Подтвердите очистку очереди {scope_lbl}</b>\n\n"
        f"Все неопубликованные ролики (новые, на проверке и в расписании) для этого направления будут отменены, "
        f"а неиспользуемые файлы на диске удалятся.\n"
        f"<i>Уже опубликованные ролики и статистика не пострадают.</i>"
    )
    if callback.message:
        try:
            await callback.message.edit_text(msg, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(msg, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data.startswith("do_clr_"))
async def cb_do_clear_queue(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        raw = callback.data
        cfg = load_config()
        if raw.startswith("do_clr_acc_"):
            acc = raw.removeprefix("do_clr_acc_")
            res = purge_queue_scope(account_name=acc, cfg=cfg)
            label = f"профиля {acc}"
        elif raw.startswith("do_clr_plat_"):
            plat = raw.removeprefix("do_clr_plat_")
            res = purge_queue_scope(platform=plat, cfg=cfg)
            label = f"площадки {plat}"
        else:
            res = purge_queue_scope(cfg=cfg)
            label = "всех площадок"

        cleared = res.get("cleared", 0)
        files_rm = res.get("files_removed", 0)
        await callback.answer(f"🗑️ Очищено {cleared} рол. ({files_rm} файлов)")
        answered = True
        st_text, st_kb = get_status_view(cfg)
        try:
            await callback.message.edit_text(st_text, reply_markup=st_kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(st_text, reply_markup=st_kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error clearing queue scope: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.message(Command("publish_now"))
async def cmd_publish_now(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    parts = (message.text or "").strip().split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("⚠️ Использование: <code>/publish_now &lt;ID видео&gt;</code>\n(например: <code>/publish_now 15</code>)", parse_mode="HTML")
        return
    vid_id = int(parts[1])
    vid = get_video_by_id(vid_id)
    if not vid:
        await message.answer(f"❌ Видео #{vid_id} не найдено.")
        return

    now_past = (datetime.datetime.now(timezone.utc) - datetime.timedelta(seconds=5)).isoformat()
    if not prepare_video_for_immediate_publish(vid_id, now_past):
        cur_status = vid.get("status")
        await message.answer(
            f"⚠️ Видео #{vid_id} нельзя запустить сейчас — текущий статус: <code>{html.escape(str(cur_status))}</code>\n"
            f"(для немедленного постинга доступны только готовые ролики в статусе <code>NEEDS_REVIEW</code> или <code>APPROVED</code>).",
            parse_mode="HTML",
        )
        return

    cfg = load_config()
    acc_name = vid.get("account_name") or "acc1"
    plat_badge = get_platform_badge(get_account_platform(acc_name, cfg))
    await message.answer(
        f"🚀 <b>Видео #{vid_id} ({plat_badge} <code>{html.escape(acc_name)}</code>) запущено на немедленную публикацию!</b>\n"
        f"Идёт отправка на площадку. Ожидайте уведомление о результате.",
        parse_mode="HTML"
    )
    updated_vid = get_video_by_id(vid_id)
    if updated_vid:
        asyncio.create_task(_launch_immediate_publish(message.bot, vid_id, updated_vid, cfg, message.chat.id))


@dp.callback_query(F.data == "toggle_channel_collect")
async def cb_toggle_channel_collect(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        cfg = load_config()
        if not isinstance(cfg, dict):
            cfg = {}
        if not isinstance(cfg.get("telegram"), dict):
            cfg["telegram"] = {}
        tg_cfg = cfg["telegram"]
        cur = bool(tg_cfg.get("channel_collection_enabled", False))
        new_val = not cur
        tg_cfg["channel_collection_enabled"] = new_val
        tg_cfg["channel_collection_manual_off"] = not new_val
        save_config(cfg, get_config_path())
        try:
            save_config(cfg, PROJECT_ROOT / "config.yaml")
        except Exception:
            pass

        if new_val:
            try:
                from modules.collector import collect_from_all_channels
                asyncio.create_task(asyncio.to_thread(collect_from_all_channels))
            except Exception:
                pass

        state_msg = "включён" if new_val else "приостановлен"
        await callback.answer(f"Автосбор {state_msg}")
        answered = True
        msg, kb = get_channels_view(cfg)
        try:
            await callback.message.edit_text(msg, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest as te:
            if "message is not modified" not in str(te).lower():
                await callback.message.answer(msg, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in cb_toggle_channel_collect: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.message(Command("clear_history"))
@dp.message(Command("reset_stats"))
async def cmd_clear_history(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    try:
        res = clear_history()
        text = (
            "🧹 <b>История тестов успешно очищена!</b>\n\n"
            f"• Отклонённые (REJECTED): <b>{res.get('REJECTED', 0)}</b> удалено\n"
            f"• С ошибками (FAILED): <b>{res.get('FAILED', 0)}</b> удалено\n"
            f"• Опубликованные (POSTED): <b>{res.get('POSTED', 0)}</b> удалено\n\n"
            "✨ База данных чиста. Статистика сброшена!"
        )
        await message.answer(text, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in clear_history: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка очистки: {html.escape(str(e))}", parse_mode="HTML")


@dp.callback_query(F.data == "clear_history")
async def cb_clear_history(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        res = clear_history()
        text = (
            "🧹 <b>История тестов очищена!</b>\n\n"
            f"• Отклонённых: {res.get('REJECTED', 0)}\n"
            f"• С ошибками: {res.get('FAILED', 0)}\n"
            f"• Опубликованных: {res.get('POSTED', 0)}\n\n"
            "Статистика сброшена."
        )
        await callback.message.answer(text, parse_mode="HTML")
        await callback.answer("История тестов очищена")
        answered = True
        msg, kb = get_status_view()
        await callback.message.answer(msg, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in cb_clear_history: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data == "menu_disk")
async def cb_menu_disk(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    try:
        text, kb = get_disk_view()
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
        await callback.answer()
    except Exception as e:
        logger.error(f"Error in cb_menu_disk: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data == "clean_disk_garbage")
async def cb_clean_disk_garbage(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        from modules.config import cleanup_volume_storage
        cleanup_volume_storage(force=True)
        res = clear_history()
        await callback.answer("🧹 Мусор и история очищены!")
        answered = True
        text, kb = get_disk_view()
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in cb_clean_disk_garbage: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data == "clean_disk_all_queue")
async def cb_clean_disk_all_queue(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        from modules.config import cleanup_volume_storage
        count = 0
        with DB_WRITE_LOCK:
            with get_db_connection() as conn:
                rows = conn.execute(
                    "SELECT id, rendered_path, raw_path FROM videos WHERE status IN ('NEEDS_REVIEW', 'APPROVED', 'NEW')"
                ).fetchall()
                for r in rows:
                    if r["rendered_path"]:
                        try:
                            p = resolve_project_path(r["rendered_path"])
                            if p and p.exists():
                                p.unlink(missing_ok=True)
                            if p:
                                thumb = p.with_suffix(".thumb.jpg")
                                if thumb.exists():
                                    thumb.unlink(missing_ok=True)
                        except Exception:
                            pass
                    if r["raw_path"]:
                        try:
                            p_raw = resolve_project_path(r["raw_path"])
                            if p_raw and p_raw.exists():
                                p_raw.unlink(missing_ok=True)
                        except Exception:
                            pass
                conn.execute(
                    "UPDATE videos SET status = 'REJECTED' WHERE status IN ('NEEDS_REVIEW', 'APPROVED', 'NEW')"
                )
                conn.commit()
                count = len(rows)

        cleanup_volume_storage(force=True)
        clear_history()
        await callback.answer(f"🗑️ Очередь ({count} шт.) очищена!")
        answered = True
        text, kb = get_disk_view()
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in cb_clean_disk_all_queue: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.message(Command("errors"))
@dp.callback_query(F.data == "view_failed_errors")
async def cmd_view_errors(target: types.Message | types.CallbackQuery):
    if not _is_tg_admin(target.from_user):
        return
    if isinstance(target, types.Message):
        _clear_waiting_inputs(target.from_user.id)
    try:
        with get_db_connection() as conn:
            rows = conn.execute(
                "SELECT id, source_key, account_name, error_msg, updated_at FROM videos WHERE status = 'FAILED' ORDER BY id DESC LIMIT 10"
            ).fetchall()

        if not rows:
            text = "✅ <b>Ошибок нет!</b>\nВ базе нет видео со статусом FAILED."
            kb = InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status")]]
            )
        else:
            text = f"⚠️ <b>Последние ошибки (FAILED, {len(rows)} шт.):</b>\n\n"
            for r in rows:
                v = dict(r)
                vid_id = v.get("id")
                acc = v.get("account_name") or "acc1"
                err = v.get("error_msg") or "Неизвестная ошибка"
                line = f"• <b>#{vid_id}</b> [<code>{html.escape(str(acc))}</code>]:\n  <code>{html.escape(str(err)[:150])}</code>\n\n"
                if len(text) + len(line) > 3700:
                    text += "<i>... часть ошибок скрыта из-за лимита длины сообщения.</i>\n\n"
                    break
                text += line
            text += "💡 <i>Чтобы очистить историю и сбросить счетчик ошибок, нажмите кнопку ниже.</i>"
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="🧹 Сбросить историю тестов", callback_data="clear_history"),
                        InlineKeyboardButton(text="🔄 Обновить", callback_data="view_failed_errors"),
                    ],
                    [
                        InlineKeyboardButton(text="📊 Назад к статусу", callback_data="refresh_status"),
                    ],
                ]
            )

        if isinstance(target, types.CallbackQuery):
            await target.message.answer(text, reply_markup=kb, parse_mode="HTML")
            await target.answer()
        else:
            await target.answer(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in cmd_view_errors: {e}", exc_info=True)
        if isinstance(target, types.CallbackQuery):
            await target.answer(_safe_cb_err(e))
        else:
            await target.answer(f"⚠️ Ошибка: {html.escape(str(e)[:250])}", parse_mode="HTML")


# --- Handlers: Posts Per Day ---

@dp.message(Command("posts"))
@dp.message(F.text == "⚙️ Постов в день")
async def cmd_posts_menu(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    await show_posts_menu(message)


@dp.callback_query(F.data == "menu_posts")
async def cb_menu_posts(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    await show_posts_menu(callback)


@dp.callback_query(F.data.startswith("ppd_"))
async def cb_set_ppd(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        payload = callback.data[4:]
        acc, val_str = payload.rsplit("_", 1)
        new_val = int(val_str)
        cfg = load_config()
        if not isinstance(cfg.get("accounts"), dict):
            cfg["accounts"] = {}
        if not isinstance(cfg["accounts"].get(acc), dict):
            cfg["accounts"][acc] = {}
        cfg["accounts"][acc]["posts_per_day"] = new_val
        save_config(cfg)
        await callback.answer(f"{acc}: {new_val} постов в день")
        answered = True
        await show_posts_menu(callback, answer_callback=False)
    except Exception as e:
        logger.error(f"Error setting ppd: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.message(Command("set_posts"))
async def cmd_set_posts(message: types.Message):
    """Sets posts per day via command: /set_posts <acc> <count>"""
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    parts = (message.text or "").strip().split()
    if len(parts) < 3 or not parts[2].isdigit():
        await message.reply(
            "Использование: <code>/set_posts &lt;acc&gt; &lt;кол-во&gt;</code>\n"
            "Пример: <code>/set_posts acc1 5</code>",
            parse_mode="HTML",
        )
        return
    acc = parts[1]
    val = int(parts[2])
    cfg = load_config()
    accs = (cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}
    if acc not in accs or not isinstance(accs.get(acc), dict):
        await message.reply(f"⚠️ Профиль <code>{html.escape(acc)}</code> не найден в config.yaml", parse_mode="HTML")
        return
    accs[acc]["posts_per_day"] = val
    save_config(cfg)
    await message.reply(f"✅ Для профиля <code>{html.escape(acc)}</code> установлен лимит: <b>{val}</b> постов в день.", parse_mode="HTML")


# --- Handlers: Base Caption (Default Caption) ---

@dp.message(Command("base_caption"))
@dp.message(F.text == "✏️ Базовое описание")
async def cmd_base_caption_menu(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    await show_base_caption_menu(message)


@dp.callback_query(F.data == "menu_base_caption")
async def cb_menu_base_caption(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    await show_base_caption_menu(callback)


@dp.callback_query(F.data.startswith("set_base_cap_"))
async def cb_set_base_cap_prompt(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    acc = callback.data.removeprefix("set_base_cap_")
    _clear_waiting_inputs(callback.from_user.id)
    user_waiting_base_caption[callback.from_user.id] = acc
    cancel_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_base_cap")]]
    )
    await callback.message.reply(
        f"✍️ <b>Введите базовое описание для профиля <code>{html.escape(acc)}</code>:</b>\n\n"
        f"Отправьте текст описания следующим сообщением (или нажмите Отмена):",
        reply_markup=cancel_kb,
        parse_mode="HTML",
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("clear_base_cap_"))
async def cb_clear_base_cap(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    acc = callback.data.removeprefix("clear_base_cap_")
    cfg = load_config()
    if acc in cfg.get("accounts", {}):
        cfg["accounts"][acc]["default_caption"] = ""
        save_config(cfg)
    await callback.message.answer(f"🗑️ Базовое описание для <code>{html.escape(acc)}</code> очищено.", parse_mode="HTML")
    await callback.answer("Очищено")


@dp.callback_query(F.data == "cancel_base_cap")
async def cb_cancel_base_cap(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    user_waiting_base_caption.pop(callback.from_user.id, None)
    try:
        await callback.message.edit_text("❌ Изменение базового описания отменено.")
    except Exception:
        pass
    await callback.answer("Отменено")


@dp.message(Command("set_default_caption"))
async def cmd_set_default_caption(message: types.Message):
    """Sets default caption via command: /set_default_caption <acc> <text>"""
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    parts = (message.text or "").strip().split(maxsplit=2)
    if len(parts) < 3:
        await message.reply(
            "Использование: <code>/set_default_caption &lt;acc&gt; &lt;Текст описания&gt;</code>\n"
            "Пример: <code>/set_default_caption acc1 Подписывайтесь на наш канал! 🔥</code>",
            parse_mode="HTML",
        )
        return
    acc = parts[1]
    cap = parts[2].strip()
    cfg = load_config()
    accs = (cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}
    if acc not in accs or not isinstance(accs.get(acc), dict):
        await message.reply(f"⚠️ Профиль <code>{html.escape(acc)}</code> не найден в config.yaml", parse_mode="HTML")
        return
    accs[acc]["default_caption"] = cap
    save_config(cfg)
    await message.reply(
        f"✅ Базовое описание для профиля <b>{html.escape(acc)}</b> обновлено:\n\n<i>{_fit_tg_html_escaped(cap, 3500)}</i>",
        parse_mode="HTML",
    )


# --- Handlers: Autopilot ---

@dp.message(F.text == "⚡ Автопилот")
async def cmd_autopilot_button(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    await show_autopilot_menu(message)


@dp.callback_query(F.data == "menu_autopilot")
async def cb_menu_autopilot(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    await show_autopilot_menu(callback)


@dp.callback_query(F.data == "set_autopilot_on")
async def cb_set_autopilot_on(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    cfg = _apply_autopilot_toggle(True)
    fb_text, fb_kb = _build_autopilot_toggle_feedback(True, cfg)
    await callback.message.answer(fb_text, reply_markup=fb_kb, parse_mode="HTML")
    await callback.answer("Автопилот включён")


@dp.callback_query(F.data == "set_autopilot_off")
async def cb_set_autopilot_off(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    cfg = _apply_autopilot_toggle(False)
    fb_text, fb_kb = _build_autopilot_toggle_feedback(False, cfg)
    await callback.message.answer(fb_text, reply_markup=fb_kb, parse_mode="HTML")
    await callback.answer("Автопилот выключен")


@dp.callback_query(F.data == "demote_approved_to_review")
async def cb_demote_approved_to_review(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    try:
        cnt = demote_approved_to_review()
        if cnt > 0:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=f"📋 Открыть «На проверке» ({cnt})", callback_data="view_reviews")],
                [InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status")],
            ])
            await callback.message.answer(
                f"📋 <b>Перенесено на ручную проверку: {cnt} шт.</b>\n"
                f"Автопубликация для них остановлена — теперь вы сами решите, что выложить, а что отменить.",
                reply_markup=kb,
                parse_mode="HTML",
            )
            await callback.answer(f"Перенесено {cnt} роликов")
        else:
            await callback.answer("В очереди APPROVED сейчас нет роликов.")
    except Exception as e:
        logger.error(f"Error in demote_approved_to_review: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.message(Command("autopilot"))
async def cmd_autopilot(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    parts = (message.text or "").strip().split()
    if len(parts) < 2 or parts[1].lower() not in ("on", "off"):
        await show_autopilot_menu(message)
        return

    val = parts[1].lower() == "on"
    cfg = _apply_autopilot_toggle(val)
    fb_text, fb_kb = _build_autopilot_toggle_feedback(val, cfg)
    await message.answer(fb_text, reply_markup=fb_kb, parse_mode="HTML")


# --- Handlers: Pause / Resume ---

@dp.message(F.text == "⏸️ Пауза / Пуск")
@dp.callback_query(F.data.in_({"menu_pause", "menu_pause_resume"}))
async def cmd_pause_menu_btn(target: types.Message | types.CallbackQuery):
    if not _is_tg_admin(target.from_user):
        return
    _clear_waiting_inputs(target.from_user.id)
    await show_pause_menu(target)


@dp.callback_query(F.data.startswith("pause_acc_"))
async def cb_pause_acc(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    acc = callback.data.removeprefix("pause_acc_")
    init_account(acc)
    set_account_paused(acc, True, reason="Ручная пауза из бота")
    await callback.answer(f"{acc} на паузе")
    await show_pause_menu(callback, answer_callback=False)


@dp.callback_query(F.data.startswith("resume_acc_"))
async def cb_resume_acc(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    acc = callback.data.removeprefix("resume_acc_")
    init_account(acc)
    set_account_paused(acc, False)

    from modules.publisher import reschedule_overdue_videos
    cfg = load_config()
    rescheduled = reschedule_overdue_videos(acc, cfg)
    if rescheduled:
        await callback.message.answer(
            f"▶️ <b>Аккаунт <code>{html.escape(acc)}</code> возобновлён!</b>\n\n"
            f"⏰ <b>Перенесено просроченных роликов:</b> {len(rescheduled)} шт.\n"
            f"Ближайший запланирован на: <code>{html.escape(str(rescheduled[0]['human_time']))}</code>",
            parse_mode="HTML",
        )
    await callback.answer(f"{acc} возобновлён")
    await show_pause_menu(callback, answer_callback=False)


@dp.message(Command("pause"))
async def cmd_pause(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await show_pause_menu(message)
        return
    acc = parts[1]
    init_account(acc)
    set_account_paused(acc, True, reason="Ручная пауза из бота")
    await message.answer(f"⏸️ Аккаунт <code>{html.escape(acc)}</code> поставлен на паузу.", parse_mode="HTML")


@dp.message(Command("resume"))
async def cmd_resume(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await show_pause_menu(message)
        return
    acc = parts[1]
    init_account(acc)
    set_account_paused(acc, False)

    from modules.publisher import reschedule_overdue_videos
    cfg = load_config()
    rescheduled = reschedule_overdue_videos(acc, cfg)
    if rescheduled:
        await message.answer(
            f"▶️ <b>Аккаунт <code>{html.escape(acc)}</code> возобновлён!</b>\n\n"
            f"⏰ <b>Перенесено просроченных роликов:</b> {len(rescheduled)} шт.\n"
            f"Ближайший запланирован на: <code>{html.escape(str(rescheduled[0]['human_time']))}</code>",
            parse_mode="HTML",
        )
    else:
        await message.answer(f"▶️ Аккаунт <code>{html.escape(acc)}</code> возобновлён.", parse_mode="HTML")


# --- Handlers: Channels Management ---

@dp.message(Command("channels"))
@dp.message(F.text == "📢 Каналы")
async def cmd_channels(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    try:
        text, kb = get_channels_view()
        await message.answer(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in /channels command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка: {html.escape(str(e)[:250])}", parse_mode="HTML")


@dp.callback_query(F.data == "menu_channels")
async def cb_menu_channels(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    try:
        text, kb = get_channels_view()
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        await callback.answer()
    except Exception:
        text, kb = get_channels_view()
        await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
        await callback.answer()


@dp.message(Command("platforms"))
@dp.message(F.text == "🌐 Площадки")
async def cmd_platforms(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    text, kb = get_platforms_view()
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "menu_platforms")
async def cb_menu_platforms(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    try:
        text, kb = get_platforms_view()
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
        await callback.answer()
    except Exception as e:
        logger.error(f"Error in cb_menu_platforms: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data.in_({"add_plat_vk", "add_plat_youtube", "add_plat_instagram"}))
async def cb_add_platform_account(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    try:
        plat = callback.data.split("_")[-1]
        prefix = "vk" if plat == "vk" else ("yt" if plat == "youtube" else "acc")
        cfg = load_config()
        accs = cfg.setdefault("accounts", {})
        idx = 1 if plat in ("vk", "youtube") else max(1, len(accs) + 1)
        new_name = f"{prefix}{idx}"
        while new_name in accs:
            idx += 1
            new_name = f"{prefix}{idx}"

        new_acc: Dict[str, Any] = {
            "name": new_name,
            "platform": plat,
            "posts_per_day": 3,
            "active_hours": "09:00-23:00",
            "jitter_minutes": 25,
            "bg_dir": f"assets/backgrounds/{new_name}",
        }
        if plat == "vk":
            new_acc["vk_upload_mode"] = "video"
        elif plat == "youtube":
            new_acc["yt_privacy"] = "public"

        accs[new_name] = new_acc
        save_config(cfg)
        try:
            root_cfg = PROJECT_ROOT / "config.yaml"
            if root_cfg.exists():
                rdata = load_config(root_cfg)
                if not isinstance(rdata, dict):
                    rdata = {}
                if not isinstance(rdata.get("accounts"), dict):
                    rdata["accounts"] = {}
                rdata["accounts"][new_name] = new_acc
                save_config(rdata, root_cfg)
        except Exception:
            pass
        init_account(new_name)

        uid = callback.from_user.id
        pub_url = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
        if not pub_url:
            dom = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
            if dom:
                pub_url = dom if dom.startswith("http") else f"https://{dom}"

        if plat == "vk":
            user_waiting_channel.pop(uid, None)
            user_waiting_caption.pop(uid, None)
            user_waiting_base_caption.pop(uid, None)
            user_waiting_vk_token[uid] = new_name
            msg_txt = (
                f"💙 <b>Создан профиль VK:</b> <code>{html.escape(new_name)}</code>\n\n"
                f"Чтобы подключить его прямо сейчас, отправьте в ответ на это сообщение:\n"
                f"• Ваш <b>VK User Access Token</b> (<code>vk1.a...</code>) с правами <code>video, offline, wall, groups</code>\n"
                f"• Или целиком адресную строку <code>https://oauth.vk.com/blank.html#access_token=...</code> — бот сам вытащит токен!\n\n"
                f"💡 Также вы можете настроить токен, ID сообщества и режим (VK Видео / VK Клипы) в веб-студии: {html.escape(pub_url or 'вкладка Площадки и API')}."
            )
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🌐 Все площадки", callback_data="menu_platforms")],
                [InlineKeyboardButton(text="❌ Отмена ввода", callback_data="cancel_vk_input")],
            ])
        elif plat == "youtube":
            msg_txt = (
                f"▶️ <b>Создан профиль YouTube Shorts:</b> <code>{html.escape(new_name)}</code>\n\n"
                f"Для подключения Google OAuth2 откройте веб-студию → вкладка <b>«🌐 Площадки и API»</b>"
                + (f":\n🔗 {html.escape(pub_url)}/?tab=config\n\n" if pub_url else ".\n\n")
                + "В карточке профиля <code>" + html.escape(new_name) + "</code> есть пошаговая инструкция и кнопка <b>«🔑 Получить Refresh Token через Google»</b>."
            )
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🌐 Назад к площадкам", callback_data="menu_platforms")],
            ])
        else:
            msg_txt = (
                f"📸 <b>Создан профиль Instagram:</b> <code>{html.escape(new_name)}</code>\n\n"
                f"Откройте веб-студию → вкладка <b>«🌐 Площадки и API»</b>, введите Long-lived Access Token и нажмите «Проверить токен»."
            )
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🌐 Назад к площадкам", callback_data="menu_platforms")],
            ])

        await callback.message.answer(msg_txt, reply_markup=kb, parse_mode="HTML")
        await callback.answer(f"Создан {new_name}")
    except Exception as e:
        logger.error(f"Error adding platform account: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data.startswith("set_vk_tok_"))
async def cb_set_vk_token_prompt(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    acc = callback.data.split("set_vk_tok_", 1)[1]
    uid = callback.from_user.id
    user_waiting_channel.pop(uid, None)
    user_waiting_caption.pop(uid, None)
    user_waiting_base_caption.pop(uid, None)
    user_waiting_vk_token[uid] = acc
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_vk_input")],
    ])
    await callback.message.answer(
        f"💙 <b>Настройка VK токена для <code>{html.escape(acc)}</code></b>\n\n"
        f"Отправьте сюда:\n"
        f"1️⃣ Ваш <b>VK Access Token</b> (<code>vk1.a...</code>)\n"
        f"2️⃣ Или всю URL-строку вида <code>https://oauth.vk.com/blank.html#access_token=...</code>\n\n"
        f"<i>Права токена: video, offline, wall, groups.</i>",
        reply_markup=kb,
        parse_mode="HTML",
    )
    await callback.answer()


@dp.callback_query(F.data == "cancel_vk_input")
async def cb_cancel_vk_input(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    user_waiting_vk_token.pop(callback.from_user.id, None)
    await callback.answer("Отменено")
    text, kb = get_platforms_view()
    await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("ig_mode_"))
async def cb_toggle_ig_trial_mode(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        acc = callback.data.split("ig_mode_", 1)[1]
        cfg = load_config()
        accs = cfg.get("accounts") or {}
        if acc not in accs:
            await callback.answer("Профиль не найден")
            return
        acc_cfg = accs[acc] if isinstance(accs[acc], dict) else {}
        accs[acc] = acc_cfg
        cur = str(acc_cfg.get("ig_reel_mode") or "regular").lower()
        nxt = "trial_auto" if cur == "regular" else ("trial_manual" if cur == "trial_auto" else "regular")
        acc_cfg["ig_reel_mode"] = nxt
        save_config(cfg)
        labels = {
            "regular": "Обычный Reel",
            "trial_auto": "🧪 Пробный (автовыход SS_PERFORMANCE)",
            "trial_manual": "🧪 Пробный (ручной MANUAL)",
        }
        await callback.answer(f"{acc}: {labels[nxt]}")
        answered = True
        text, kb = get_platforms_view(cfg)
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error toggling ig_reel_mode: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data.startswith("acc_card_"))
async def cb_account_card(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    acc = callback.data.removeprefix("acc_card_")
    text, kb = get_account_card_view(acc)
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data.startswith("card_"))
async def cb_account_card_action(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        raw = callback.data
        cfg = load_config()
        accs = cfg.get("accounts") or {}
        if raw.startswith("card_ig_mode_"):
            acc = raw.removeprefix("card_ig_mode_")
            if acc not in accs:
                await callback.answer("Профиль не найден")
                return
            acc_cfg = accs[acc] if isinstance(accs[acc], dict) else {}
            accs[acc] = acc_cfg
            cur = str(acc_cfg.get("ig_reel_mode") or "regular").lower()
            nxt = "trial_auto" if cur == "regular" else ("trial_manual" if cur == "trial_auto" else "regular")
            acc_cfg["ig_reel_mode"] = nxt
            save_config(cfg)
            await callback.answer(f"Режим: {nxt}")
            answered = True
        elif raw.startswith("card_vk_mode_"):
            acc = raw.removeprefix("card_vk_mode_")
            if acc not in accs:
                await callback.answer("Профиль не найден")
                return
            acc_cfg = accs[acc] if isinstance(accs[acc], dict) else {}
            accs[acc] = acc_cfg
            cur = str(acc_cfg.get("vk_upload_mode") or "video").lower()
            nxt = "clips" if cur == "video" else "video"
            acc_cfg["vk_upload_mode"] = nxt
            save_config(cfg)
            await callback.answer("VK Клипы" if nxt == "clips" else "VK Видео")
            answered = True
        elif raw.startswith("card_yt_priv_"):
            acc = raw.removeprefix("card_yt_priv_")
            if acc not in accs:
                await callback.answer("Профиль не найден")
                return
            acc_cfg = accs[acc] if isinstance(accs[acc], dict) else {}
            accs[acc] = acc_cfg
            cur = str(acc_cfg.get("yt_privacy") or "public").lower()
            nxt = "unlisted" if cur == "public" else ("private" if cur == "unlisted" else "public")
            acc_cfg["yt_privacy"] = nxt
            save_config(cfg)
            await callback.answer(f"Видимость: {nxt}")
            answered = True
        elif raw.startswith("card_uniq_"):
            acc = raw.removeprefix("card_uniq_")
            if acc not in accs:
                await callback.answer("Профиль не найден")
                return
            acc_cfg = accs[acc] if isinstance(accs[acc], dict) else {}
            accs[acc] = acc_cfg
            nxt = not bool(acc_cfg.get("uniquify_enabled", True))
            acc_cfg["uniquify_enabled"] = nxt
            save_config(cfg)
            await callback.answer(f"Уникализация: {'ВКЛ ✅' if nxt else 'ВЫКЛ'}")
            answered = True
        elif raw.startswith("card_mirror_"):
            acc = raw.removeprefix("card_mirror_")
            if acc not in accs:
                await callback.answer("Профиль не найден")
                return
            acc_cfg = accs[acc] if isinstance(accs[acc], dict) else {}
            accs[acc] = acc_cfg
            nxt = not bool(acc_cfg.get("mirror_circle", False))
            acc_cfg["mirror_circle"] = nxt
            save_config(cfg)
            await callback.answer(f"Зеркало кружка: {'ВКЛ ✅' if nxt else 'ВЫКЛ'}")
            answered = True
        elif raw.startswith("card_delivery_"):
            acc = raw.removeprefix("card_delivery_")
            if acc not in accs:
                await callback.answer("Профиль не найден")
                return
            acc_cfg = accs[acc] if isinstance(accs[acc], dict) else {}
            accs[acc] = acc_cfg
            cur_dm = str(acc_cfg.get("delivery_mode", "api")).strip().lower()
            nxt_dm = "manual_tg" if cur_dm != "manual_tg" else "api"
            acc_cfg["delivery_mode"] = nxt_dm
            save_config(cfg)
            await callback.answer("📱 Доставка в ТГ (без API)" if nxt_dm == "manual_tg" else "🤖 Автопостинг (API)")
            answered = True
        elif raw.startswith("card_hook_"):
            acc = raw.removeprefix("card_hook_")
            if acc not in accs:
                await callback.answer("Профиль не найден")
                return
            acc_cfg = accs[acc] if isinstance(accs[acc], dict) else {}
            accs[acc] = acc_cfg
            nxt = not bool(acc_cfg.get("hook_enabled", False))
            acc_cfg["hook_enabled"] = nxt
            save_config(cfg)
            await callback.answer(f"Хук 0–3с: {'ВКЛ ✅' if nxt else 'ВЫКЛ'}")
            answered = True
        elif raw.startswith("card_pause_"):
            acc = raw.removeprefix("card_pause_")
            if acc not in accs:
                await callback.answer("Профиль не найден")
                return
            init_account(acc)
            st = get_account_state(acc) or {"is_paused": 0}
            is_paused = bool(st.get("is_paused", 0))
            if is_paused:
                set_account_paused(acc, False)
                from modules.publisher import reschedule_overdue_videos
                rescheduled = reschedule_overdue_videos(acc, cfg)
                if rescheduled and callback.message:
                    await callback.message.answer(
                        f"▶️ <b>Аккаунт <code>{html.escape(acc)}</code> возобновлён!</b>\n"
                        f"⏰ Перенесено просроченных роликов: <b>{len(rescheduled)}</b> "
                        f"(ближайший: <code>{html.escape(str(rescheduled[0]['human_time']))}</code>)",
                        parse_mode="HTML",
                    )
                await callback.answer(f"{acc} возобновлён ▶️")
                answered = True
            else:
                set_account_paused(acc, True, reason="Пауза из карточки профиля")
                await callback.answer(f"{acc} на паузе ⏸️")
                answered = True
        else:
            await callback.answer()
            return

        text, kb = get_account_card_view(acc)
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in cb_account_card_action: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))


@dp.message(Command("add_channel"))
async def cmd_add_channel(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.answer("ℹ️ Использование: <code>/add_channel &lt;имя_канала&gt;</code>\nПример: <code>/add_channel krugodon</code>", parse_mode="HTML")
        return
    ch = parts[1].strip()
    added = add_telegram_channel(ch)
    if added:
        await message.answer(f"✅ Канал <b>@{html.escape(ch.lstrip('@'))}</b> добавлен в список мониторинга!", parse_mode="HTML")
    else:
        await message.answer(f"ℹ️ Канал <b>@{html.escape(ch.lstrip('@'))}</b> уже есть в списке.", parse_mode="HTML")


@dp.message(Command("del_channel"))
async def cmd_del_channel(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.answer("ℹ️ Использование: <code>/del_channel &lt;имя_канала&gt;</code>", parse_mode="HTML")
        return
    ch = parts[1].strip()
    removed = remove_telegram_channel(ch)
    if removed:
        await message.answer(f"🗑️ Канал <b>@{html.escape(ch.lstrip('@'))}</b> удалён из списка мониторинга.", parse_mode="HTML")
    else:
        await message.answer(f"ℹ️ Канал <b>@{html.escape(ch.lstrip('@'))}</b> не найден в списке.", parse_mode="HTML")


@dp.message(Command("add_admin"))
async def cmd_add_admin(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.answer(
            "ℹ️ Использование: <code>/add_admin &lt;@username или ID&gt;</code>\n"
            "Пример: <code>/add_admin 1505144588</code> или <code>/add_admin @Abdula141</code>",
            parse_mode="HTML",
        )
        return
    target = parts[1].strip()
    added = add_allowed_tg_user(target)
    if added:
        await message.answer(
            f"✅ Пользователь <code>{html.escape(added)}</code> добавлен в список администраторов бота.",
            parse_mode="HTML",
        )
    else:
        await message.answer(
            f"ℹ️ Пользователь <code>{html.escape(target.lstrip('@'))}</code> уже в списке или указан некорректно.",
            parse_mode="HTML",
        )


@dp.message(Command("del_admin"))
async def cmd_del_admin(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.answer(
            "ℹ️ Использование: <code>/del_admin &lt;@username или ID&gt;</code>",
            parse_mode="HTML",
        )
        return
    target = parts[1].strip()
    removed = remove_allowed_tg_user(target)
    if removed:
        await message.answer(
            f"🗑️ Пользователь <code>{html.escape(target.lstrip('@'))}</code> удалён из списка администраторов.",
            parse_mode="HTML",
        )
    else:
        await message.answer(
            f"ℹ️ Пользователь <code>{html.escape(target.lstrip('@'))}</code> не найден в конфиге администраторов.",
            parse_mode="HTML",
        )


@dp.callback_query(F.data.startswith("delch_"))
async def cb_delch(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    ch = callback.data.split("_", 1)[1]
    removed = remove_telegram_channel(ch)
    if removed:
        await callback.answer(f"Канал @{ch} удален")
    else:
        await callback.answer("Канал не найден")
    try:
        text, kb = get_channels_view()
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        pass


# --- Handlers: Collector Trigger ---

@dp.message(Command("collect"))
@dp.message(F.text == "📥 Скачать кружки")
async def cmd_collect(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    try:
        await message.answer("⏳ <b>Запускаю сбор кружков из настроенных каналов...</b>", parse_mode="HTML")
        from modules.collector import collect_from_all_channels
        count, msg = await asyncio.to_thread(collect_from_all_channels, return_details=True)
        await message.answer(msg, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in collect command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка запуска сбора: {html.escape(str(e)[:250])}", parse_mode="HTML")


@dp.callback_query(F.data == "trigger_collect")
async def cb_trigger_collect(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        await callback.answer("Запущен сбор кружков...")
        answered = True
        from modules.collector import collect_from_all_channels, is_account_configured
        count, msg = await asyncio.to_thread(collect_from_all_channels, return_details=True)

        cfg = load_config()
        btns: List[List[InlineKeyboardButton]] = []
        accounts = sync_and_get_accounts(cfg)
        acc_stats = _get_account_pipeline_stats(cfg)
        clone_offer = None
        for a in accounts:
            if is_account_configured(a["name"], cfg) and not a["is_paused"]:
                st = acc_stats.get(a["name"], {})
                if int(st.get("APPROVED", 0)) + int(st.get("NEEDS_REVIEW", 0)) + int(st.get("NEW", 0)) + int(st.get("PROCESSING", 0)) == 0:
                    cand = _find_clone_source_for_account(a["name"], cfg)
                    if cand:
                        clone_offer = (cand[0], a["name"], cand[1])
                        break
        if clone_offer:
            cb_cl = f"clone_acc_{clone_offer[0]}|{clone_offer[1]}"
            if _cb_fits(cb_cl):
                btns.append([_btn(f"📤 Залить готовые {clone_offer[0]} → {clone_offer[1]} ({clone_offer[2]} шт.)", cb_cl, style="success")])
        if "Буфер очереди полон" in msg or "Диск почти полон" in msg:
            btns.append([
                _btn("📅 Очередь", "view_approved_queue", style="primary"),
                _btn("🗑️ Очистить очередь", "ask_clr_all", style="danger"),
            ])
        btns.append([_btn("◀️ Назад в Статус", "refresh_status")])
        await callback.message.answer(msg, reply_markup=InlineKeyboardMarkup(inline_keyboard=btns), parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in trigger_collect: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))
        elif callback.message:
            await callback.message.answer(f"⚠️ Ошибка запуска сбора: <code>{html.escape(str(e)[:250])}</code>", parse_mode="HTML")


@dp.message(Command("backfill"))
async def cmd_backfill(message: types.Message):
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)
    try:
        parts = (message.text or "").strip().split()
        limit = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 20
        from modules.collector import run_backfill
        await message.answer(f"📥 <b>Загрузка архива:</b> ищу до {limit} кружков в истории каналов...", parse_mode="HTML")
        count = await asyncio.to_thread(run_backfill, limit=limit)
        await message.answer(f"✅ <b>Загрузка завершена!</b> Добавлено кружков: <b>{count}</b> шт.", parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in /backfill command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка запуска backfill: {html.escape(str(e))}", parse_mode="HTML")


# --- Handlers: Forwarded Videos & Circles ---

def _cache_pending_reforward(vid_id: int, file_id: str, is_video_note: bool, duration: int, caption: Optional[str]) -> None:
    if len(_PENDING_REFORWARD) >= 50:
        _PENDING_REFORWARD.pop(next(iter(_PENDING_REFORWARD)))
    _PENDING_REFORWARD[vid_id] = {
        "file_id": file_id,
        "is_video_note": is_video_note,
        "duration": duration,
        "caption": caption,
    }


def _existing_forward_actions_kb(vid: Dict[str, Any], allow_repost: bool = False) -> InlineKeyboardMarkup:
    vid_id = vid["id"]
    st = vid.get("status")
    rows: List[List[InlineKeyboardButton]] = []
    if st in ("NEEDS_REVIEW", "APPROVED"):
        row1 = [InlineKeyboardButton(text="📤 Получить готовый файл", callback_data=f"sendfile_{vid_id}")]
        row1.append(InlineKeyboardButton(text="🚀 Выложить сразу", callback_data=f"pubnow_{vid_id}"))
        rows.append(row1)
        row2 = []
        if st == "NEEDS_REVIEW":
            row2.append(InlineKeyboardButton(text="✅ В очередь", callback_data=f"approve_{vid_id}"))
        elif st == "APPROVED":
            row2.append(InlineKeyboardButton(text="📋 Взять на проверку", callback_data=f"to_review_{vid_id}"))
        row2.append(InlineKeyboardButton(text="❌ Удалить", callback_data=f"reject_{vid_id}"))
        rows.append(row2)
    elif st in ("NEW", "PROCESSING"):
        rows.append([InlineKeyboardButton(text="📊 Обновить статус", callback_data="refresh_status")])
    elif allow_repost and st == "POSTED":
        rows.append([InlineKeyboardButton(text=f"🔁 Отрендерить и отправить ещё раз (#{vid_id})", callback_data=f"repost_fwd_{vid_id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status")]])


async def _handle_forwarded_media(message: types.Message, media_obj: Any, is_video_note: bool) -> None:
    """Shared handler for forwarded Telegram round circles (video_note) and short clips (video)."""
    if not _is_tg_admin(message.from_user) or not media_obj:
        return

    dur = int(getattr(media_obj, "duration", 0) or 0)
    if dur < 4 or dur > 60:
        await message.reply(f"⚠️ Длительность {dur}с вне лимита (4–60с).")
        return

    base_source_key = f"fwd_{media_obj.file_unique_id}"
    existing = get_video_by_source_key(base_source_key)
    label_kind = "Кружок" if is_video_note else "Видео"
    user_caption = message.caption.strip() if message.caption else None

    async def _reply_for_existing(rec: Dict[str, Any], prefix_hint: str = "") -> bool:
        ex_id = rec["id"]
        ex_status = rec.get("status")
        ex_acc = rec.get("account_name") or "acc1"
        if ex_status in ("NEW", "PROCESSING"):
            st_ru = "ожидает рендера" if ex_status == "NEW" else "рендерится прямо сейчас"
            await message.reply(
                f"⏳ {prefix_hint}{label_kind} <b>#{ex_id}</b> уже в работе (<code>{st_ru}</code>, профиль <code>{html.escape(ex_acc)}</code>).\n"
                f"Подождите ~30–60 сек, бот пришлёт результат.",
                reply_markup=_existing_forward_actions_kb(rec),
                parse_mode="HTML",
            )
            return True
        if ex_status == "NEEDS_REVIEW":
            await message.reply(
                f"📋 {prefix_hint}{label_kind} <b>#{ex_id}</b> уже отрендерен и ждёт вашей проверки (<code>{html.escape(ex_acc)}</code>):",
                reply_markup=_existing_forward_actions_kb(rec),
                parse_mode="HTML",
            )
            return True
        if ex_status == "APPROVED":
            human_t = format_scheduled_time_human(rec.get("scheduled_at"))
            await message.reply(
                f"📅 {prefix_hint}{label_kind} <b>#{ex_id}</b> уже в очереди на выход: <b>{html.escape(human_t)}</b> (<code>{html.escape(ex_acc)}</code>).",
                reply_markup=_existing_forward_actions_kb(rec),
                parse_mode="HTML",
            )
            return True
        if ex_status == "POSTED":
            _cache_pending_reforward(ex_id, media_obj.file_id, is_video_note, dur, user_caption)
            await message.reply(
                f"✅ {prefix_hint}Этот ролик уже был опубликован ранее (<b>#{ex_id}</b>, ID: <code>{html.escape(str(rec.get('ig_media_id') or '—'))}</code>).\n"
                f"Нажмите кнопку ниже, чтобы отрендерить и выложить его заново:",
                reply_markup=_existing_forward_actions_kb(rec, allow_repost=True),
                parse_mode="HTML",
            )
            return True
        return False

    if existing and await _reply_for_existing(existing):
        return

    source_key = (
        f"{base_source_key}_{int(datetime.datetime.now().timestamp())}"
        if existing
        else base_source_key
    )

    dest = RAW_DIR / f"{source_key}.mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        await message.bot.download(media_obj, destination=dest)
        if not dest.exists() or dest.stat().st_size == 0:
            raise RuntimeError("Скачанный файл пуст")
    except Exception as dl_err:
        dest.unlink(missing_ok=True)
        logger.warning(f"Failed downloading forwarded media {base_source_key}: {dl_err}")
        await message.reply(
            f"❌ Не удалось скачать медиа из Telegram (возможно, файл превышает 20 МБ или сбой сети): "
            f"<code>{html.escape(str(dl_err)[:180])}</code>",
            parse_mode="HTML",
        )
        return

    pre_crop_hash = await asyncio.to_thread(compute_file_sha256, dest) if dest.exists() else ""

    if not is_video_note:
        try:
            from modules.renderer import crop_white_borders_if_needed
            processed = await asyncio.to_thread(crop_white_borders_if_needed, dest, temp_dir=RAW_DIR)
            if processed != dest and processed.exists():
                processed.replace(dest)
        except Exception as e:
            logger.warning(f"Error checking white borders on video: {e}")

    content_hash = await asyncio.to_thread(compute_file_sha256, dest) if dest.exists() else ""
    hashes_to_check = [h for h in (content_hash, pre_crop_hash) if h]

    # Cross-source duplicate check: catches circles already collected from channels / input_local / cleared history
    if not existing and hashes_to_check:
        for h in hashes_to_check:
            hash_match = get_video_by_content_hash(h)
            if hash_match and hash_match.get("status") in ("NEW", "PROCESSING", "NEEDS_REVIEW", "APPROVED", "POSTED"):
                dest.unlink(missing_ok=True)
                if await _reply_for_existing(hash_match, prefix_hint="(Найден дубликат по файлу) "):
                    return

    from modules.collector import pick_accounts_for_distribution
    cfg = load_config()
    if not isinstance(cfg, dict):
        cfg = {}
    dist_mode = get_distribution_mode(cfg)
    targets = pick_accounts_for_distribution(cfg)
    tg_cfg = cfg.get("telegram") if isinstance(cfg.get("telegram"), dict) else {}
    autopilot = bool(cfg.get("autopilot", False) or tg_cfg.get("autopilot", False))
    mode_hint = (
        "⚡ Режим <b>Автопилот</b>: после рендера встанет в график и придёт уведомление с видео/кнопками."
        if autopilot
        else "🛡️ Режим <b>Ручной проверки</b>: после рендера готовое видео придёт сюда в чат."
    )

    if not existing:
        mark_source_seen(base_source_key)

    import shutil
    created_items: List[Tuple[int, str, str]] = []
    skipped_dups = 0
    for idx, acc in enumerate(targets):
        plat = get_account_platform(acc, cfg)
        hash_scope = plat if dist_mode == "crosspost_platforms" else "all"
        if not existing and any(exists_content_hash(h, platform=hash_scope) for h in hashes_to_check):
            skipped_dups += 1
            continue

        is_last = (idx == len(targets) - 1)
        row_key = source_key if len(targets) == 1 else f"{source_key}__{acc}"
        if is_last:
            row_path = dest
        else:
            row_path = dest.parent / f"{dest.stem}__{acc}{dest.suffix}"
            shutil.copy2(dest, row_path)

        vid_id = add_video(
            source_key=row_key,
            account_name=acc,
            raw_path=str(row_path),
            caption=user_caption,
            duration=float(dur),
            content_hash=content_hash or None,
            platform=hash_scope,
        )
        if vid_id:
            for eh in hashes_to_check:
                mark_source_seen(f"hash:{hash_scope}:{eh}")
                if hash_scope == "all":
                    mark_source_seen(f"hash:global:{eh}")
            created_items.append((vid_id, acc, get_platform_badge(plat)))
        else:
            row_path.unlink(missing_ok=True)

    if not created_items:
        dest.unlink(missing_ok=True)
        if skipped_dups > 0:
            await message.reply("♻️ Этот ролик уже загружался ранее на все активные площадки (дубликат по SHA-256 пропущен).")
        else:
            await message.reply("♻️ Этот ролик уже в очереди.")
        return

    targets_str = ", ".join(f"<b>#{vid}</b> [{badge} <code>{html.escape(acc)}</code>]" for vid, acc, badge in created_items)
    await message.reply(
        f"📥 {label_kind} принято ({dur}с) → {targets_str} — отправлено в рендер.\n{mode_hint}",
        parse_mode="HTML",
    )


_UNIQUIFIER_VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".3gp")


def _spawn_uniquifier_task(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _UNIQUIFIER_BG_TASKS.add(task)

    def _on_done(t: asyncio.Task) -> None:
        _UNIQUIFIER_BG_TASKS.discard(t)
        if not t.cancelled():
            exc = t.exception()
            if exc:
                logger.error(f"Unhandled uniquifier task error: {exc}", exc_info=exc)

    task.add_done_callback(_on_done)
    return task


def _is_uniquifier_video_document(message: types.Message) -> bool:
    """Matches video files sent as documents when the user is in Uniquifier mode."""
    if not _is_tg_admin(message.from_user):
        return False
    if not user_uniquifier_mode.get(message.from_user.id):
        return False
    if message.document is None:
        return False
    mime = (getattr(message.document, "mime_type", None) or "").lower()
    name = (getattr(message.document, "file_name", None) or "").lower()
    ext = Path(name).suffix.lower() if name else ""
    return mime.startswith("video/") or ext in _UNIQUIFIER_VIDEO_EXTS


async def _run_uniquifier_job(
    bot: Bot,
    chat_id: int,
    reply_to_message_id: Optional[int],
    media_obj: Any,
    orig_suffix: str,
) -> None:
    """Downloads video, runs FFmpeg uniquification off the event loop, sends MP4 back, and cleans temp dir."""
    job_dir = UNIQUIFIER_TMP_DIR / f"job_{uuid.uuid4().hex[:12]}"
    job_dir.mkdir(parents=True, exist_ok=True)
    in_path = job_dir / f"input{orig_suffix}"
    out_path = job_dir / f"unique_{uuid.uuid4().hex[:8]}.mp4"
    live_bot = _ensure_live_bot(bot) or bot

    try:
        await live_bot.download(media_obj, destination=in_path, timeout=180)
        if not in_path.exists() or in_path.stat().st_size == 0:
            raise RuntimeError("Не удалось скачать файл из Telegram или файл пуст.")

        from modules.renderer import RENDER_LOCK
        async with RENDER_LOCK:
            res = await asyncio.to_thread(uniquify_video, in_path, out_path)

        out_size = int(res.get("size_bytes") or out_path.stat().st_size)
        if out_size > TG_MAX_UPLOAD_BYTES:
            raise ValueError("Готовый файл превышает лимит Telegram 50 МБ — отправьте видео поменьше.")

        out_dur = int(round(float(res.get("output_duration") or 0))) or None
        out_w = int(res.get("width") or 0) or None
        out_h = int(res.get("height") or 0) or None

        await live_bot.send_video(
            chat_id=chat_id,
            video=FSInputFile(str(out_path)),
            caption="✅ Готово! Видео уникализировано.",
            duration=out_dur,
            width=out_w,
            height=out_h,
            supports_streaming=True,
            reply_to_message_id=reply_to_message_id,
            request_timeout=180,
        )
    except Exception as e:
        logger.error(f"Uniquifier job failed for chat={chat_id}: {e}", exc_info=True)
        err_str = str(e)
        if "file is too big" in err_str.lower():
            user_msg = (
                "⚠️ Файл превышает ограничение Telegram Bot API на скачивание (20 МБ). "
                "Сожмите или укоротите ролик перед отправкой."
            )
        else:
            user_msg = f"❌ Не удалось уникализировать видео:\n<code>{html.escape(err_str[:250])}</code>"
        try:
            await live_bot.send_message(
                chat_id=chat_id,
                text=user_msg,
                reply_to_message_id=reply_to_message_id,
                parse_mode="HTML",
            )
        except Exception as notify_err:
            logger.warning(f"Failed notifying user about uniquifier error: {notify_err}")
    finally:
        cleanup_uniquifier_job_dir(job_dir)


async def _handle_uniquifier_media(message: types.Message, media_obj: Any) -> None:
    """Validates incoming media in Uniquifier mode, sends immediate ack, and launches background job."""
    if not _is_tg_admin(message.from_user) or not media_obj:
        return

    file_size = int(getattr(media_obj, "file_size", 0) or 0)
    if file_size > TG_MAX_DOWNLOAD_BYTES:
        size_mb = round(file_size / (1024 * 1024), 1)
        await message.reply(
            f"⚠️ Файл слишком большой ({size_mb} МБ). Telegram Bot API позволяет боту скачивать файлы до <b>20 МБ</b>.\n"
            f"Сожмите или укоротите ролик перед отправкой.",
            parse_mode="HTML",
        )
        return

    raw_name = getattr(media_obj, "file_name", None) or ""
    ext = Path(raw_name).suffix.lower() if raw_name else ".mp4"
    if not re.fullmatch(r"\.[a-z0-9]{2,5}", ext):
        ext = ".mp4"

    await message.reply("🧬 Принял видео, начал уникализацию — скоро пришлю результат.")
    _spawn_uniquifier_task(
        _run_uniquifier_job(
            bot=message.bot,
            chat_id=message.chat.id,
            reply_to_message_id=message.message_id,
            media_obj=media_obj,
            orig_suffix=ext,
        )
    )


@dp.message(Command("uniquify"))
@dp.message(F.text == "🧬 Уникализатор")
@dp.callback_query(F.data == "open_uniquifier")
async def cmd_enter_uniquifier(target: types.Message | types.CallbackQuery):
    if not _is_tg_admin(target.from_user):
        return
    uid = target.from_user.id
    _clear_waiting_inputs(uid)
    user_uniquifier_mode[uid] = True
    text = (
        "🧬 <b>Режим «Уникализатор» включён!</b>\n\n"
        "Просто отправьте или перешлите сюда видео, кружок или видеофайл (MP4/MOV, до 20 МБ).\n"
        "Бот автоматически:\n"
        "• подрежет мёртвую тишину на старте и в конце,\n"
        "• применит мягкую рандомизированную уникализацию (кроп/масштаб, цвет, микро-шум, темп, питч, нормализация звука),\n"
        "• очистит метаданные и вернёт готовый MP4.\n\n"
        "Чтобы вернуться в обычное управление фермой — нажмите <b>«❌ Выйти из режима»</b>."
    )
    if isinstance(target, types.CallbackQuery):
        await target.answer("Режим «Уникализатор» включён")
        if target.message:
            await target.message.answer(text, reply_markup=_get_uniquifier_reply_keyboard(), parse_mode="HTML")
    else:
        await target.answer(text, reply_markup=_get_uniquifier_reply_keyboard(), parse_mode="HTML")


@dp.message(Command("exit_uniquify"))
@dp.message(F.text == "❌ Выйти из режима")
@dp.callback_query(F.data == "exit_uniquifier")
async def cmd_exit_uniquifier(target: types.Message | types.CallbackQuery):
    if not _is_tg_admin(target.from_user):
        return
    user_uniquifier_mode.pop(target.from_user.id, None)
    text = "✅ Вышли из режима «🧬 Уникализатор». Снова активна основная панель управления."
    if isinstance(target, types.CallbackQuery):
        await target.answer("Режим уникализатора выключен")
        if target.message:
            await target.message.answer(text, reply_markup=get_main_reply_keyboard(), parse_mode="HTML")
    else:
        await target.answer(text, reply_markup=get_main_reply_keyboard(), parse_mode="HTML")


@dp.message(_is_uniquifier_video_document)
async def handle_uniquifier_document(message: types.Message):
    """Handles video files sent as uncompressed Telegram documents in Uniquifier mode."""
    await _handle_uniquifier_media(message, message.document)


@dp.message(F.video_note)
async def handle_forwarded_circle(message: types.Message):
    """Handles forwarded or sent Telegram round video notes (video_note)."""
    if _is_tg_admin(message.from_user) and user_uniquifier_mode.get(message.from_user.id):
        await _handle_uniquifier_media(message, message.video_note)
        return
    await _handle_forwarded_media(message, message.video_note, is_video_note=True)


@dp.message(F.video)
async def handle_forwarded_video(message: types.Message):
    """Handles forwarded short videos (e.g. cropped square clips)."""
    if _is_tg_admin(message.from_user) and user_uniquifier_mode.get(message.from_user.id):
        await _handle_uniquifier_media(message, message.video)
        return
    await _handle_forwarded_media(message, message.video, is_video_note=False)


@dp.callback_query(F.data.startswith("repost_fwd_"))
async def cb_repost_forwarded(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    dest: Optional[Path] = None
    try:
        old_id = int(callback.data.split("_")[2])
        meta = _PENDING_REFORWARD.get(old_id)
        if not meta:
            await callback.answer("Срок кнопки истёк — просто перешлите видео заново.", show_alert=True)
            return

        await callback.answer("⏳ Скачиваю и готовлю повторный рендер...")
        answered = True

        source_key = f"fwd_repost_{old_id}_{int(datetime.datetime.now().timestamp())}"
        dest = RAW_DIR / f"{source_key}.mp4"
        dest.parent.mkdir(parents=True, exist_ok=True)
        await callback.bot.download(meta["file_id"], destination=dest)
        if not dest.exists() or dest.stat().st_size == 0:
            raise RuntimeError("Скачанный файл пуст")

        if not meta["is_video_note"]:
            try:
                from modules.renderer import crop_white_borders_if_needed
                processed = await asyncio.to_thread(crop_white_borders_if_needed, dest, temp_dir=RAW_DIR)
                if processed != dest and processed.exists():
                    processed.replace(dest)
            except Exception:
                pass

        from modules.collector import pick_accounts_for_distribution
        import shutil
        cfg = load_config()
        targets = pick_accounts_for_distribution(cfg)
        created = []
        for idx, acc_name in enumerate(targets):
            is_last = (idx == len(targets) - 1)
            row_key = source_key if len(targets) == 1 else f"{source_key}__{acc_name}"
            row_path = dest if is_last else (dest.parent / f"{dest.stem}__{acc_name}{dest.suffix}")
            if not is_last:
                shutil.copy2(dest, row_path)
            vid_id = add_video(
                source_key=row_key,
                account_name=acc_name,
                raw_path=str(row_path),
                caption=meta.get("caption"),
                duration=float(meta.get("duration") or 0),
            )
            if vid_id:
                created.append((vid_id, acc_name, get_platform_badge(get_account_platform(acc_name, cfg))))
            elif not is_last:
                row_path.unlink(missing_ok=True)
        if not created:
            dest.unlink(missing_ok=True)
            await callback.message.answer("⚠️ Не удалось добавить видео в очередь.")
            return
        summary = ", ".join(f"<b>#{v}</b> [{b} <code>{html.escape(a)}</code>]" for v, a, b in created)
        await callback.message.answer(
            f"📥 Повторный рендер принят → {summary}!",
            parse_mode="HTML",
        )
    except Exception as e:
        if dest and dest.exists():
            dest.unlink(missing_ok=True)
        logger.error(f"Error in cb_repost_forwarded: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))
        elif callback.message:
            await callback.message.answer(f"⚠️ Ошибка повторного рендера: <code>{html.escape(str(e)[:250])}</code>", parse_mode="HTML")


@dp.callback_query(F.data.startswith("sendfile_"))
async def cb_send_rendered_file(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        vid_id = int(callback.data.split("_")[1])
        vid = get_video_by_id(vid_id)
        if not vid:
            await callback.answer("Ролик не найден.", show_alert=True)
            return
        st = vid.get("status")
        if st in ("NEW", "PROCESSING"):
            await callback.answer("⏳ Ролик ещё рендерится, подождите 20–40 секунд.", show_alert=True)
            return
        rendered_path = resolve_project_path(vid.get("rendered_path"))
        if not rendered_path or not rendered_path.exists():
            await callback.answer("⚠️ Готовый файл не найден на диске (возможно, уже опубликован или удалён).", show_alert=True)
            return

        await callback.answer("📤 Отправляю готовый файл...")
        answered = True
        acc = vid.get("account_name") or "acc1"
        cap_escaped = _fit_tg_html_escaped(vid.get("caption") or "", 700)
        kb_rows = []
        if st == "NEEDS_REVIEW":
            kb_rows.append([
                InlineKeyboardButton(text="✅ В очередь", callback_data=f"approve_{vid_id}"),
                InlineKeyboardButton(text="🚀 Выложить сейчас", callback_data=f"pubnow_{vid_id}"),
            ])
            kb_rows.append([
                InlineKeyboardButton(text="✏️ Подпись", callback_data=f"edit_cap_{vid_id}"),
                InlineKeyboardButton(text="❌ Удалить", callback_data=f"reject_{vid_id}"),
            ])
        else:
            kb_rows.append([
                InlineKeyboardButton(text="🚀 Выложить сейчас", callback_data=f"pubnow_{vid_id}"),
                InlineKeyboardButton(text="❌ Удалить", callback_data=f"reject_{vid_id}"),
            ])
        kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)
        await callback.bot.send_video(
            chat_id=callback.from_user.id,
            video=FSInputFile(str(rendered_path)),
            caption=(
                f"🎬 <b>Готовый ролик #{vid_id}</b> [<code>{html.escape(acc)}</code>]\n"
                f"Статус: <code>{html.escape(str(st))}</code>\n"
                f"Подпись: {cap_escaped}"
            ),
            reply_markup=kb,
            parse_mode="HTML",
            width=1080,
            height=1920,
            supports_streaming=True,
        )
    except Exception as e:
        logger.error(f"Error in cb_send_rendered_file: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e, "Ошибка отправки видео: "))
        elif callback.message:
            await callback.message.answer(f"⚠️ Ошибка отправки видео: <code>{html.escape(str(e)[:250])}</code>", parse_mode="HTML")


@dp.callback_query(F.data.startswith("to_review_"))
async def cb_move_to_review(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        vid_id = int(callback.data.split("_")[2])
        vid = get_video_by_id(vid_id)
        if not vid:
            await callback.answer("Ролик не найден.", show_alert=True)
            return
        if vid.get("status") not in ("APPROVED", "NEEDS_REVIEW"):
            await callback.answer(
                f"Перенос на проверку недоступен для статуса {vid.get('status')}.",
                show_alert=True,
            )
            return
        rendered_path = resolve_project_path(vid.get("rendered_path"))
        if not rendered_path or not rendered_path.exists():
            await callback.answer("⚠️ Готовый видеофайл не найден на диске.", show_alert=True)
            return

        update_video(vid_id, status="NEEDS_REVIEW", clear_scheduled_at=True)
        updated = get_video_by_id(vid_id)
        await callback.answer("Перенесено на ручную проверку!")
        answered = True
        if updated:
            await send_video_for_review(callback.bot, updated)
    except Exception as e:
        logger.error(f"Error in cb_move_to_review: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))
        elif callback.message:
            await callback.message.answer(f"⚠️ Ошибка переноса на проверку: <code>{html.escape(str(e)[:250])}</code>", parse_mode="HTML")


_TG_AUDIO_DIRECT_EXTS = (".mp3", ".wav", ".m4a", ".aac")
_TG_AUDIO_CONVERTIBLE_EXTS = (".ogg", ".flac", ".opus", ".caf", ".webm", ".bin")
_TG_AUDIO_FILTER_EXTS = _TG_AUDIO_DIRECT_EXTS + (".ogg", ".flac", ".opus", ".caf", ".webm")


def _is_music_message(message: types.Message) -> bool:
    """Filter so non-audio documents (videos, PDFs, etc.) are not consumed by handle_uploaded_music."""
    if message.audio is not None:
        return True
    if message.document is not None:
        mime = (getattr(message.document, "mime_type", None) or "").lower()
        name = (getattr(message.document, "file_name", None) or "").lower()
        ext = Path(name).suffix.lower() if name else ""
        return mime.startswith("audio/") or ext in _TG_AUDIO_FILTER_EXTS
    return False


@dp.message(_is_music_message)
async def handle_uploaded_music(message: types.Message):
    """Allows admin on mobile to upload or forward audio tracks directly into background music library."""
    if not _is_tg_admin(message.from_user):
        return

    media_obj = message.audio or message.document
    if not media_obj:
        return

    orig_name = getattr(media_obj, "file_name", None) or f"tg_track_{int(datetime.datetime.now().timestamp())}"
    mime = (getattr(media_obj, "mime_type", None) or "").lower()

    try:
        from modules.config import unhide_asset
        from modules.studio_ui import (
            _convert_to_mp3_sync,
            _probe_audio_stream,
            _sanitize_media_upload_name,
            _unique_target_path,
        )
        safe_name = _sanitize_media_upload_name(
            orig_name,
            f"tg_track_{int(datetime.datetime.now().timestamp())}",
            _TG_AUDIO_DIRECT_EXTS + _TG_AUDIO_CONVERTIBLE_EXTS,
            content_type=mime or None,
            allow_unknown_ext_fallback=".bin",
        )
    except Exception:
        await message.reply("⚠️ Неподдерживаемый формат аудио. Используйте MP3, M4A, WAV, AAC или OGG.")
        return

    music_dir = PROJECT_ROOT / "data" / "uploads" / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    src_ext = Path(safe_name).suffix.lower()
    tmp_path = music_dir / f".tmp_tg_{media_obj.file_unique_id}{src_ext}"
    tmp_out_path = music_dir / f".tmp_tg_out_{media_obj.file_unique_id}.mp3"
    try:
        await message.bot.download(media_obj, destination=tmp_path)
        if not tmp_path.exists() or tmp_path.stat().st_size == 0:
            await message.reply("❌ Не удалось скачать аудиофайл из Telegram.")
            return

        has_audio = await asyncio.to_thread(_probe_audio_stream, tmp_path)
        if not has_audio:
            await message.reply("⚠️ Файл не содержит корректной аудиодорожки или повреждён.")
            return

        if src_ext in _TG_AUDIO_CONVERTIBLE_EXTS:
            final_path = _unique_target_path(music_dir, f"{Path(safe_name).stem}.mp3")
            final_name = final_path.name
            ok = await asyncio.to_thread(_convert_to_mp3_sync, tmp_path, tmp_out_path)
            if not ok or not tmp_out_path.exists() or tmp_out_path.stat().st_size == 0:
                await message.reply("❌ Не удалось сконвертировать аудиофайл в MP3.")
                return
            tmp_out_path.replace(final_path)
        else:
            final_path = _unique_target_path(music_dir, safe_name)
            final_name = final_path.name
            tmp_path.replace(final_path)

        unhide_asset("music", final_name)
        await message.reply(
            f"🎵 Трек <code>{html.escape(final_name)}</code> добавлен в фоновую музыку!",
            parse_mode="HTML",
        )
    except Exception as e:
        logger.warning(f"Failed saving uploaded music from Telegram: {e}")
        await message.reply(f"❌ Ошибка сохранения музыки: {html.escape(str(e)[:200])}", parse_mode="HTML")
    finally:
        for p in (tmp_path, tmp_out_path):
            if p.exists():
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass


# --- Handlers: Review Callbacks (Approve, Reject, Rerender, Edit Caption) ---

@dp.callback_query(F.data.startswith("approve_"))
async def cb_approve(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return

    answered = False
    try:
        vid_id = int(callback.data.split("_")[1])
        vid = get_video_by_id(vid_id)
        if not vid:
            await callback.answer("Ролик не найден.")
            return

        cur_st = vid.get("status")
        if cur_st in ("NEW", "PROCESSING"):
            await callback.answer("⏳ Ролик ещё рендерится — дождитесь завершения рендера, затем одобрите!", show_alert=True)
            return
        if cur_st != "NEEDS_REVIEW":
            await callback.answer("Ролик уже одобрен, отклонён или опубликован!")
            return

        cfg = load_config()
        acc_name = vid.get("account_name", "acc1")
        sched_time = schedule_video_time(acc_name, cfg)
        update_video(vid_id, status="APPROVED", scheduled_at=sched_time)

        human_time = format_scheduled_time_human(sched_time)

        publish_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="🚀 Опубликовать прямо сейчас", callback_data=f"pubnow_{vid_id}"),
                    InlineKeyboardButton(text="📊 Статус", callback_data="refresh_status"),
                ]
            ]
        )

        if callback.message and callback.message.caption is not None:
            old_caption = _fit_tg_html_escaped(callback.message.caption or "", 650)
            approved_caption = (
                f"{old_caption}\n\n"
                f"✅ <b>ОДОБРЕНО И ПОСТАВЛЕНО В ОЧЕРЕДЬ!</b>\n"
                f"⏰ <b>Время публикации:</b> <code>{html.escape(str(human_time))}</code>\n"
                f"👤 <b>Профиль:</b> <code>{html.escape(acc_name)}</code>\n"
                f"🛡️ <i>По правилам Instagram: интервал между постами в активные часы.</i>"
            )
            try:
                await callback.message.edit_caption(
                    caption=approved_caption,
                    reply_markup=publish_kb,
                    parse_mode="HTML",
                )
            except Exception:
                await callback.message.answer(
                    f"✅ <b>Ролик #{vid_id} одобрен и поставлен в очередь!</b>\n\n"
                    f"⏰ <b>Время публикации:</b> <code>{html.escape(str(human_time))}</code>\n"
                    f"👤 <b>Профиль:</b> <code>{html.escape(acc_name)}</code>",
                    reply_markup=publish_kb,
                    parse_mode="HTML",
                )
        elif callback.message:
            ok_text = (
                f"✅ <b>Ролик #{vid_id} одобрен и поставлен в очередь!</b>\n\n"
                f"⏰ <b>Время публикации:</b> <code>{html.escape(str(human_time))}</code>\n"
                f"👤 <b>Профиль:</b> <code>{html.escape(acc_name)}</code>\n"
                f"🛡️ <i>По правилам Instagram: интервал между постами в активные часы.</i>"
            )
            if callback.message.text is not None:
                try:
                    await callback.message.edit_text(ok_text, reply_markup=publish_kb, parse_mode="HTML")
                except Exception:
                    await callback.message.answer(ok_text, reply_markup=publish_kb, parse_mode="HTML")
            else:
                await callback.message.answer(ok_text, reply_markup=publish_kb, parse_mode="HTML")
        await callback.answer(f"Одобрено! Выйдет: {human_time}"[:180])
        answered = True
    except Exception as e:
        logger.error(f"Error in cb_approve: {e}", exc_info=True)
        err_lower = str(e).lower()
        if any(k in err_lower for k in ["disk i/o", "disk full", "database or disk is full", "database is locked"]):
            alert_text = "⚠️ Диск Volume переполнен или занят. Откройте «⚙️ Управление → 💾 Диск и очистка» и освободите место."
            try:
                await callback.message.answer(alert_text)
            except Exception:
                pass
            if not answered:
                await callback.answer("⚠️ Ошибка: диск переполнен!", show_alert=True)
        elif not answered:
            await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data.startswith("pubnow_"))
async def cb_publish_now(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        vid_id = int(callback.data.split("_")[1])
        vid = get_video_by_id(vid_id)
        if not vid:
            await callback.answer("Ролик не найден.")
            return

        now_past = (datetime.datetime.now(timezone.utc) - datetime.timedelta(seconds=5)).isoformat()
        if not prepare_video_for_immediate_publish(vid_id, now_past):
            await callback.answer(f"Ролик #{vid_id} в статусе {vid.get('status')} — нельзя запустить прямо сейчас!")
            return

        cfg = load_config()
        acc_name = vid.get("account_name") or "acc1"
        plat_badge = get_platform_badge(get_account_platform(acc_name, cfg))
        await callback.answer("🚀 Запуск публикации...")
        answered = True
        await callback.message.answer(
            f"🚀 <b>Видео #{vid_id} ({plat_badge} <code>{html.escape(acc_name)}</code>) запущено на публикацию!</b>\n"
            f"Идёт загрузка на площадку. Бот пришлёт отчёт сразу после завершения.",
            parse_mode="HTML"
        )

        updated_vid = get_video_by_id(vid_id)
        if updated_vid:
            chat_id = callback.message.chat.id if callback.message else callback.from_user.id
            asyncio.create_task(_launch_immediate_publish(callback.bot, vid_id, updated_vid, cfg, chat_id))
    except Exception as e:
        logger.error(f"Error in cb_publish_now: {e}", exc_info=True)
        err_lower = str(e).lower()
        if any(k in err_lower for k in ["disk i/o", "disk full", "database or disk is full", "database is locked"]):
            alert_text = "⚠️ Диск Volume переполнен или занят. Откройте «⚙️ Управление → 💾 Диск и очистка» и освободите место."
            try:
                await callback.message.answer(alert_text)
            except Exception:
                pass
            if not answered:
                await callback.answer("⚠️ Ошибка: диск переполнен!", show_alert=True)
        elif not answered:
            await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data.startswith("mark_posted_"))
async def cb_mark_posted(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    try:
        vid_id = int(callback.data.removeprefix("mark_posted_"))
        vid = get_video_by_id(vid_id)
        if not vid:
            await callback.answer("Ролик не найден", show_alert=True)
            return
        acc = vid.get("account_name") or "acc1"
        update_video(vid_id, status="POSTED", ig_media_id="manual_tg")
        update_account_state(acc, last_post_at=datetime.datetime.now(timezone.utc).isoformat())
        rp = resolve_project_path(vid.get("rendered_path"))
        if rp and rp.exists():
            try:
                rp.unlink(missing_ok=True)
                rp.with_suffix(".thumb.jpg").unlink(missing_ok=True)
            except Exception:
                pass
        if callback.message:
            if callback.message.caption is not None:
                old_cap = _fit_tg_html_escaped(callback.message.caption or "", 920)
                try:
                    await callback.message.edit_caption(
                        caption=f"{old_cap}\n\n✅ <b>ОТМЕЧЕНО ОПУБЛИКОВАННЫМ</b>",
                        reply_markup=None,
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
            elif callback.message.text is not None:
                old_txt = _fit_tg_html_escaped(callback.message.text or "", 3900)
                try:
                    await callback.message.edit_text(
                        text=f"{old_txt}\n\n✅ <b>ОТМЕЧЕНО ОПУБЛИКОВАННЫМ</b>",
                        reply_markup=None,
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
        await callback.answer("✅ Отмечено! Файл удалён с диска.")
    except Exception as e:
        logger.error(f"Error in cb_mark_posted: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data.startswith("reject_"))
async def cb_reject(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return

    try:
        vid_id = int(callback.data.split("_")[1])
        vid = get_video_by_id(vid_id)
        if vid and vid.get("status") in ("PUBLISHING", "POSTED"):
            await callback.answer("Нельзя удалить: ролик уже публикуется или опубликован!", show_alert=True)
            return
        update_video(vid_id, status="REJECTED")

        # Delete physical files to free disk space immediately
        if vid:
            for p_key in ("rendered_path", "raw_path"):
                p_val = vid.get(p_key)
                if p_val:
                    try:
                        p = resolve_project_path(p_val)
                        if p and p.exists():
                            p.unlink(missing_ok=True)
                        if p:
                            thumb = p.with_suffix(".thumb.jpg")
                            if thumb.exists():
                                thumb.unlink(missing_ok=True)
                    except Exception as fe:
                        logger.warning(f"Error removing file {p_val} on reject: {fe}")

        if callback.message:
            if callback.message.caption is not None:
                old_caption = _fit_tg_html_escaped(callback.message.caption or "", 920)
                try:
                    await callback.message.edit_caption(
                        caption=f"{old_caption}\n\n❌ <b>ОТКЛОНЕНО И УДАЛЕНО</b>",
                        reply_markup=None,
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
            elif callback.message.text is not None:
                old_text = _fit_tg_html_escaped(callback.message.text or "", 3900)
                try:
                    await callback.message.edit_text(
                        text=f"{old_text}\n\n❌ <b>ОТКЛОНЕНО И УДАЛЕНО</b>",
                        reply_markup=None,
                        parse_mode="HTML",
                    )
                except Exception:
                    pass

        await callback.answer("Ролик отклонён и удалён.")
    except Exception as e:
        logger.error(f"Error in cb_reject: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data.startswith("rerender_"))
async def cb_rerender(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return

    try:
        vid_id = int(callback.data.split("_")[1])
        vid = get_video_by_id(vid_id)
        if not vid:
            await callback.answer("Ролик не найден.", show_alert=True)
            return
        if vid.get("status") in ("PUBLISHING", "POSTED"):
            await callback.answer("Нельзя перерендерить: ролик уже публикуется или опубликован!", show_alert=True)
            return
        raw_path = resolve_project_path(vid.get("raw_path"))
        if not raw_path or not raw_path.exists():
            await callback.answer("⚠️ Исходный файл не найден на диске — перешлите кружок заново.", show_alert=True)
            return

        update_video(vid_id, status="NEW")

        if callback.message and callback.message.caption is not None:
            old_caption = _fit_tg_html_escaped(callback.message.caption or "", 920)
            try:
                await callback.message.edit_caption(
                    caption=f"{old_caption}\n\n🔄 <b>ОТПРАВЛЕН НА ПЕРЕРЕНДЕР</b>",
                    reply_markup=None,
                    parse_mode="HTML",
                )
            except TelegramBadRequest:
                pass
        elif callback.message and callback.message.text is not None:
            old_text = _fit_tg_html_escaped(callback.message.text or "", 3900)
            try:
                await callback.message.edit_text(
                    text=f"{old_text}\n\n🔄 <b>ОТПРАВЛЕН НА ПЕРЕРЕНДЕР</b>",
                    reply_markup=None,
                    parse_mode="HTML",
                )
            except TelegramBadRequest:
                pass
        await callback.answer("Ролик отправлен на повторный рендер.")
    except Exception as e:
        logger.error(f"Error in cb_rerender: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data.startswith("edit_cap_"))
async def cb_edit_caption(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return

    try:
        vid_id = int(callback.data.split("_")[2])
        _clear_waiting_inputs(callback.from_user.id)
        user_waiting_caption[callback.from_user.id] = vid_id
        cancel_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data=f"cancel_cap_{vid_id}")]
            ]
        )
        await callback.message.reply(
            f"✍️ <b>Введите новое описание для ролика #{vid_id}:</b>\n\n"
            f"Отправьте текст новым сообщением (или ответом на это сообщение):",
            reply_markup=cancel_kb,
            parse_mode="HTML",
        )
        await callback.answer()
    except Exception as e:
        logger.error(f"Error in cb_edit_caption: {e}", exc_info=True)
        await callback.answer(_safe_cb_err(e))


@dp.callback_query(F.data.startswith("cancel_cap_"))
async def cb_cancel_caption(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    user_waiting_caption.pop(callback.from_user.id, None)
    try:
        await callback.message.edit_text("❌ Изменение описания отменено.")
    except Exception:
        pass
    await callback.answer("Отменено.")


@dp.message(Command("set_caption"))
async def cmd_set_caption(message: types.Message):
    """Allows setting caption via command: /set_caption <id> <text>"""
    if not _is_tg_admin(message.from_user):
        return
    _clear_waiting_inputs(message.from_user.id)

    parts = (message.text or "").strip().split(maxsplit=2)
    if len(parts) < 3 or not parts[1].isdigit():
        await message.reply(
            "ℹ️ <b>Использование:</b> <code>/set_caption &lt;ID&gt; &lt;Новое описание&gt;</code>\n"
            "Пример: <code>/set_caption 5 Мой крутой ролик! 🔥</code>",
            parse_mode="HTML",
        )
        return

    vid_id = int(parts[1])
    new_caption = parts[2].strip()
    vid = get_video_by_id(vid_id)
    if not vid:
        await message.reply(f"⚠️ Ролик #{vid_id} не найден в базе.")
        return

    update_video(vid_id, caption=new_caption)
    await message.reply(
        f"✅ Описание для ролика <b>#{vid_id}</b> обновлено:\n\n"
        f"<i>{_fit_tg_html_escaped(new_caption, 3500)}</i>\n\n"
        f"Нажмите «✅ В очередь» на сообщении с роликом, чтобы подтвердить.",
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "add_channel_prompt")
async def cb_add_channel_prompt(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    uid = callback.from_user.id
    _clear_waiting_inputs(uid)
    user_waiting_channel[uid] = True

    from modules.collector import is_telethon_configured
    extra_hint = (
        "\n• <code>https://t.me/+...</code> (закрытый канал — Telethon активен)"
        if is_telethon_configured()
        else "\n<i>(Закрытые каналы без Telethon не парсятся — для них просто пересылайте кружки сюда в чат.)</i>"
    )
    cancel_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_add_channel")]
    ])
    await callback.message.reply(
        "➕ <b>Добавление Telegram-канала</b>\n\n"
        "Отправьте следующим сообщением название или ссылку на канал:\n"
        "• <code>@channelname</code>\n"
        "• <code>https://t.me/channelname</code>"
        f"{extra_hint}",
        reply_markup=cancel_kb,
        parse_mode="HTML",
    )
    await callback.answer()


@dp.callback_query(F.data == "cancel_add_channel")
async def cb_cancel_add_channel(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    user_waiting_channel.pop(callback.from_user.id, None)
    try:
        await callback.message.edit_text("❌ Добавление канала отменено.")
    except Exception:
        pass
    await callback.answer("Отменено.")


@dp.callback_query(F.data == "send_all_pending_videos")
async def cb_send_all_pending_videos(callback: types.CallbackQuery):
    if not _is_tg_admin(callback.from_user):
        return
    answered = False
    try:
        with get_db_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM videos WHERE status = 'NEEDS_REVIEW' ORDER BY id ASC LIMIT 5"
            ).fetchall()
        if not rows:
            await callback.answer("На проверке нет роликов!")
            return
        await callback.answer(f"Отправляю {len(rows)} видео на проверку...")
        answered = True
        sent = 0
        for r in rows:
            rec = dict(r)
            rp = resolve_project_path(rec.get("rendered_path"))
            if rp and rp.exists():
                await send_video_for_review(callback.bot, rec)
                sent += 1
        if sent == 0:
            await callback.message.answer(
                "⚠️ <b>Готовые видеофайлы на диске для этих записей не найдены</b> (возможно, удалены при очистке).\n"
                "Можете отклонить устаревшие записи кнопкой «🗑️ Отклонить все» и собрать/переслать свежие.",
                parse_mode="HTML",
            )
    except Exception as e:
        logger.error(f"Error in send_all_pending_videos: {e}", exc_info=True)
        if not answered:
            await callback.answer(_safe_cb_err(e))
        elif callback.message:
            await callback.message.answer(f"⚠️ Ошибка отправки: <code>{html.escape(str(e)[:250])}</code>", parse_mode="HTML")


# --- Handlers: Text Message Dispatcher (Channel Add & Caption Editing) ---

@dp.message(F.text & ~F.text.startswith("/"))
async def handle_user_text(message: types.Message):
    """
    Handles text messages:
    0. If user is in user_waiting_channel -> validates and adds Telegram channel
    1. If user is in user_waiting_base_caption -> saves default_caption for that account
    2. If user is in user_waiting_caption -> saves specific video caption
    3. If user replied to a review message -> saves specific video caption
    """
    if not _is_tg_admin(message.from_user):
        return

    user_id = message.from_user.id

    # Explicit reply to a review message with "ID #<n>" always takes priority over stale waiting states
    reply_to = getattr(message, "reply_to_message", None)
    if reply_to:
        reply_source = getattr(reply_to, "caption", None) or getattr(reply_to, "text", None) or ""
        m_reply = re.search(r"ID #(\d+)", reply_source)
        if m_reply:
            _clear_waiting_inputs(user_id)
            target_vid_id = int(m_reply.group(1))
            new_caption = (message.text or "").strip()
            vid = get_video_by_id(target_vid_id)
            if not vid:
                await message.reply(f"⚠️ Ролик #{target_vid_id} не найден в базе.")
                return
            update_video(target_vid_id, caption=new_caption)
            acc = vid.get("account_name", "acc1")
            if getattr(reply_to, "caption", None):
                try:
                    updated_cap = (
                        f"🎬 <b>Новый Reel готов к проверке</b>\n"
                        f"Профиль: <code>{html.escape(str(acc))}</code> (ID #{target_vid_id})\n"
                        f"Подпись: {_fit_tg_html_escaped(new_caption, 750)}\n\n"
                        f"<i>✏️ Описание обновлено! Нажмите «В очередь» для отправки.</i>"
                    )
                    await reply_to.edit_caption(
                        caption=updated_cap,
                        reply_markup=getattr(reply_to, "reply_markup", None),
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
            await message.reply(
                f"✅ Описание для ролика <b>#{target_vid_id}</b> сохранено:\n\n"
                f"<i>{_fit_tg_html_escaped(new_caption, 3500)}</i>\n\n"
                f"Нажмите «✅ В очередь» на сообщении с роликом для публикации.",
                parse_mode="HTML",
            )
            return

    # -1. Interactive VK Access Token saving via button
    if user_id in user_waiting_vk_token:
        acc_name = user_waiting_vk_token.pop(user_id)
        raw_text = (message.text or "").strip()
        tok = raw_text
        m_tok = re.search(r"access_token=([^&\s#]+)", raw_text)
        if m_tok:
            tok = m_tok.group(1).strip()
        if len(tok) < 15 or " " in tok:
            user_waiting_vk_token[user_id] = acc_name
            await message.reply(
                "⚠️ Токен выглядит некорректно. Пришлите токен VK (<code>vk1.a...</code>) или полную ссылку с <code>#access_token=...</code>.",
                parse_mode="HTML",
            )
            return
        status_msg = await message.reply(f"🔍 Проверяю VK токен для <code>{html.escape(acc_name)}</code>...", parse_mode="HTML")
        try:
            import requests as _req
            resp = await asyncio.to_thread(
                _req.post,
                "https://api.vk.ru/method/users.get",
                data={"access_token": tok, "v": "5.199"},
                timeout=15,
            )
            res_json = resp.json()
        except Exception as req_err:
            user_waiting_vk_token[user_id] = acc_name
            await status_msg.edit_text(f"❌ Ошибка соединения с VK API: {html.escape(str(req_err))}")
            return
        if "error" in res_json:
            err = res_json["error"]
            user_waiting_vk_token[user_id] = acc_name
            await status_msg.edit_text(
                f"❌ <b>VK API отклонил токен [{err.get('error_code')}]:</b> {html.escape(str(err.get('error_msg')))}\n"
                f"Попробуйте отправить другой токен пользователя (<code>video, offline</code>).",
                parse_mode="HTML",
            )
            return
        san = acc_name.upper().replace(".", "_").replace("-", "_")
        _persist_bot_env_vars({f"VK_{san}_ACCESS_TOKEN": tok})
        users = res_json.get("response") or []
        owner = (
            f"{users[0].get('first_name', '')} {users[0].get('last_name', '')}".strip()
            if users
            else acc_name
        )
        p_text, p_kb = get_platforms_view()
        ok_hdr = f"✅ <b>VK токен сохранён для <code>{html.escape(acc_name)}</code>!</b> (Профиль: {html.escape(owner)})\n\n"
        combined_vk = ok_hdr + p_text
        if len(combined_vk) <= 4090:
            await status_msg.edit_text(combined_vk, reply_markup=p_kb, parse_mode="HTML")
        else:
            await status_msg.edit_text(ok_hdr.strip(), parse_mode="HTML")
            await message.answer(p_text, reply_markup=p_kb, parse_mode="HTML")
        return

    # 0. Interactive adding of Telegram channel via button
    if user_id in user_waiting_channel:
        user_waiting_channel.pop(user_id, None)
        raw_ch = (message.text or "").strip()
        from modules.collector import normalize_channel, probe_channel_access
        clean_ch = normalize_channel(raw_ch)
        if not clean_ch or " " in clean_ch or len(clean_ch) < 3:
            await message.reply(
                "⚠️ Некорректное имя или ссылка канала. Пример: <code>@krugodon</code> или <code>https://t.me/krugodon</code>",
                parse_mode="HTML",
            )
            return

        status_msg = await message.reply(f"🔍 Проверяю доступность канала <code>{html.escape(clean_ch)}</code>...", parse_mode="HTML")
        probe = await asyncio.to_thread(probe_channel_access, clean_ch)
        if not probe.get("accessible"):
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="➕ Попробовать другой канал", callback_data="add_channel_prompt")],
                [InlineKeyboardButton(text="📢 Назад к каналам", callback_data="menu_channels")],
            ])
            await status_msg.edit_text(
                f"❌ <b>Не удалось подключить <code>{html.escape(clean_ch)}</code></b>\n\n"
                f"Причина: <i>{html.escape(str(probe.get('reason') or 'канал недоступен'))}</i>\n\n"
                f"💡 Если это закрытый канал:\n"
                f"• либо пересылайте кружки из него прямо сюда в чат с ботом (работает без настроек),\n"
                f"• либо настройте <code>TELEGRAM_API_ID</code>, <code>TELEGRAM_API_HASH</code> и <code>TG_SESSION_STRING</code> для Telethon-парсинга.",
                reply_markup=kb,
                parse_mode="HTML",
            )
            return

        added = add_telegram_channel(clean_ch)
        cfg = load_config()
        tg_cfg = (cfg.get("telegram") or {}) if isinstance(cfg, dict) else {}
        if isinstance(tg_cfg, dict) and tg_cfg.get("channel_collection_enabled"):
            try:
                from modules.collector import collect_from_all_channels
                asyncio.create_task(asyncio.to_thread(collect_from_all_channels))
            except Exception:
                pass
        prefix = (
            f"✅ Канал <b>@{html.escape(clean_ch)}</b> добавлен и проверен!\n\n"
            if added
            else f"ℹ️ Канал <b>@{html.escape(clean_ch)}</b> уже был в списке.\n\n"
        )
        ch_text, ch_kb = get_channels_view(cfg)
        combined_ch = prefix + ch_text
        if len(combined_ch) <= 4090:
            await status_msg.edit_text(combined_ch, reply_markup=ch_kb, parse_mode="HTML")
        else:
            await status_msg.edit_text(prefix.strip(), parse_mode="HTML")
            await message.answer(ch_text, reply_markup=ch_kb, parse_mode="HTML")
        return

    # 1. Setting base default caption for an account
    if user_id in user_waiting_base_caption:
        acc = user_waiting_base_caption.pop(user_id)
        new_base_cap = message.text.strip()
        cfg = load_config()
        accs = cfg.get("accounts")
        if not isinstance(accs, dict):
            accs = {}
            cfg["accounts"] = accs
        if not isinstance(accs.get(acc), dict):
            accs[acc] = {}
        accs[acc]["default_caption"] = new_base_cap
        save_config(cfg)
        await message.reply(
            f"✅ Базовое описание для профиля <b>{html.escape(acc)}</b> успешно сохранено:\n\n"
            f"<i>{_fit_tg_html_escaped(new_base_cap, 3500)}</i>\n\n"
            f"Оно будет автоматически подставляться во все новые ролики этого аккаунта.",
            parse_mode="HTML",
        )
        return

    # 2. Setting caption for specific video (button or reply)
    target_vid_id = None
    if user_id in user_waiting_caption:
        target_vid_id = user_waiting_caption.pop(user_id)
    elif message.reply_to_message:
        text_source = message.reply_to_message.caption or message.reply_to_message.text or ""
        m = re.search(r"ID #(\d+)", text_source)
        if m:
            target_vid_id = int(m.group(1))

    if target_vid_id is not None:
        new_caption = message.text.strip()
        vid = get_video_by_id(target_vid_id)
        if not vid:
            await message.reply(f"⚠️ Ролик #{target_vid_id} не найден в базе.")
            return

        update_video(target_vid_id, caption=new_caption)
        acc = vid.get("account_name", "acc1")

        if message.reply_to_message and message.reply_to_message.caption:
            try:
                updated_cap = (
                    f"🎬 <b>Новый Reel готов к проверке</b>\n"
                    f"Профиль: <code>{html.escape(str(acc))}</code> (ID #{target_vid_id})\n"
                    f"Подпись: {_fit_tg_html_escaped(new_caption, 750)}\n\n"
                    f"<i>✏️ Описание обновлено! Нажмите «В очередь» для отправки.</i>"
                )
                await message.reply_to_message.edit_caption(
                    caption=updated_cap,
                    reply_markup=message.reply_to_message.reply_markup,
                    parse_mode="HTML",
                )
            except Exception:
                pass

        await message.reply(
            f"✅ Описание для ролика <b>#{target_vid_id}</b> сохранено:\n\n"
            f"<i>{_fit_tg_html_escaped(new_caption, 3500)}</i>\n\n"
            f"Нажмите «✅ В очередь» на сообщении с роликом для публикации.",
            parse_mode="HTML",
        )
        return

    if user_uniquifier_mode.get(user_id):
        await message.reply(
            "🧬 Сейчас активен режим <b>«Уникализатор»</b>.\n"
            "Пришлите видео, кружок или видеофайл (MP4/MOV), либо нажмите <b>«❌ Выйти из режима»</b>.",
            reply_markup=_get_uniquifier_reply_keyboard(),
            parse_mode="HTML",
        )


# --- Core Function: Send Video For Review ---

async def send_manual_delivery_to_telegram(
    video_record: Dict[str, Any],
    rendered_path: Path,
    caption: str,
    account_name: str,
    platform: str,
    cfg: Optional[Dict[str, Any]] = None,
) -> bool:
    """
    Sends rendered MP4 + one-tap CopyTextButton caption to admin chat for manual phone upload
    (avoids API compression & zero-view filters on fresh/restricted IG & YouTube accounts).
    """
    bot = _ensure_live_bot(get_bot())
    admin_ids = get_admin_chat_ids()
    if not bot or not admin_ids or not rendered_path or not rendered_path.exists():
        return False

    vid_id = int(video_record["id"])
    badge = get_platform_badge(platform)
    raw_cap = (caption or "").strip()
    copy_snippet = raw_cap[:256]

    rows: List[List[InlineKeyboardButton]] = []
    if copy_snippet:
        rows.append([
            InlineKeyboardButton(
                text="📋 Скопировать описание (256 симв.)" if len(raw_cap) > 256 else "📋 Скопировать описание",
                copy_text=CopyTextButton(text=copy_snippet),
            )
        ])
    rows.append([
        _btn("✅ Я выложил", f"mark_posted_{vid_id}", style="success"),
        _btn("🗑️ Удалить", f"reject_{vid_id}", style="danger"),
    ])
    kb = InlineKeyboardMarkup(inline_keyboard=rows)

    size_mb = rendered_path.stat().st_size / (1024 * 1024)
    msg_cap = (
        f"📱 <b>Готов к выкладке вручную #{vid_id}</b> [{badge} <code>{html.escape(account_name)}</code>]\n"
        f"<i>Сохрани видео на телефон, выложи с родного приложения (в IG включи «Высокое качество» и тренд-звук 1–2%), затем нажми «✅ Я выложил».</i>\n\n"
    )
    if raw_cap:
        msg_cap += f"<code>{_fit_tg_html_escaped(raw_cap, 650)}</code>"

    sent_any = False
    for chat_id in admin_ids:
        try:
            if size_mb <= 49.0:
                await bot.send_video(
                    chat_id=chat_id,
                    video=FSInputFile(rendered_path),
                    caption=msg_cap[:1024],
                    supports_streaming=True,
                    reply_markup=kb,
                    parse_mode="HTML",
                )
            else:
                await bot.send_message(
                    chat_id=chat_id,
                    text=f"{msg_cap}\n\n⚠️ Файл ({size_mb:.1f} МБ) больше лимита Telegram Bot API 50 МБ — скачайте из веб-студии.",
                    reply_markup=kb,
                    parse_mode="HTML",
                )
            sent_any = True
        except Exception as e:
            logger.warning(f"Failed manual delivery of #{vid_id} to {chat_id}: {e}")
    return sent_any


async def send_autopilot_forward_notice(bot: Bot, video_record: dict):
    """Notifies admin when a manually forwarded video finishes rendering under Autopilot."""
    admin_ids = get_admin_chat_ids()
    bot = _ensure_live_bot(bot)
    if not admin_ids or not video_record or not bot:
        return
    vid_id = video_record["id"]
    acc = video_record.get("account_name") or "acc1"
    cfg = load_config()
    badge = get_platform_badge(get_account_platform(acc, cfg))
    human_t = format_scheduled_time_human(video_record.get("scheduled_at"))
    caption = (video_record.get("caption") or "")[:300]

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🚀 Выложить сразу", callback_data=f"pubnow_{vid_id}"),
            InlineKeyboardButton(text="📤 Получить видео-файл", callback_data=f"sendfile_{vid_id}"),
        ],
        [
            InlineKeyboardButton(text="📋 Взять на проверку", callback_data=f"to_review_{vid_id}"),
            InlineKeyboardButton(text="❌ Удалить", callback_data=f"reject_{vid_id}"),
        ],
    ])
    msg_text = (
        f"⚡ <b>Ролик #{vid_id} отрендерен и поставлен в очередь!</b>\n"
        f"Профиль: {badge} <code>{html.escape(str(acc))}</code>\n"
        f"⏰ <b>Выйдет:</b> <code>{html.escape(human_t)}</code>\n"
        f"Подпись: <i>{html.escape(caption)}</i>"
    )
    for chat_id in admin_ids:
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=msg_text,
                reply_markup=kb,
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning(f"Failed sending autopilot forward notice for #{vid_id} to {chat_id}: {e}")


async def send_video_for_review(bot: Bot, video_record: dict):
    """Sends rendered video note to admin with action buttons and Instagram Reels metadata."""
    admin_ids = get_admin_chat_ids()
    bot = _ensure_live_bot(bot)
    if not admin_ids or not bot:
        return

    rendered_path = resolve_project_path(video_record.get("rendered_path"))
    if not rendered_path or not rendered_path.exists():
        return

    vid_id = video_record["id"]
    acc = video_record.get("account_name", "acc1")
    caption_esc = _fit_tg_html_escaped(video_record.get("caption") or "", 650)

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ В очередь", callback_data=f"approve_{vid_id}"),
                InlineKeyboardButton(text="🚀 Выложить сразу", callback_data=f"pubnow_{vid_id}"),
            ],
            [
                InlineKeyboardButton(text="✏️ Подпись", callback_data=f"edit_cap_{vid_id}"),
                InlineKeyboardButton(text="❌ Удалить", callback_data=f"reject_{vid_id}"),
            ],
        ]
    )

    from modules.config import get_effective_cover_path
    cfg = load_config()
    badge = get_platform_badge(get_account_platform(acc, cfg))
    effective_cover = get_effective_cover_path(video_record, acc, cfg)
    cover_line = f"\n🖼️ <b>Обложка:</b> <code>{_fit_tg_html_escaped(effective_cover.name, 80)}</code>" if (effective_cover and effective_cover.exists()) else ""

    caption_text = (
        f"🎬 <b>Новый ролик готов к проверке</b>\n"
        f"Профиль: {badge} <code>{html.escape(str(acc))}</code> (ID #{vid_id})\n"
        f"Подпись: {caption_esc}"
        f"{cover_line}\n\n"
        f"<i>💡 Нажмите «✏️ Подпись» или ответьте текстом на это видео, чтобы изменить описание.</i>"
    )

    # Use custom cover for thumbnail or generate crisp vertical 9:16 thumbnail (360x640)
    if effective_cover and effective_cover.exists():
        thumb_path = effective_cover
    else:
        thumb_path = rendered_path.with_suffix(".thumb.jpg")
        if not thumb_path.exists():
            try:
                await asyncio.to_thread(
                    subprocess.run,
                    [
                        get_ffmpeg_bin(), "-y",
                        "-threads", "1",
                        "-ss", "00:00:01",
                        "-i", str(rendered_path),
                        "-vframes", "1",
                        "-vf", "scale=360:640:force_original_aspect_ratio=decrease,pad=360:640:(ow-iw)/2:(oh-ih)/2",
                        "-q:v", "3",
                        str(thumb_path),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=True,
                    timeout=20,
                )
            except Exception as e:
                logger.warning(f"Failed to generate thumbnail for {rendered_path}: {e}")

    for chat_id in admin_ids:
        video_file = FSInputFile(str(rendered_path))
        thumb_file = FSInputFile(str(thumb_path)) if thumb_path.exists() else None
        try:
            await bot.send_video(
                chat_id=chat_id,
                video=video_file,
                caption=caption_text,
                reply_markup=kb,
                parse_mode="HTML",
                width=1080,
                height=1920,
                supports_streaming=True,
                thumbnail=thumb_file,
            )
        except Exception as e:
            logger.error(f"Failed sending review video #{vid_id} to Telegram {chat_id} ({e}). Falling back to text alert.")
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=f"{caption_text}\n\n⚠️ <i>Превью видео не загрузилось в Telegram ({html.escape(str(e)[:80])}), но ролик готов к модерации.</i>",
                    reply_markup=kb,
                    parse_mode="HTML",
                )
            except Exception as e2:
                logger.error(f"Fallback text alert also failed for #{vid_id} to {chat_id}: {e2}")


# --- Bot Polling Lifecycle ---

async def start_bot_polling():
    while True:
        bot = get_bot()
        if not bot:
            logger.info("ℹ️ Bot token not configured, bot_control is idle.")
            return

        # Register clean Russian bot slash commands for quick Telegram menu navigation
        try:
            await bot.set_my_commands([
                BotCommand(command="start", description="Главное меню и Статус"),
                BotCommand(command="status", description="Статус площадок (IG / YT / VK)"),
                BotCommand(command="queue", description="Очередь публикаций"),
                BotCommand(command="reviews", description="Ролики на проверке"),
                BotCommand(command="settings", description="Управление и Автопилот"),
                BotCommand(command="uniquify", description="Режим Уникализатора видео"),
            ])
        except Exception as e:
            logger.warning(f"Failed setting bot commands: {e}")

        logger.info("🤖 Telegram Bot Control started polling...")
        try:
            await dp.start_polling(bot)
            return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"⚠️ Telegram polling interrupted ({e}); restarting in 5s...", exc_info=True)
            await asyncio.sleep(5)
        finally:
            await close_bot()
