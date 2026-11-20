import asyncio
import os
import sys
from pathlib import Path
from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.sessions import StringSession

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

ENV_PATH = PROJECT_ROOT / ".env"
load_dotenv(ENV_PATH)


async def main():
    print("=" * 65)
    print("🔑 TELETHON STRING SESSION GENERATOR FOR RAILWAY / CLOUD")
    print("=" * 65)
    print("Этот скрипт авторизует ваш Telegram-аккаунт один раз локально")
    print("и создаст StringSession для работы на сервере без ввода кода.\n")

    api_id_env = os.getenv("TELEGRAM_API_ID", "").strip()
    api_hash_env = os.getenv("TELEGRAM_API_HASH", "").strip()

    prompt_id = f"Введите TELEGRAM_API_ID [{api_id_env}]: " if api_id_env else "Введите TELEGRAM_API_ID: "
    api_id = input(prompt_id).strip() or api_id_env

    prompt_hash = f"Введите TELEGRAM_API_HASH [{api_hash_env}]: " if api_hash_env else "Введите TELEGRAM_API_HASH: "
    api_hash = input(prompt_hash).strip() or api_hash_env

    if not (api_id and api_hash and api_id.isdigit()):
        print("\n❌ Ошибка: TELEGRAM_API_ID (число) и TELEGRAM_API_HASH обязательны!")
        print("Получить их можно бесплатно на https://my.telegram.org (раздел API development tools)")
        sys.exit(1)

    print("\n⏳ Подключение к Telegram...")
    client = TelegramClient(StringSession(), int(api_id), api_hash)

    # client.start() prompts for phone number and Telegram code in console
    await client.start()

    session_string = client.session.save()
    me = await client.get_me()
    first_name = getattr(me, "first_name", "User")
    phone = getattr(me, "phone", "")

    print("\n" + "=" * 65)
    print(f"🎉 Успешная авторизация! Аккаунт: {first_name} (+{phone})")
    print("=" * 65)
    print("Ваша сессионная строка (TG_SESSION_STRING):\n")
    print(session_string)
    print("\n" + "=" * 65)

    # Option to automatically save into .env
    save_choice = input("Сохранить эту сессию в локальный файл .env? (y/n) [y]: ").strip().lower()
    if save_choice in ("", "y", "yes", "д", "да"):
        existing_lines = []
        if ENV_PATH.exists():
            with open(ENV_PATH, "r", encoding="utf-8") as f:
                existing_lines = f.readlines()

        new_lines = []
        session_written = False
        api_id_written = False
        api_hash_written = False

        for line in existing_lines:
            stripped = line.strip()
            if stripped.startswith("TG_SESSION_STRING="):
                new_lines.append(f"TG_SESSION_STRING={session_string}\n")
                session_written = True
            elif stripped.startswith("TELEGRAM_API_ID="):
                new_lines.append(f"TELEGRAM_API_ID={api_id}\n")
                api_id_written = True
            elif stripped.startswith("TELEGRAM_API_HASH="):
                new_lines.append(f"TELEGRAM_API_HASH={api_hash}\n")
                api_hash_written = True
            else:
                new_lines.append(line)

        if not session_written:
            new_lines.append(f"TG_SESSION_STRING={session_string}\n")
        if not api_id_written:
            new_lines.append(f"TELEGRAM_API_ID={api_id}\n")
        if not api_hash_written:
            new_lines.append(f"TELEGRAM_API_HASH={api_hash}\n")

        with open(ENV_PATH, "w", encoding="utf-8") as f:
            f.writelines(new_lines)

        print("💾 TG_SESSION_STRING успешно сохранена в .env!")

    print("\n👉 Для Railway: добавьте переменную окружения в Dashboard -> Variables:")
    print("   Name:  TG_SESSION_STRING")
    print(f"   Value: {session_string[:25]}... (полную строку выше)")
    print("=" * 65)

    await client.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nОтменено пользователем.")
