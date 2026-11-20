import argparse
import asyncio
import hashlib
import os
import sys
from pathlib import Path
from typing import List, Optional

from telethon import TelegramClient, events
from telethon.tl.types import DocumentAttributeVideo

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import load_config
from modules.database import add_video, get_db_connection, get_video_by_source_key, init_db
from modules.renderer import crop_white_borders_if_needed

SESSION_PATH = PROJECT_ROOT / "data" / "userbot"
RAW_DIR = PROJECT_ROOT / "data" / "raw"
INPUT_LOCAL_DIR = PROJECT_ROOT / "data" / "input_local"

_rr_index = 0


def get_next_account(accounts: List[str]) -> str:
    global _rr_index
    if not accounts:
        return "acc1"
    acc = accounts[_rr_index % len(accounts)]
    _rr_index += 1
    return acc


def is_telethon_configured() -> bool:
    api_id = os.getenv("TELEGRAM_API_ID", "").strip()
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
    return bool(api_id and api_hash and api_id.isdigit())


def get_telethon_client() -> TelegramClient:
    api_id = int(os.getenv("TELEGRAM_API_ID", "0"))
    api_hash = os.getenv("TELEGRAM_API_HASH", "")
    session_string = os.getenv("TG_SESSION_STRING", "").strip()

    if session_string:
        from telethon.sessions import StringSession
        return TelegramClient(StringSession(session_string), api_id, api_hash)

    SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
    return TelegramClient(str(SESSION_PATH), api_id, api_hash)


def scan_input_local() -> int:
    """
    Scans data/input_local/ for manual circle videos.
    Crops white borders if 9:16 and inserts into DB with status 'NEW'.
    """
    init_db()
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    INPUT_LOCAL_DIR.mkdir(parents=True, exist_ok=True)

    cfg = load_config()
    accounts = list(cfg.get("accounts", {}).keys()) or ["acc1"]

    count = 0
    for ext in ("*.mp4", "*.mov"):
        for filepath in INPUT_LOCAL_DIR.glob(ext):
            try:
                # Compute hash for unique key
                with open(filepath, "rb") as f:
                    file_hash = hashlib.sha256(f.read(65536)).hexdigest()[:16]

                source_key = f"local_{file_hash}"
                existing = get_video_by_source_key(source_key)
                if existing:
                    continue

                # Preprocess: crop white borders if needed
                processed_path = crop_white_borders_if_needed(filepath, temp_dir=RAW_DIR)
                target_raw = RAW_DIR / f"{source_key}_{filepath.name}"

                if processed_path != filepath and processed_path.exists():
                    processed_path.rename(target_raw)
                else:
                    import shutil
                    shutil.copy2(filepath, target_raw)

                assigned_acc = get_next_account(accounts)
                vid_id = add_video(
                    source_key=source_key,
                    raw_path=str(target_raw),
                    account_name=assigned_acc,
                    status="NEW",
                )
                if vid_id:
                    print(f"📥 [Input Local] Added video {filepath.name} -> ID {vid_id} (assigned to {assigned_acc})")
                    count += 1
            except Exception as e:
                print(f"⚠️ Error processing {filepath}: {e}")

    return count


async def download_video_note(message, channel_id: int, accounts: List[str]) -> Optional[int]:
    """Helper to download a video note message from Telethon."""
    try:
        # Check duration (6..58s)
        duration = 0
        if message.document:
            for attr in message.document.attributes:
                if isinstance(attr, DocumentAttributeVideo):
                    duration = attr.duration
                    break

        if not (6 <= duration <= 58):
            print(f"⏩ Skipped note from {channel_id}:{message.id} — duration {duration}s not in 6..58s")
            return None

        source_key = f"tg_{channel_id}_{message.id}"
        if get_video_by_source_key(source_key):
            return None

        RAW_DIR.mkdir(parents=True, exist_ok=True)
        raw_path = RAW_DIR / f"{source_key}.mp4"

        print(f"⬇️ Downloading video note from {channel_id}:{message.id} ({duration}s)...")
        await message.download_media(file=str(raw_path))

        assigned_acc = get_next_account(accounts)
        vid_id = add_video(
            source_key=source_key,
            raw_path=str(raw_path),
            account_name=assigned_acc,
            status="NEW",
        )
        print(f"✅ Downloaded {source_key} -> ID {vid_id} (assigned to {assigned_acc})")
        return vid_id
    except Exception as e:
        print(f"⚠️ Error downloading message {message.id}: {e}")
        return None


async def run_backfill(limit: int = 50):
    """Backfills up to `limit` historical video notes from monitored channels."""
    if not is_telethon_configured():
        print("❌ Telethon is not configured in .env (TELEGRAM_API_ID, TELEGRAM_API_HASH)")
        return

    init_db()
    cfg = load_config()
    channels = cfg.get("telegram", {}).get("channels", [])
    accounts = list(cfg.get("accounts", {}).keys()) or ["acc1"]

    if not channels:
        print("⚠️ No channels configured in config.yaml (telegram.channels)")
        return

    client = get_telethon_client()
    await client.start()
    print(f"🚀 Starting backfill (target: {limit} video notes from {len(channels)} channels)...")

    total_downloaded = 0
    for ch in channels:
        if total_downloaded >= limit:
            break
        print(f"🔍 Scanning channel: {ch}")
        try:
            entity = await client.get_entity(ch)
            channel_id = entity.id

            async for msg in client.iter_messages(entity, limit=limit * 2):
                if total_downloaded >= limit:
                    break
                if msg.video_note:
                    vid_id = await download_video_note(msg, channel_id, accounts)
                    if vid_id:
                        total_downloaded += 1
        except Exception as e:
            print(f"⚠️ Error accessing channel {ch}: {e}")

    print(f"🎉 Backfill finished: {total_downloaded} new video notes downloaded.")
    await client.disconnect()


async def start_collector_userbot():
    """Starts continuous real-time listening for new video notes."""
    if not is_telethon_configured():
        print("ℹ️ Telethon keys not configured, collector userbot is idle.")
        return

    init_db()
    cfg = load_config()
    channels = cfg.get("telegram", {}).get("channels", [])
    accounts = list(cfg.get("accounts", {}).keys()) or ["acc1"]

    client = get_telethon_client()
    await client.start()
    print(f"📡 Telethon Collector userbot listening to {len(channels)} channels in real-time...")

    @client.on(events.NewMessage(chats=channels))
    async def handler(event):
        if event.message.video_note:
            channel_id = event.chat_id
            await download_video_note(event.message, channel_id, accounts)

    await client.run_until_disconnected()


def main():
    parser = argparse.ArgumentParser(description="Collector for Reels Factory.")
    parser.add_argument("--backfill", type=int, default=0, help="Download N historical video notes")
    parser.add_argument("--scan-local", action="store_true", help="Scan data/input_local/ directory")
    args = parser.parse_args()

    if args.scan_local:
        count = scan_input_local()
        print(f"Local scan complete: {count} new videos queued.")
        return

    if args.backfill > 0:
        asyncio.run(run_backfill(limit=args.backfill))
    else:
        # Default: scan local first, then start real-time listener if configured
        scan_input_local()
        if is_telethon_configured():
            asyncio.run(start_collector_userbot())
        else:
            print("Telethon is not configured. Run with --scan-local or configure TELEGRAM_API_ID/HASH in .env.")


if __name__ == "__main__":
    main()
