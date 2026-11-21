import asyncio
import html
import os
from pathlib import Path
from typing import Optional

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from modules.config import PROJECT_ROOT, get_logger, load_config, save_config
from modules.database import (
    get_account_state,
    get_db_connection,
    get_video_by_id,
    init_db,
    set_account_paused,
    update_video,
)
from modules.publisher import schedule_video_time

logger = get_logger("bot_control")
dp = Dispatcher()


def is_admin(user_id: int) -> bool:
    admin_id_str = os.getenv("ADMIN_CHAT_ID", "").strip()
    if not admin_id_str or not admin_id_str.isdigit():
        return False
    return user_id == int(admin_id_str)


def is_bot_configured() -> bool:
    token = os.getenv("BOT_TOKEN", "").strip()
    admin_id = os.getenv("ADMIN_CHAT_ID", "").strip()
    return bool(token and admin_id)


def get_bot() -> Optional[Bot]:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        return None
    return Bot(token=token)


def get_status_text() -> str:
    """Formats farm queue and account status text in HTML mode with proper escaping."""
    init_db()
    with get_db_connection() as conn:
        rows = conn.execute("SELECT status, count(*) as cnt FROM videos GROUP BY status").fetchall()
        status_counts = {r["status"]: r["cnt"] for r in rows}
        acc_rows = conn.execute("SELECT * FROM accounts_state").fetchall()

    cfg = load_config()
    autopilot = cfg.get("telegram", {}).get("autopilot", False)

    mode_text = "Автопилот ⚡" if autopilot else "Ручная модерация 🛡️"
    msg = (
        f"📊 <b>Статус Reels Factory</b>\n"
        f"Режим: <code>{html.escape(mode_text)}</code>\n\n"
        f"• Новых (NEW): <code>{status_counts.get('NEW', 0)}</code>\n"
        f"• На проверке (NEEDS_REVIEW): <code>{status_counts.get('NEEDS_REVIEW', 0)}</code>\n"
        f"• В очереди (APPROVED): <code>{status_counts.get('APPROVED', 0)}</code>\n"
        f"• Опубликовано (POSTED): <code>{status_counts.get('POSTED', 0)}</code>\n"
        f"• Отклонено/Ошибки: <code>{status_counts.get('REJECTED', 0) + status_counts.get('FAILED', 0)}</code>\n\n"
        f"👥 <b>Аккаунты:</b>\n"
    )

    for a in acc_rows:
        acc_name = html.escape(str(a["account_name"]))
        state_icon = "⏸️ Пауза" if a["is_paused"] else "✅ Активен"
        msg += f"- <code>{acc_name}</code>: {state_icon}\n"

    return msg


@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Доступ запрещён.")
        return
    await message.answer(
        "👋 <b>Reels Factory Control Bot</b>\n\n"
        "Команды управления:\n"
        "📊 <code>/status</code> — статистика очереди и аккаунтов\n"
        "⚡ <code>/autopilot on</code> или <code>/autopilot off</code> — режим автопостинга\n"
        "⏸️ <code>/pause &lt;acc&gt;</code> — приостановить постинг аккаунта\n"
        "▶️ <code>/resume &lt;acc&gt;</code> — возобновить постинг аккаунта\n"
        "📥 <code>/backfill &lt;N&gt;</code> — скачать N кружков из каналов\n",
        parse_mode="HTML",
    )


