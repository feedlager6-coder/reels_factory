import argparse
import asyncio
import hashlib
import html
import logging
import os
import re
import shutil
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from bs4 import BeautifulSoup

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import (
    get_account_platform,
    get_distribution_mode,
    get_logger,
    load_config,
)
from modules.database import (
    add_video,
    compute_file_sha256,
    count_active_queue,
    exists_content_hash,
    exists_source_key,
    get_account_state,
    get_active_queue_snapshot,
    get_channel_cursor,
    get_paused_account_names,
    get_queue_counts_by_account,
    init_db,
    mark_source_seen,
    update_channel_cursor,
)
from modules.renderer import crop_white_borders_if_needed

_ORIG_COUNT_ACTIVE_QUEUE = count_active_queue

logger = get_logger("collector")

RAW_DIR = PROJECT_ROOT / "data" / "raw"
INPUT_LOCAL_DIR = PROJECT_ROOT / "data" / "input_local"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

_rr_index = 0
_channel_rr_index = 0
_platform_rr_indices: Dict[str, int] = {}
_COLLECTOR_LOCK = threading.RLock()


def is_account_configured(account_name: str, cfg: Dict[str, Any]) -> bool:
    """Checks whether the account is not paused and has valid credentials for its platform (IG / VK / YouTube)."""
    acc_state = get_account_state(account_name)
    if acc_state and acc_state.get("is_paused"):
        return False

    sanitized = account_name.upper().replace(".", "_").replace("-", "_")
    all_accounts = (cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}
    raw_acc_dict = all_accounts.get(account_name)
    acc_dict = raw_acc_dict if isinstance(raw_acc_dict, dict) else {}
    if str(acc_dict.get("delivery_mode", "api")).strip().lower() == "manual_tg":
        return True
    creds = acc_dict.get("credentials") if isinstance(acc_dict.get("credentials"), dict) else {}
    platform = get_account_platform(account_name, cfg)

    if platform == "vk":
        vk_accs = [a for a in all_accounts.keys() if get_account_platform(a, cfg) == "vk"]
        vk_token = (
            os.getenv(f"VK_{account_name.upper()}_ACCESS_TOKEN")
            or os.getenv(f"VK_{sanitized}_ACCESS_TOKEN")
            or str(acc_dict.get("vk_access_token", "")).strip()
            or str(creds.get("vk_access_token", "")).strip()
            or (os.getenv("VK_ACCESS_TOKEN", "").strip() if len(vk_accs) <= 1 else "")
        )
        return bool(vk_token)

    if platform == "youtube":
        yt_accs = [a for a in all_accounts.keys() if get_account_platform(a, cfg) == "youtube"]
        client_id = (
            os.getenv(f"YT_{account_name.upper()}_CLIENT_ID")
            or os.getenv(f"YT_{sanitized}_CLIENT_ID")
            or str(acc_dict.get("yt_client_id", "")).strip()
            or str(creds.get("yt_client_id", "")).strip()
            or os.getenv("YT_CLIENT_ID", "").strip()
        )
        client_secret = (
            os.getenv(f"YT_{account_name.upper()}_CLIENT_SECRET")
            or os.getenv(f"YT_{sanitized}_CLIENT_SECRET")
            or str(acc_dict.get("yt_client_secret", "")).strip()
            or str(creds.get("yt_client_secret", "")).strip()
            or os.getenv("YT_CLIENT_SECRET", "").strip()
        )
        refresh_token = (
            os.getenv(f"YT_{account_name.upper()}_REFRESH_TOKEN")
            or os.getenv(f"YT_{sanitized}_REFRESH_TOKEN")
            or str(acc_dict.get("yt_refresh_token", "")).strip()
            or str(creds.get("yt_refresh_token", "")).strip()
            or (os.getenv("YT_REFRESH_TOKEN", "").strip() if len(yt_accs) <= 1 else "")
        )
        return bool(client_id and client_secret and refresh_token)

    # Instagram default
    ig_accs = [a for a in all_accounts.keys() if get_account_platform(a, cfg) == "instagram"]
    ig_user_id = (
        os.getenv(f"IG_{account_name.upper()}_USER_ID")
        or os.getenv(f"IG_{sanitized}_USER_ID")
        or str(acc_dict.get("instagram_account_id", "")).strip()
        or str(acc_dict.get("ig_user_id", "")).strip()
        or str(creds.get("ig_user_id", "")).strip()
        or (os.getenv("IG_USER_ID", "").strip() if len(ig_accs) <= 1 else "")
    )
    access_token = (
        (acc_state.get("access_token") if acc_state else "")
        or os.getenv(f"IG_{account_name.upper()}_ACCESS_TOKEN")
        or os.getenv(f"IG_{sanitized}_ACCESS_TOKEN")
        or str(acc_dict.get("access_token", "")).strip()
        or str(creds.get("access_token", "")).strip()
        or (os.getenv("IG_ACCESS_TOKEN", "").strip() if len(ig_accs) <= 1 else "")
    )
    return bool(ig_user_id and access_token)


