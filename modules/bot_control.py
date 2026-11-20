import asyncio
import os
from pathlib import Path
from typing import Optional

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup
import yaml

from modules.config import PROJECT_ROOT, load_config
from modules.database import (
    get_account_state,
    get_db_connection,
    get_video_by_id,
    init_db,
    set_account_paused,
    update_video,
)
from modules.publisher import schedule_video_time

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


@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Доступ запрещён.")
        return
    await message.answer(
        "👋 **Reels Factory Control Bot**\n\n"
        "Команды управления:\n"
        "📊 `/status` — статистика очереди и аккаунтов\n"
        "⚡ `/autopilot on` или `/autopilot off` — режим автопостинга\n"
        "⏸️ `/pause <acc>` — приостановить постинг аккаунта\n"
        "▶️ `/resume <acc>` — возобновить постинг аккаунта\n"
        "📥 `/backfill <N>` — скачать N кружков из каналов\n",
        parse_mode="Markdown",
    )


@dp.message(Command("status"))
async def cmd_status(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    init_db()
    with get_db_connection() as conn:
        rows = conn.execute("SELECT status, count(*) as cnt FROM videos GROUP BY status").fetchall()
        status_counts = {r["status"]: r["cnt"] for r in rows}

        acc_rows = conn.execute("SELECT * FROM accounts_state").fetchall()

    cfg = load_config()
    autopilot = cfg.get("telegram", {}).get("autopilot", False)

    msg = (
        f"📊 **Статус Reels Factory**\n"
        f"Режим: `{'Автопилот ⚡' if autopilot else 'Ручная модерация 🛡️'}`\n\n"
        f"• Новых (NEW): `{status_counts.get('NEW', 0)}`\n"
        f"• На проверке (NEEDS_REVIEW): `{status_counts.get('NEEDS_REVIEW', 0)}`\n"
        f"• В очереди (APPROVED): `{status_counts.get('APPROVED', 0)}`\n"
        f"• Опубликовано (POSTED): `{status_counts.get('POSTED', 0)}`\n"
        f"• Отклонено/Ошибки: `{status_counts.get('REJECTED', 0) + status_counts.get('FAILED', 0)}`\n\n"
        f"👥 **Аккаунты:**\n"
    )

    for a in acc_rows:
        state_icon = "⏸️ Пауза" if a["is_paused"] else "✅ Активен"
        msg += f"- `{a['account_name']}`: {state_icon}\n"

    await message.answer(msg, parse_mode="Markdown")


@dp.message(Command("autopilot"))
async def cmd_autopilot(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.strip().split()
    if len(parts) < 2 or parts[1].lower() not in ("on", "off"):
        await message.answer("Используйте: `/autopilot on` или `/autopilot off`", parse_mode="Markdown")
        return

    val = parts[1].lower() == "on"
    cfg = load_config()
    cfg.setdefault("telegram", {})["autopilot"] = val
    with open(PROJECT_ROOT / "config.yaml", "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)

    await message.answer(f"⚡ Режим автопилота: `{'ВКЛЮЧЁН' if val else 'ВЫКЛЮЧЕН'}`", parse_mode="Markdown")


@dp.message(Command("pause"))
async def cmd_pause(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.strip().split()
    if len(parts) < 2:
        await message.answer("Используйте: `/pause <acc_name>`", parse_mode="Markdown")
        return

    acc = parts[1]
    set_account_paused(acc, True, reason="Manual pause from bot")
    await message.answer(f"⏸️ Аккаунт `{acc}` поставлен на паузу.", parse_mode="Markdown")


@dp.message(Command("resume"))
async def cmd_resume(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.strip().split()
    if len(parts) < 2:
        await message.answer("Используйте: `/resume <acc_name>`", parse_mode="Markdown")
        return

    acc = parts[1]
    set_account_paused(acc, False)
    await message.answer(f"▶️ Аккаунт `{acc}` возобновлён.", parse_mode="Markdown")


@dp.message(Command("backfill"))
async def cmd_backfill(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.strip().split()
    limit = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 20

    from modules.collector import run_backfill
    await message.answer(f"📥 Запускаю загрузку {limit} кружков из Telegram...")
    asyncio.create_task(run_backfill(limit=limit))


@dp.callback_query(F.data.startswith("approve_"))
async def cb_approve(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    vid_id = int(callback.data.split("_")[1])
    vid = get_video_by_id(vid_id)
    if not vid:
        await callback.answer("Ролик не найден.")
        return

    cfg = load_config()
    acc_name = vid.get("account_name", "acc1")
    sched_time = schedule_video_time(acc_name, cfg)
    update_video(vid_id, status="APPROVED", scheduled_at=sched_time)

    await callback.message.edit_caption(
        caption=f"{callback.message.caption or ''}\n\n✅ **ОДОБРЕНО** (в очереди на {sched_time})",
        parse_mode="Markdown",
    )
    await callback.answer("Ролик одобрен и поставлен в очередь.")


@dp.callback_query(F.data.startswith("reject_"))
async def cb_reject(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    vid_id = int(callback.data.split("_")[1])
    update_video(vid_id, status="REJECTED")

    await callback.message.edit_caption(
        caption=f"{callback.message.caption or ''}\n\n❌ **ОТКЛОНЕНО И УДАЛЕНО**",
        parse_mode="Markdown",
    )
    await callback.answer("Ролик отклонён.")


@dp.callback_query(F.data.startswith("rerender_"))
async def cb_rerender(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    vid_id = int(callback.data.split("_")[1])
    update_video(vid_id, status="NEW")

    await callback.message.edit_caption(
        caption=f"{callback.message.caption or ''}\n\n🔄 **ОТПРАВЛЕН НА ПЕРЕРЕНДЕР**",
        parse_mode="Markdown",
    )
    await callback.answer("Ролик отправлен на повторный рендер.")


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
        f"🎬 **Новый Reel готов к проверке**\n"
        f"Профиль: `{acc}` (ID #{vid_id})\n"
        f"Подпись: {caption}\n"
    )

    video_file = FSInputFile(str(rendered_path))
    await bot.send_video(
        chat_id=admin_id,
        video=video_file,
        caption=caption_text,
        reply_markup=kb,
        parse_mode="Markdown",
    )


async def start_bot_polling():
    bot = get_bot()
    if not bot:
        print("ℹ️ Bot token not configured, bot_control is idle.")
        return
    print("🤖 Telegram Bot Control started polling...")
    await dp.start_polling(bot)