@dp.message(Command("status"))
async def cmd_status(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    try:
        msg = get_status_text()
        await message.answer(msg, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in /status command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка получения статуса: {html.escape(str(e))}", parse_mode="HTML")


@dp.message(Command("autopilot"))
async def cmd_autopilot(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    try:
        parts = message.text.strip().split()
        if len(parts) < 2 or parts[1].lower() not in ("on", "off"):
            await message.answer("Используйте: <code>/autopilot on</code> или <code>/autopilot off</code>", parse_mode="HTML")
            return

        val = parts[1].lower() == "on"
        cfg = load_config()
        cfg.setdefault("telegram", {})["autopilot"] = val
        cfg["autopilot"] = val
        save_config(cfg)

        status_str = "ВКЛЮЧЁН" if val else "ВЫКЛЮЧЕН"
        await message.answer(f"⚡ Режим автопилота: <code>{status_str}</code>", parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in /autopilot command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка настройки автопилота: {html.escape(str(e))}", parse_mode="HTML")


@dp.message(Command("pause"))
async def cmd_pause(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    try:
        parts = message.text.strip().split()
        if len(parts) < 2:
            await message.answer("Используйте: <code>/pause &lt;acc_name&gt;</code>", parse_mode="HTML")
            return

        acc = parts[1]
        set_account_paused(acc, True, reason="Manual pause from bot")
        await message.answer(f"⏸️ Аккаунт <code>{html.escape(acc)}</code> поставлен на паузу.", parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in /pause command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка паузы: {html.escape(str(e))}", parse_mode="HTML")


@dp.message(Command("resume"))
async def cmd_resume(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    try:
        parts = message.text.strip().split()
        if len(parts) < 2:
            await message.answer("Используйте: <code>/resume &lt;acc_name&gt;</code>", parse_mode="HTML")
            return

        acc = parts[1]
        set_account_paused(acc, False)
        await message.answer(f"▶️ Аккаунт <code>{html.escape(acc)}</code> возобновлён.", parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in /resume command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка возобновления: {html.escape(str(e))}", parse_mode="HTML")


@dp.message(Command("backfill"))
async def cmd_backfill(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    try:
        parts = message.text.strip().split()
        limit = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 20

        from modules.collector import run_backfill
        await message.answer(f"📥 Запускаю загрузку {limit} кружков из Telegram...", parse_mode="HTML")
        asyncio.create_task(run_backfill(limit=limit))
    except Exception as e:
        logger.error(f"Error in /backfill command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка запуска backfill: {html.escape(str(e))}", parse_mode="HTML")


@dp.callback_query(F.data.startswith("approve_"))
async def cb_approve(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    try:
        vid_id = int(callback.data.split("_")[1])
        vid = get_video_by_id(vid_id)
        if not vid:
            await callback.answer("Ролик не найден.")
            return

        cfg = load_config()
        acc_name = vid.get("account_name", "acc1")
        sched_time = schedule_video_time(acc_name, cfg)
        update_video(vid_id, status="APPROVED", scheduled_at=sched_time)

        old_caption = html.escape(callback.message.caption or "")
        await callback.message.edit_caption(
            caption=f"{old_caption}\n\n✅ <b>ОДОБРЕНО</b> (в очереди на {html.escape(str(sched_time))})",
            parse_mode="HTML",
        )
        await callback.answer("Ролик одобрен и поставлен в очередь.")
    except Exception as e:
        logger.error(f"Error in cb_approve: {e}", exc_info=True)
        await callback.answer(f"Ошибка: {e}")


@dp.callback_query(F.data.startswith("reject_"))
async def cb_reject(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    try:
        vid_id = int(callback.data.split("_")[1])
        update_video(vid_id, status="REJECTED")

        old_caption = html.escape(callback.message.caption or "")
        await callback.message.edit_caption(
            caption=f"{old_caption}\n\n❌ <b>ОТКЛОНЕНО И УДАЛЕНО</b>",
            parse_mode="HTML",
        )
        await callback.answer("Ролик отклонён.")
    except Exception as e:
        logger.error(f"Error in cb_reject: {e}", exc_info=True)
        await callback.answer(f"Ошибка: {e}")


@dp.callback_query(F.data.startswith("rerender_"))
async def cb_rerender(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    try:
        vid_id = int(callback.data.split("_")[1])
        update_video(vid_id, status="NEW")

        old_caption = html.escape(callback.message.caption or "")
        await callback.message.edit_caption(
            caption=f"{old_caption}\n\n🔄 <b>ОТПРАВЛЕН НА ПЕРЕРЕНДЕР</b>",
            parse_mode="HTML",
        )
        await callback.answer("Ролик отправлен на повторный рендер.")
    except Exception as e:
        logger.error(f"Error in cb_rerender: {e}", exc_info=True)
        await callback.answer(f"Ошибка: {e}")


async def send_video_for_review(bot: Bot, video_record: dict):
    """Sends rendered video note to admin with action buttons."""
    admin_id = int(os.getenv("ADMIN_CHAT_ID", "0"))
    if not admin_id:
        return

    rendered_path = Path(video_record["rendered_path"])
    if not rendered_path.exists():
        return

    vid_id = video_record["id"]
    acc = video_record.get("account_name", "acc1")
    caption = video_record.get("caption", "")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ В очередь", callback_data=f"approve_{vid_id}"),
                InlineKeyboardButton(text="❌ Удалить", callback_data=f"reject_{vid_id}"),
            ],
            [
                InlineKeyboardButton(text="🔄 Перерендерить", callback_data=f"rerender_{vid_id}"),
            ],
        ]
    )

    caption_text = (
        f"🎬 <b>Новый Reel готов к проверке</b>\n"
        f"Профиль: <code>{html.escape(str(acc))}</code> (ID #{vid_id})\n"
        f"Подпись: {html.escape(str(caption))}\n"
    )

    video_file = FSInputFile(str(rendered_path))
    await bot.send_video(
        chat_id=admin_id,
        video=video_file,
        caption=caption_text,
        reply_markup=kb,
        parse_mode="HTML",
    )


async def start_bot_polling():
    bot = get_bot()
    if not bot:
        logger.info("ℹ️ Bot token not configured, bot_control is idle.")
        return
    logger.info("🤖 Telegram Bot Control started polling...")
    await dp.start_polling(bot)
