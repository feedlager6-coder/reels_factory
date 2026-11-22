import asyncio
import html
import os
import re
import subprocess
from pathlib import Path
from typing import Dict, Optional

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from modules.config import PROJECT_ROOT, get_ffmpeg_bin, get_logger, load_config, save_config
from modules.database import (
    add_video,
    exists_source_key,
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
RAW_DIR = PROJECT_ROOT / "data" / "raw"
user_waiting_caption: Dict[int, int] = {}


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
        "📥 <code>/collect</code> — запустить сбор кружков из Telegram-каналов\n\n"
        "💡 <b>Приём кружков:</b> просто перешлите сюда кружок (video_note) или короткое видео из любого канала или чата, и оно сразу отправится в рендер!",
        parse_mode="HTML",
    )


@dp.message(Command("collect"))
async def cmd_collect(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    try:
        await message.answer("📥 Запускаю сбор новых кружков из настроенных Telegram-каналов...")
        from modules.collector import collect_from_all_channels
        count = await asyncio.to_thread(collect_from_all_channels)
        await message.answer(f"✅ Сбор завершён. Добавлено новых кружков: <b>{count}</b>", parse_mode="HTML")
    except Exception as e:
        logger.error(f"Error in /collect command: {e}", exc_info=True)
        await message.answer(f"⚠️ Ошибка запуска сбора: {html.escape(str(e))}", parse_mode="HTML")


@dp.message(F.video_note)
async def handle_forwarded_circle(message: types.Message):
    """Handles forwarded or sent Telegram round video notes (video_note)."""
    if not is_admin(message.from_user.id):
        return

    vn = message.video_note
    if not vn:
        return

    dur = vn.duration
    if dur < 4 or dur > 60:
        await message.reply(f"⚠️ Длительность {dur}с вне лимита (4–60с).")
        return

    source_key = f"fwd_{vn.file_unique_id}"
    if exists_source_key(source_key):
        await message.reply("♻️ Этот кружок уже был в базе (дубликат пропущен).")
        return

    dest = RAW_DIR / f"{source_key}.mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    await message.bot.download(vn, destination=dest)

    from modules.collector import pick_next_account
    cfg = load_config()
    account_name = pick_next_account(cfg)
    user_caption = message.caption.strip() if message.caption else None
    vid_id = add_video(
        source_key=source_key,
        account_name=account_name,
        raw_path=str(dest),
        caption=user_caption,
        duration=float(dur),
    )
    await message.reply(
        f"✅ Кружок <b>#{vid_id}</b> принят для профиля <code>{html.escape(account_name)}</code> ({dur}с). Отправлен в рендер!",
        parse_mode="HTML",
    )


@dp.message(F.video)
async def handle_forwarded_video(message: types.Message):
    """Handles forwarded short videos (e.g. cropped square clips)."""
    if not is_admin(message.from_user.id):
        return

    v = message.video
    if not v:
        return

    dur = v.duration
    if dur < 4 or dur > 60:
        await message.reply(f"⚠️ Длительность {dur}с вне лимита (4–60с).")
        return

    source_key = f"fwd_{v.file_unique_id}"
    if exists_source_key(source_key):
        await message.reply("♻️ Это видео уже было в базе (дубликат пропущен).")
        return

    dest = RAW_DIR / f"{source_key}.mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    await message.bot.download(v, destination=dest)

    # Preprocess: crop white borders if 9:16
    try:
        from modules.renderer import crop_white_borders_if_needed
        processed = crop_white_borders_if_needed(dest, temp_dir=RAW_DIR)
        if processed != dest and processed.exists():
            processed.rename(dest)
    except Exception as e:
        logger.warning(f"Error checking white borders on video: {e}")

    from modules.collector import pick_next_account
    cfg = load_config()
    account_name = pick_next_account(cfg)
    user_caption = message.caption.strip() if message.caption else None
    vid_id = add_video(
        source_key=source_key,
        account_name=account_name,
        raw_path=str(dest),
        caption=user_caption,
        duration=float(dur),
    )
    await message.reply(
        f"✅ Видео <b>#{vid_id}</b> принято для профиля <code>{html.escape(account_name)}</code> ({dur}с). Отправлено в рендер!",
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


@dp.callback_query(F.data.startswith("edit_cap_"))
async def cb_edit_caption(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    try:
        vid_id = int(callback.data.split("_")[2])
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
        await callback.answer(f"Ошибка: {e}")


@dp.callback_query(F.data.startswith("cancel_cap_"))
async def cb_cancel_caption(callback: types.CallbackQuery):
    user_waiting_caption.pop(callback.from_user.id, None)
    try:
        await callback.message.edit_text("❌ Изменение описания отменено.")
    except Exception:
        pass
    await callback.answer("Отменено.")


@dp.message(Command("set_caption"))
async def cmd_set_caption(message: types.Message):
    """Allows setting caption via command: /set_caption <id> <text>"""
    if not is_admin(message.from_user.id):
        return

    parts = message.text.strip().split(maxsplit=2)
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
        f"<i>{html.escape(new_caption)}</i>\n\n"
        f"Нажмите «✅ В очередь» на сообщении с роликом, чтобы подтвердить.",
        parse_mode="HTML",
    )


@dp.message(F.text & ~F.text.startswith("/"))
async def handle_user_text(message: types.Message):
    """Handles text for changing captions (either after pressing button or replying to review video)."""
    if not is_admin(message.from_user.id):
        return

    user_id = message.from_user.id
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
                    f"Подпись: {html.escape(str(new_caption))}\n\n"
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
            f"<i>{html.escape(new_caption)}</i>\n\n"
            f"Нажмите «✅ В очередь» на сообщении с роликом для публикации.",
            parse_mode="HTML",
        )


async def send_video_for_review(bot: Bot, video_record: dict):
    """Sends rendered video note to admin with action buttons and Instagram Reels metadata."""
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
                InlineKeyboardButton(text="✏️ Изменить описание", callback_data=f"edit_cap_{vid_id}"),
            ],
            [
                InlineKeyboardButton(text="🔄 Перерендерить", callback_data=f"rerender_{vid_id}"),
                InlineKeyboardButton(text="❌ Удалить", callback_data=f"reject_{vid_id}"),
            ],
        ]
    )

    caption_text = (
        f"🎬 <b>Новый Reel готов к проверке</b>\n"
        f"Профиль: <code>{html.escape(str(acc))}</code> (ID #{vid_id})\n"
        f"Подпись: {html.escape(str(caption))}\n\n"
        f"<i>💡 Чтобы сменить описание, нажмите «✏️ Изменить описание» или просто ответьте на это видео текстом.</i>"
    )

    # Generate crisp vertical 9:16 thumbnail (360x640) for perfect Telegram mobile presentation
    thumb_path = rendered_path.with_suffix(".thumb.jpg")
    if not thumb_path.exists():
        try:
            subprocess.run(
                [
                    get_ffmpeg_bin(), "-y",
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
            )
        except Exception as e:
            logger.warning(f"Failed to generate thumbnail for {rendered_path}: {e}")

    video_file = FSInputFile(str(rendered_path))
    thumb_file = FSInputFile(str(thumb_path)) if thumb_path.exists() else None

    await bot.send_video(
        chat_id=admin_id,
        video=video_file,
        caption=caption_text,
        reply_markup=kb,
        parse_mode="HTML",
        width=1080,
        height=1920,
        supports_streaming=True,
        thumbnail=thumb_file,
    )


async def start_bot_polling():
    bot = get_bot()
    if not bot:
        logger.info("ℹ️ Bot token not configured, bot_control is idle.")
        return
    logger.info("🤖 Telegram Bot Control started polling...")
    await dp.start_polling(bot)