def pick_next_account(cfg: Optional[Dict[str, Any]] = None) -> str:
    """
    Returns next ready account name in round-robin order across all platforms.
    Strictly filters out accounts that are paused or missing credentials.
    If no accounts are ready yet, falls back to the primary account.
    """
    global _rr_index
    if cfg is None:
        cfg = load_config()
    all_accounts = list(((cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}).keys()) or ["acc1"]
    ready_accounts = [acc for acc in all_accounts if is_account_configured(acc, cfg)]
    target_pool = ready_accounts if ready_accounts else all_accounts
    with _COLLECTOR_LOCK:
        acc = target_pool[_rr_index % len(target_pool)]
        _rr_index += 1
    return acc


def pick_accounts_for_distribution(cfg: Optional[Dict[str, Any]] = None) -> List[str]:
    """
    Returns target accounts for an incoming video according to distribution_mode:
    - 'round_robin': [single next ready account]
    - 'crosspost_platforms': [1 ready account per active platform (IG + VK + YT)]
    """
    if cfg is None:
        cfg = load_config()
    mode = get_distribution_mode(cfg)
    if mode != "crosspost_platforms":
        return [pick_next_account(cfg)]

    all_accounts = list(((cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}).keys()) or ["acc1"]
    ready_accounts = [acc for acc in all_accounts if is_account_configured(acc, cfg)]
    pool = ready_accounts if ready_accounts else all_accounts

    by_platform: Dict[str, List[str]] = {}
    for acc in pool:
        plat = get_account_platform(acc, cfg)
        by_platform.setdefault(plat, []).append(acc)

    chosen: List[str] = []
    with _COLLECTOR_LOCK:
        for plat, accs in by_platform.items():
            idx = _platform_rr_indices.get(plat, 0)
            chosen.append(accs[idx % len(accs)])
            _platform_rr_indices[plat] = idx + 1
    return chosen or [pick_next_account(cfg)]


def normalize_channel(raw: str) -> str:
    """Cleans '@channel', 'https://t.me/s/channel', or 'https://t.me/+invite' into a canonical identifier."""
    s = raw.strip()
    s = re.sub(r"^https?://(t\.me|telegram\.me)/(s/)?", "", s)
    if s.startswith("joinchat/"):
        s = "+" + s.removeprefix("joinchat/")
    s = s.lstrip("@").split("/")[0].split("?")[0].strip()
    # Keep case sensitivity for private +invite hashes; lowercase public usernames to avoid dupes
    if s and not s.startswith("+"):
        s = s.lower()
    return s


def is_telethon_configured() -> bool:
    """Returns True if TELEGRAM_API_ID, TELEGRAM_API_HASH, and TG_SESSION_STRING are all configured."""
    api_id = os.getenv("TELEGRAM_API_ID", "").strip()
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
    session_str = os.getenv("TG_SESSION_STRING", "").strip()
    return bool(api_id.isdigit() and api_hash and session_str)


def _is_private_channel_id(ch: str) -> bool:
    """Returns True if identifier is a private invite hash (+...) or numeric chat ID (-100...)."""
    return bool(ch and (ch.startswith("+") or ch.lstrip("-").isdigit()))


def parse_duration_sec(text: str) -> Optional[int]:
    """Parses duration string like '0:15' or '1:02' into seconds."""
    if not text:
        return None
    parts = text.strip().split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    except ValueError:
        return None
    return None


def fetch_channel_page(channel: str, before_id: Optional[int] = None) -> Dict[str, Any]:
    """
    Scrapes https://t.me/s/{channel} (or ?before={before_id}) and extracts
    round videos (video_note) with their post_id, mp4 URL and duration.
    """
    ch = normalize_channel(channel)
    if _is_private_channel_id(ch):
        return {"channel": ch, "items": [], "min_id": None, "max_id": None, "empty": True}

    url = f"https://t.me/s/{ch}"
    if before_id and before_id > 0:
        url += f"?before={before_id}"

    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    messages = soup.select("div.tgme_widget_message[data-post]")
    if not messages:
        # Either private channel (no web preview) or end of history
        return {"channel": ch, "items": [], "min_id": None, "max_id": None, "empty": True}

    all_ids: List[int] = []
    items: List[Dict[str, Any]] = []

    for msg in messages:
        data_post = msg.get("data-post", "")
        if "/" not in data_post:
            continue
        try:
            msg_id = int(data_post.rsplit("/", 1)[1])
        except ValueError:
            continue
        all_ids.append(msg_id)

        # Look specifically for Telegram round videos (video_note)
        video_el = msg.select_one("video.tgme_widget_message_roundvideo")
        if not video_el:
            continue

        video_url = video_el.get("src")
        if not video_url:
            source_el = video_el.find("source")
            if source_el:
                video_url = source_el.get("src")
        if not video_url:
            continue

        dur_el = msg.select_one("time.tgme_widget_message_roundvideo_duration")
        duration = parse_duration_sec(dur_el.get_text(strip=True)) if dur_el else None

        items.append({
            "channel": ch,
            "msg_id": msg_id,
            "source_key": f"tg_{ch}_{msg_id}",
            "video_url": video_url,
            "duration": duration,
        })

    return {
        "channel": ch,
        "items": items,
        "min_id": min(all_ids) if all_ids else None,
        "max_id": max(all_ids) if all_ids else None,
        "empty": False,
    }


def download_mp4(url: str, dest: Path, max_size_mb: int = 25) -> Path:
    """Streams and saves MP4 file, enforcing MIME, Content-Length completeness, and size limit."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with requests.get(url, headers=HEADERS, stream=True, timeout=30) as r:
            r.raise_for_status()
            ctype = str(r.headers.get("Content-Type") or "").lower()
            if ctype.startswith("text/") or "html" in ctype or "json" in ctype:
                raise ValueError(f"Unexpected non-video Content-Type: {ctype}")
            cl_hdr = str(r.headers.get("Content-Length") or "").strip()
            expected_len = int(cl_hdr) if cl_hdr.isdigit() else 0

            total = 0
            first_bytes = b""
            limit = max_size_mb * 1024 * 1024
            if expected_len > limit:
                raise ValueError(f"File exceeds {max_size_mb} MB limit")
            with open(dest, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        if not first_bytes:
                            first_bytes = chunk[:32].lstrip()
                            if first_bytes.startswith((b"<html", b"<!doctype", b"<HTML", b"{")):
                                raise ValueError("Downloaded payload is HTML/JSON instead of MP4")
                        total += len(chunk)
                        if total > limit:
                            raise ValueError(f"File exceeds {max_size_mb} MB limit")
                        f.write(chunk)
            if total == 0:
                raise ValueError("Empty video download (0 bytes)")
            if expected_len > 0 and total < expected_len:
                raise ValueError(f"Truncated video download: {total}/{expected_len} bytes")
        return dest
    except Exception:
        try:
            dest.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def _queue_downloaded_raw(
    dest: Path,
    base_source_key: str,
    duration: Optional[float],
    cfg: Dict[str, Any],
    tag: str,
    label: str,
    caption: Optional[str] = None,
    extra_hashes: Optional[List[str]] = None,
    target_accounts_override: Optional[List[str]] = None,
) -> int:
    """
    Shared deduplicated ingestion pipeline for public scraper, Telethon, and local folder scanner.
    Enforces cross-channel/cross-source content SHA-256 deduplication and distribution_mode.
    Returns count of DB video rows created (and deletes unused raw file if all targets were duplicates).
    """
    if not dest.exists() or dest.stat().st_size == 0:
        dest.unlink(missing_ok=True)
        return 0

    content_hash = compute_file_sha256(dest)
    hashes_to_check = [content_hash] + [h for h in (extra_hashes or []) if h and h != content_hash]
    mode = get_distribution_mode(cfg)
    if target_accounts_override is not None:
        targets = [a for a in target_accounts_override if a]
    else:
        targets = pick_accounts_for_distribution(cfg)
    if not targets:
        dest.unlink(missing_ok=True)
        return 0
    mark_source_seen(base_source_key)

    if (mode != "crosspost_platforms" and not target_accounts_override) or len(targets) <= 1:
        acc = targets[0]
        plat = get_account_platform(acc, cfg) if (mode == "crosspost_platforms" or target_accounts_override is not None) else "all"
        if any(exists_content_hash(h, platform=plat) for h in hashes_to_check):
            logger.info(f"♻️ [{tag}] Пропущен дубликат по SHA-256 ({content_hash[:10]}): {label}")
            dest.unlink(missing_ok=True)
            return 0
        vid_id = add_video(
            source_key=base_source_key,
            raw_path=str(dest),
            account_name=acc,
            caption=caption,
            status="NEW",
            duration=duration,
            content_hash=content_hash,
            platform=plat,
        )
        if vid_id:
            for eh in hashes_to_check[1:]:
                mark_source_seen(f"hash:{plat}:{eh}")
                if plat == "all":
                    mark_source_seen(f"hash:global:{eh}")
            logger.info(f"📥 [{tag}] {label} ({duration}с) -> ID #{vid_id} [{acc}]")
            return 1
        dest.unlink(missing_ok=True)
        return 0

    # Crosspost across platforms: check per-platform content_hash and give each row its own raw_path
    pending_targets: List[tuple[str, str]] = []
    for acc in targets:
        plat = get_account_platform(acc, cfg)
        if any(exists_content_hash(h, platform=plat) for h in hashes_to_check):
            continue
        pending_targets.append((acc, plat))

    if not pending_targets:
        logger.info(f"♻️ [{tag}] Пропущен кросс-пост дубликат по SHA-256 ({content_hash[:10]}): {label}")
        dest.unlink(missing_ok=True)
        return 0

    created = 0
    for idx, (acc, plat) in enumerate(pending_targets):
        is_last = (idx == len(pending_targets) - 1)
        row_key = base_source_key if len(pending_targets) == 1 else f"{base_source_key}__{acc}"
        if is_last:
            row_path = dest
        else:
            row_path = dest.parent / f"{dest.stem}__{acc}{dest.suffix}"
            shutil.copy2(dest, row_path)

        vid_id = add_video(
            source_key=row_key,
            raw_path=str(row_path),
            account_name=acc,
            caption=caption,
            status="NEW",
            duration=duration,
            content_hash=content_hash,
            platform=plat,
        )
        if vid_id:
            created += 1
            for eh in hashes_to_check[1:]:
                mark_source_seen(f"hash:{plat}:{eh}")
                if plat == "all":
                    mark_source_seen(f"hash:global:{eh}")
            logger.info(f"📥 [{tag}/Crosspost] {label} -> ID #{vid_id} [{acc}:{plat}]")
        elif not is_last:
            row_path.unlink(missing_ok=True)
        else:
            dest.unlink(missing_ok=True)

    return created


def _try_download_and_queue(
    item: Dict[str, Any],
    channel: str,
    cfg: Dict[str, Any],
    tag: str = "Collector",
    target_accounts_override: Optional[List[str]] = None,
) -> int:
    """Downloads a round video item and queues it via deduplicated ingestion pipeline."""
    dest = RAW_DIR / f"{item['source_key']}.mp4"
    dur = item.get("duration")
    try:
        download_mp4(item["video_url"], dest)
        return _queue_downloaded_raw(
            dest=dest,
            base_source_key=item["source_key"],
            duration=float(dur) if dur is not None else None,
            cfg=cfg,
            tag=tag,
            label=f"@{channel} #{item['msg_id']}",
            target_accounts_override=target_accounts_override,
        )
    except Exception as e:
        logger.warning(f"Не удалось скачать кружок {item['source_key']}: {e}")
        return 0


def _run_coro_sync(coro_fn):
    """Executes an async coroutine cleanly from sync context (safe even if caller thread has a running loop)."""
    try:
        asyncio.get_running_loop()
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(lambda: asyncio.run(coro_fn())).result()
    except RuntimeError:
        return asyncio.run(coro_fn())


async def _resolve_telethon_entity(client: Any, ch: str):
    if ch.startswith("+"):
        invite_hash = ch[1:]
        from telethon.errors import UserAlreadyParticipantError
        from telethon.tl.functions.messages import CheckChatInviteRequest, ImportChatInviteRequest
        try:
            res = await client(CheckChatInviteRequest(invite_hash))
            if hasattr(res, "chat"):
                return res.chat
            res_join = await client(ImportChatInviteRequest(invite_hash))
            if getattr(res_join, "chats", None):
                return res_join.chats[0]
        except UserAlreadyParticipantError:
            res = await client(CheckChatInviteRequest(invite_hash))
            if hasattr(res, "chat"):
                return res.chat
    if ch.lstrip("-").isdigit():
        return await client.get_entity(int(ch))
    return await client.get_entity(ch)


def _probe_telethon_channel(ch: str) -> Dict[str, Any]:
    async def _run():
        from telethon import TelegramClient
        from telethon.sessions import StringSession
        api_id = int(os.getenv("TELEGRAM_API_ID", "").strip())
        api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
        session_str = os.getenv("TG_SESSION_STRING", "").strip()
        client = TelegramClient(StringSession(session_str), api_id, api_hash)
        try:
            await client.connect()
            if not await client.is_user_authorized():
                return {"accessible": False, "reason": "TG_SESSION_STRING не авторизована"}
            entity = await _resolve_telethon_entity(client, ch)
            title = getattr(entity, "title", None) or getattr(entity, "username", ch)
            return {"accessible": True, "title": str(title), "reason": "Доступен через Telethon"}
        except Exception as e:
            return {"accessible": False, "reason": f"Telethon не смог открыть канал: {e}"}
        finally:
            await client.disconnect()

    return _run_coro_sync(_run)


def probe_channel_access(channel: str) -> Dict[str, Any]:
    """Checks whether a Telegram channel can be scraped publicly via t.me/s/ or privately via Telethon."""
    ch = normalize_channel(channel)
    if not ch:
        return {"channel": "", "accessible": False, "is_private": False, "reason": "Пустое имя канала"}

    if not _is_private_channel_id(ch):
        try:
            res = fetch_channel_page(ch)
            if not res.get("empty"):
                return {
                    "channel": ch,
                    "accessible": True,
                    "is_private": False,
                    "items_count": len(res.get("items", [])),
                    "reason": "Публичный канал доступен",
                }
        except Exception as e:
            return {"channel": ch, "accessible": False, "is_private": False, "reason": f"Ошибка проверки t.me/s/{ch}: {e}"}

    if is_telethon_configured():
        t_res = _probe_telethon_channel(ch)
        return {
            "channel": ch,
            "accessible": bool(t_res.get("accessible")),
            "is_private": True,
            "reason": t_res.get("reason", ""),
        }

    return {
        "channel": ch,
        "accessible": False,
        "is_private": True,
        "reason": "Закрытый канал (нет web-превью t.me/s/ и не настроена Telethon-сессия TG_SESSION_STRING)",
    }


def _collect_via_telethon(
    ch: str,
    cfg: Dict[str, Any],
    max_needed: int,
    target_accounts_override: Optional[List[str]] = None,
) -> int:
    """Fallback collector for private channels using Telethon StringSession."""
    if not is_telethon_configured() or max_needed <= 0:
        return 0

    tg_cfg = (cfg.get("telegram") or {}) if isinstance(cfg, dict) else {}
    min_dur = int(tg_cfg.get("min_duration") or 6)
    max_dur = int(tg_cfg.get("max_duration") or 58)
    max_bytes = 25 * 1024 * 1024
    cursor = get_channel_cursor(ch)

    async def _run() -> int:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
        api_id = int(os.getenv("TELEGRAM_API_ID", "").strip())
        api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
        session_str = os.getenv("TG_SESSION_STRING", "").strip()
        client = TelegramClient(StringSession(session_str), api_id, api_hash)
        downloaded_count = 0
        try:
            await client.connect()
            if not await client.is_user_authorized():
                logger.warning("⚠️ TG_SESSION_STRING is invalid or expired; cannot read private channel.")
                return 0
            entity = await _resolve_telethon_entity(client, ch)
            RAW_DIR.mkdir(parents=True, exist_ok=True)

            async def _scan_batch(offset_id: int = 0) -> tuple[int, Optional[int], Optional[int], int]:
                nonlocal downloaded_count
                batch_min = None
                batch_max = None
                total_seen = 0
                kwargs: Dict[str, Any] = {"limit": 40}
                if offset_id > 0:
                    kwargs["offset_id"] = offset_id
                async for msg in client.iter_messages(entity, **kwargs):
                    if downloaded_count >= max_needed:
                        break
                    total_seen += 1
                    msg_id = int(msg.id)
                    batch_min = msg_id if batch_min is None else min(batch_min, msg_id)
                    batch_max = msg_id if batch_max is None else max(batch_max, msg_id)
                    vnote = getattr(msg, "video_note", None)
                    if not vnote:
                        continue
                    dur = getattr(vnote, "duration", None)
                    if dur is not None and (dur < min_dur or dur > max_dur):
                        continue
                    fsize = getattr(vnote, "size", 0) or 0
                    if fsize and fsize > max_bytes:
                        continue
                    source_key = f"tg_{ch}_{msg_id}"
                    if exists_source_key(source_key):
                        continue
                    dest = RAW_DIR / f"{source_key}.mp4"
                    try:
                        await client.download_media(msg, file=str(dest))
                        if not dest.exists() or dest.stat().st_size == 0 or dest.stat().st_size > max_bytes:
                            dest.unlink(missing_ok=True)
                            continue
                        queued = _queue_downloaded_raw(
                            dest=dest,
                            base_source_key=source_key,
                            duration=float(dur) if dur is not None else None,
                            cfg=cfg,
                            tag="Telethon",
                            label=f"{ch} #{msg_id}",
                            target_accounts_override=target_accounts_override,
                        )
                        if queued > 0:
                            downloaded_count += queued
                    except Exception as dl_err:
                        dest.unlink(missing_ok=True)
                        logger.warning(f"Не удалось скачать кружок Telethon {source_key}: {dl_err}")
                return downloaded_count, batch_min, batch_max, total_seen

            _, page_min, page_max, seen = await _scan_batch(offset_id=0)
            if page_max:
                update_channel_cursor(ch, newest_id=page_max)
            if page_min and (cursor.get("oldest_id", 0) == 0 or page_min < cursor["oldest_id"]):
                update_channel_cursor(ch, oldest_id=page_min)
                cursor["oldest_id"] = page_min

            cur_cursor = get_channel_cursor(ch)
            history_exhausted = cur_cursor.get("history_exhausted", 0)
            current_oldest = cur_cursor.get("oldest_id", 0)
            steps = 0
            while downloaded_count < max_needed and not history_exhausted and current_oldest > 1 and steps < 5:
                steps += 1
                _, b_min, _, b_seen = await _scan_batch(offset_id=current_oldest)
                if b_seen == 0 or not b_min or b_min >= current_oldest:
                    update_channel_cursor(ch, history_exhausted=1)
                    break
                current_oldest = b_min
                update_channel_cursor(ch, oldest_id=current_oldest)
            return downloaded_count
        except Exception as e:
            logger.warning(f"Ошибка Telethon-сбора для {ch}: {e}")
            return downloaded_count
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

    return int(_run_coro_sync(_run) or 0)


def collect_from_channel(
    channel: str,
    cfg: Dict[str, Any],
    max_needed: int,
    target_accounts_override: Optional[List[str]] = None,
) -> int:
    """
    Collects up to max_needed round videos from a specific public (t.me/s) or private (Telethon) channel:
    1. Checks latest page https://t.me/s/{channel}.
    2. If private / no web preview and Telethon credentials are configured, falls back to Telethon.
    3. Otherwise walks back in history via ?before={oldest_id}, filters duration, deduplicates, and queues.
    """
    if max_needed <= 0:
        return 0

    ch = normalize_channel(channel)
    if not ch:
        return 0

    tg_cfg = (cfg.get("telegram") or {}) if isinstance(cfg, dict) else {}
    min_dur = int(tg_cfg.get("min_duration") or 6)
    max_dur = int(tg_cfg.get("max_duration") or 58)

    cursor = get_channel_cursor(ch)
    downloaded_count = 0

    # 1. Fetch fresh page (unless private chat ID / invite hash)
    if _is_private_channel_id(ch):
        res = {"channel": ch, "items": [], "min_id": None, "max_id": None, "empty": True}
    else:
        try:
            res = fetch_channel_page(ch)
        except Exception as e:
            logger.warning(f"Ошибка запроса канала @{ch}: {e}")
            return 0

    if res.get("empty"):
        if is_telethon_configured():
            return _collect_via_telethon(
                ch,
                cfg,
                max_needed=max_needed,
                target_accounts_override=target_accounts_override,
            )
        if cursor.get("newest_id", 0) == 0:
            logger.warning(f"⚠️ Канал @{ch} закрытый (нет web-превью) — добавьте TG_SESSION_STRING или пересылайте кружки вручную.")
        update_channel_cursor(ch)
        return 0

    # Update newest_id and oldest_id
    page_min = res.get("min_id")
    page_max = res.get("max_id")
    if page_max:
        update_channel_cursor(ch, newest_id=page_max)
    if page_min and (cursor.get("oldest_id", 0) == 0 or page_min < cursor["oldest_id"]):
        update_channel_cursor(ch, oldest_id=page_min)
        cursor["oldest_id"] = page_min

    # Filter items
    for item in res.get("items", []):
        if downloaded_count >= max_needed:
            break
        dur = item.get("duration")
        if dur is not None and (dur < min_dur or dur > max_dur):
            continue
        if exists_source_key(item["source_key"]):
            continue
        added = int(_try_download_and_queue(item, ch, cfg, tag="Collector", target_accounts_override=target_accounts_override) or 0)
        if added > 0:
            downloaded_count += added

    # 2. If we still need more circles, walk back in history (?before={oldest_id})
    cursor = get_channel_cursor(ch)
    history_exhausted = cursor.get("history_exhausted", 0)
    current_oldest = cursor.get("oldest_id", 0)

    max_history_steps = 5  # limit paginations per tick to avoid hanging
    steps = 0
    while downloaded_count < max_needed and not history_exhausted and current_oldest > 0 and steps < max_history_steps:
        steps += 1
        try:
            res_hist = fetch_channel_page(ch, before_id=current_oldest)
        except Exception as e:
            logger.warning(f"Ошибка пагинации канала @{ch} (before={current_oldest}): {e}")
            break

        if res_hist.get("empty") or not res_hist.get("min_id"):
            logger.info(f"📜 История канала @{ch} исчерпана.")
            update_channel_cursor(ch, history_exhausted=1)
            break

        hist_min = res_hist["min_id"]
        if hist_min >= current_oldest:
            # No older messages returned
            update_channel_cursor(ch, history_exhausted=1)
            break

        # Scan history items newest -> oldest so stopping early never jumps oldest_id past unseen items
        last_scanned_id = hist_min
        broke_early = False
        for item in reversed(res_hist.get("items", [])):
            if downloaded_count >= max_needed:
                broke_early = True
                break
            last_scanned_id = item["msg_id"]
            dur = item.get("duration")
            if dur is not None and (dur < min_dur or dur > max_dur):
                continue
            if exists_source_key(item["source_key"]):
                continue
            added_hist = int(_try_download_and_queue(item, ch, cfg, tag="Collector Backfill", target_accounts_override=target_accounts_override) or 0)
            if added_hist > 0:
                downloaded_count += added_hist

        current_oldest = last_scanned_id if broke_early else hist_min
        update_channel_cursor(ch, oldest_id=current_oldest)

    return downloaded_count


def collect_from_all_channels(limit_batch: Optional[int] = None, return_details: bool = False) -> Any:
    """
    Main collector trigger with smart queue buffer protection:
    1. Checks count of active videos (NEW, RENDERED, QA_PASSED, NEEDS_REVIEW, APPROVED).
    2. If active >= max_queue_buffer (default 10), skips collection to protect 500 MB volume.
    3. Otherwise downloads only as many round videos as needed to fill the buffer.
    If return_details is True, returns Tuple[int, str] with explanatory message.
    """
    with _COLLECTOR_LOCK:
        return _collect_from_all_channels_locked(limit_batch=limit_batch, return_details=return_details)


def _collect_from_all_channels_locked(limit_batch: Optional[int] = None, return_details: bool = False) -> Any:
    init_db()
    cfg = load_config()
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    # Disk space check: respects 500 MB Railway limit AND real multi-GB capacity on dedicated servers
    from modules.config import get_volume_breakdown
    vbreak = get_volume_breakdown()
    total_mb = float(vbreak.get("total_mb", 500))
    used_mb = float(vbreak.get("used_mb", 0))
    free_mb = float(vbreak.get("free_mb", 500))
    used_pct = float(vbreak.get("used_pct", 0))
    disk_critical = (used_mb >= 400 or free_mb < 70) if total_mb <= 1000.0 else (free_mb < 200 or used_pct >= 90.0)
    if disk_critical:
        msg = f"⚠️ <b>Диск почти полон ({used_mb:.0f} / {total_mb:.0f} МБ).</b>\nУдалите лишние ролики или фоны перед продолжением сбора."
        logger.warning(f"Disk protection triggered: used={used_mb}MB/{total_mb}MB, free={free_mb}MB. Stopping collect.")
        return (0, msg) if return_details else 0

    if limit_batch is not None and limit_batch <= 0:
        msg = "ℹ️ Лимит сбора равен 0 — сбор пропущен."
        return (0, msg) if return_details else 0

    tg_cfg = (cfg.get("telegram") or {}) if isinstance(cfg, dict) else {}
    channels = tg_cfg.get("channels") or []
    configured_buffer = int(tg_cfg.get("max_queue_buffer") or 5)
    accounts = (cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}

    if count_active_queue is _ORIG_COUNT_ACTIVE_QUEUE:
        raw_active_count, by_acc, paused_accs = get_active_queue_snapshot()
    else:
        paused_accs = get_paused_account_names()
        by_acc = get_queue_counts_by_account()
        raw_active_count = count_active_queue()

    active_accs_cfg = {k: v for k, v in accounts.items() if k not in paused_accs} if accounts else {}
    if accounts and not active_accs_cfg:
        msg = (
            "⏸️ <b>Все профили сейчас на паузе!</b>\n"
            "Снимите с паузы хотя бы один аккаунт в разделе «🌐 Площадки», чтобы собирать кружки."
        )
        logger.info("⏸️ Все аккаунты на паузе — сбор кружков остановлен.")
        return (0, msg) if return_details else 0

    configured_active_accs = [a for a in active_accs_cfg.keys() if is_account_configured(a, cfg)]
    effective_accs = configured_active_accs if configured_active_accs else list(active_accs_cfg.keys())
    total_ppd = sum(int((accounts.get(a) or {}).get("posts_per_day") or 3) for a in effective_accs) if effective_accs else 3
    # Adaptive queue buffer: safe ceiling (12) on 500 MB Railway Volume, high ceiling (100) on full servers
    buffer_ceiling = 12 if total_mb <= 1000.0 else 100
    max_queue_buffer = max(configured_buffer, min(buffer_ceiling, total_ppd))
    min_dur = int(tg_cfg.get("min_duration") or 6)
    max_dur = int(tg_cfg.get("max_duration") or 58)

    paused_or_removed_count = sum(
        cnt for acc_k, cnt in by_acc.items()
        if acc_k in paused_accs or (accounts and acc_k not in accounts)
    )
    if sum(by_acc.values()) == raw_active_count:
        active_count = max(0, raw_active_count - paused_or_removed_count)
    else:
        paused_or_removed_count = 0
        active_count = raw_active_count

    # Check if any active configured account still has 0 videos in queue (starved account, e.g. newly connected YouTube)
    ready_active_accs = [a for a in active_accs_cfg.keys() if is_account_configured(a, cfg)]
    starved_accs = [a for a in ready_active_accs if by_acc.get(a, 0) == 0]
    hard_cap = max(max_queue_buffer + 6, 18) if total_mb <= 1000.0 else max(max_queue_buffer + 20, 120)
    disk_ok_for_extra = (free_mb >= 100 and used_mb < 360) if total_mb <= 1000.0 else (used_pct < 85.0)
    target_override: Optional[List[str]] = None

    if active_count >= max_queue_buffer:
        if starved_accs and disk_ok_for_extra and active_count < hard_cap:
            needed = min(len(starved_accs) * 2, hard_cap - active_count, 3)
            target_override = starved_accs
            logger.info(
                f"🌱 Обнаружены пустые активные профили ({', '.join(starved_accs)}): "
                f"добираем {needed} кружков сверх обычного буфера ({active_count}/{max_queue_buffer})."
            )
        else:
            paused_note = (
                f"\n⏸️ Ещё <b>{paused_or_removed_count}</b> рол. лежат на отключённых/пауза профилях — их можно очистить."
                if paused_or_removed_count > 0
                else ""
            )
            msg = (
                f"🛡️ <b>Буфер очереди полон ({active_count} из {max_queue_buffer})!</b>\n"
                f"Сбор приостановлен для защиты места на диске ({used_mb:.0f} / {total_mb:.0f} МБ).{paused_note}\n\n"
                f"<i>Можно перелить уже готовые ролики с другой площадки или очистить лишнюю очередь ниже.</i>"
            )
            logger.info(f"🛡️ Буфер очереди полон ({active_count}/{max_queue_buffer} активных роликов). Сбор пропущен.")
            return (0, msg) if return_details else 0
    else:
        needed = max_queue_buffer - active_count
    if limit_batch is not None:
        needed = min(needed, limit_batch)

    if not channels:
        msg = (
            "⚠️ <b>Нет настроенных каналов в Telegram!</b>\n"
            "Добавьте публичные каналы через команду <code>/add_channel &lt;имя&gt;</code> (например <code>/add_channel krugodon</code>) "
            "или в <code>config.yaml</code>."
        )
        logger.info("ℹ️ Нет настроенных каналов в config.yaml (telegram.channels).")
        return (0, msg) if return_details else 0

    global _channel_rr_index
    channels_display = ", ".join([f"@{html.escape(normalize_channel(c))}" for c in channels])
    logger.info(f"🚀 Запуск сбора кружков по очереди из {len(channels)} каналов (нужно пополнить очередь на {needed} шт)...")
    start_idx = _channel_rr_index % len(channels)
    rotated_channels = channels[start_idx:] + channels[:start_idx]
    _channel_rr_index = (start_idx + 1) % len(channels)

    total_downloaded = 0
    while total_downloaded < needed:
        downloaded_this_round = 0
        for ch in rotated_channels:
            if total_downloaded >= needed:
                break
            if target_override is not None:
                downloaded = collect_from_channel(
                    ch,
                    cfg,
                    max_needed=1,
                    target_accounts_override=target_override,
                )
            else:
                downloaded = collect_from_channel(ch, cfg, max_needed=1)
            total_downloaded += downloaded
            downloaded_this_round += downloaded
        if downloaded_this_round == 0:
            break

    if count_active_queue is _ORIG_COUNT_ACTIVE_QUEUE:
        _, post_by_acc, post_paused = get_active_queue_snapshot()
        post_paused_or_removed = sum(
            cnt for acc_k, cnt in post_by_acc.items()
            if acc_k in post_paused or (accounts and acc_k not in accounts)
        )
        current_queue = max(0, sum(post_by_acc.values()) - post_paused_or_removed)
    else:
        current_queue = count_active_queue()
    logger.info(f"🎉 Сбор завершён: получено {total_downloaded} новых кружков (активная очередь: {current_queue}/{max_queue_buffer}).")

    if total_downloaded > 0:
        msg = (
            f"✅ <b>Сбор завершён успешно!</b>\n"
            f"Добавлено новых кружков: <b>{total_downloaded}</b> шт.\n"
            f"Текущая очередь: <b>{current_queue}/{max_queue_buffer}</b> роликов."
        )
    else:
        msg = (
            f"ℹ️ <b>Новых кружков не найдено.</b>\n"
            f"В каналах ({channels_display}) нет новых кружков длительностью {min_dur}–{max_dur}с "
            f"(или они уже были скачаны ранее).\n"
            f"Текущая очередь: <b>{current_queue}/{max_queue_buffer}</b> роликов."
        )

    return (total_downloaded, msg) if return_details else total_downloaded


def run_backfill(limit: int = 20) -> int:
    """Collects older circles from channel history up to limit."""
    return collect_from_all_channels(limit_batch=limit)



def scan_input_local() -> int:
    """
    Scans data/input_local/ for manual circle videos.
    Crops white borders if 9:16 and inserts into DB with status 'NEW'.
    """
    with _COLLECTOR_LOCK:
        init_db()
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        INPUT_LOCAL_DIR.mkdir(parents=True, exist_ok=True)

        cfg = load_config()
        count = 0
        for ext in ("*.mp4", "*.mov"):
            for filepath in INPUT_LOCAL_DIR.glob(ext):
                fname = filepath.name.lower()
                # Do NOT send test_circle.mp4 or test_* files to the real queue
                if fname == "test_circle.mp4" or fname.startswith("test_"):
                    continue

                target_raw: Optional[Path] = None
                try:
                    # Compute full-file SHA-256 before border crop to deduplicate across channels/forwards
                    full_pre_hash = compute_file_sha256(filepath)
                    file_hash = full_pre_hash[:16]
                    source_key = f"local_{file_hash}"
                    if exists_source_key(source_key):
                        continue

                    # Preprocess: crop white borders if needed
                    processed_path = crop_white_borders_if_needed(filepath, temp_dir=RAW_DIR)
                    target_raw = RAW_DIR / f"{source_key}_{filepath.name}"

                    if processed_path != filepath and processed_path.exists():
                        processed_path.replace(target_raw)
                    else:
                        shutil.copy2(filepath, target_raw)

                    if _queue_downloaded_raw(
                        dest=target_raw,
                        base_source_key=source_key,
                        duration=None,
                        cfg=cfg,
                        tag="Input Local",
                        label=filepath.name,
                        extra_hashes=[full_pre_hash],
                    ) > 0:
                        count += 1
                except Exception as e:
                    if target_raw is not None and target_raw.exists():
                        try:
                            target_raw.unlink(missing_ok=True)
                        except OSError:
                            pass
                    logger.warning(f"Ошибка обработки {filepath}: {e}")

        return count


def main():
    parser = argparse.ArgumentParser(description="Collector for Reels Factory (t.me/s/ web scraper).")
    parser.add_argument("--channel", type=str, help="Single channel to test scraping")
    parser.add_argument("--limit", type=int, default=10, help="Max videos to collect")
    parser.add_argument("--scan-local", action="store_true", help="Scan data/input_local/ directory")
    args = parser.parse_args()

    if args.scan_local:
        count = scan_input_local()
        print(f"Local scan complete: {count} new videos queued.")
        return

    if args.channel:
        cfg = load_config()
        downloaded = collect_from_channel(args.channel, cfg, max_needed=args.limit)
        print(f"Collected {downloaded} videos from @{normalize_channel(args.channel)}")
    else:
        scan_input_local()
        count = collect_from_all_channels(limit_batch=args.limit)
        print(f"Collection complete: {count} new videos queued.")


if __name__ == "__main__":
    main()
