import argparse
import hashlib
import logging
import os
import re
import shutil
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from bs4 import BeautifulSoup

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import get_logger, load_config
from modules.database import (
    add_video,
    count_active_queue,
    exists_source_key,
    get_account_state,
    get_channel_cursor,
    init_db,
    update_channel_cursor,
)
from modules.renderer import crop_white_borders_if_needed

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
_COLLECTOR_LOCK = threading.RLock()


def is_account_configured(account_name: str, cfg: Dict[str, Any]) -> bool:
    """Checks whether the account is not paused and has valid Instagram credentials."""
    acc_state = get_account_state(account_name)
    if acc_state and acc_state.get("is_paused"):
        return False

    sanitized = account_name.upper().replace(".", "_").replace("-", "_")
    acc_dict = cfg.get("accounts", {}).get(account_name, {})

    ig_user_id = (
        os.getenv(f"IG_{account_name.upper()}_USER_ID")
        or os.getenv(f"IG_{sanitized}_USER_ID")
        or str(acc_dict.get("instagram_account_id", "")).strip()
        or str(acc_dict.get("ig_user_id", "")).strip()
        or (str(acc_dict.get("credentials", {}).get("ig_user_id", "")).strip() if isinstance(acc_dict.get("credentials"), dict) else "")
        or (os.getenv("IG_USER_ID", "").strip() if len(cfg.get("accounts", {})) == 1 else "")
    )
    access_token = (
        (acc_state.get("access_token") if acc_state else "")
        or os.getenv(f"IG_{account_name.upper()}_ACCESS_TOKEN")
        or os.getenv(f"IG_{sanitized}_ACCESS_TOKEN")
        or str(acc_dict.get("access_token", "")).strip()
        or (str(acc_dict.get("credentials", {}).get("access_token", "")).strip() if isinstance(acc_dict.get("credentials"), dict) else "")
        or (os.getenv("IG_ACCESS_TOKEN", "").strip() if len(cfg.get("accounts", {})) == 1 else "")
    )
    return bool(ig_user_id and access_token)


def pick_next_account(cfg: Optional[Dict[str, Any]] = None) -> str:
    """
    Returns next ready account name in round-robin order.
    Strictly filters out accounts that are paused or missing Instagram credentials.
    If no accounts are ready yet, falls back to the primary account.
    """
    global _rr_index
    if cfg is None:
        cfg = load_config()
    all_accounts = list(cfg.get("accounts", {}).keys()) or ["acc1"]

    # Filter only accounts that are configured with credentials and not on pause
    ready_accounts = [acc for acc in all_accounts if is_account_configured(acc, cfg)]

    target_pool = ready_accounts if ready_accounts else all_accounts
    acc = target_pool[_rr_index % len(target_pool)]
    _rr_index += 1
    return acc


def normalize_channel(raw: str) -> str:
    """Cleans '@channel' or 'https://t.me/s/channel' into a bare channel username."""
    s = raw.strip()
    s = re.sub(r"^https?://(t\.me|telegram\.me)/(s/)?", "", s)
    s = s.lstrip("@").split("/")[0].split("?")[0]
    return s.strip()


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
    """Streams and saves MP4 file, enforcing maximum file size limit. Cleans partial file on error."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with requests.get(url, headers=HEADERS, stream=True, timeout=30) as r:
            r.raise_for_status()
            total = 0
            limit = max_size_mb * 1024 * 1024
            with open(dest, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        total += len(chunk)
                        if total > limit:
                            raise ValueError(f"File exceeds {max_size_mb} MB limit")
                        f.write(chunk)
        return dest
    except Exception:
        try:
            dest.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def _try_download_and_queue(item: Dict[str, Any], channel: str, cfg: Dict[str, Any], tag: str = "Collector") -> bool:
    """Downloads a round video item and queues it in DB, removing file if already duplicate."""
    dest = RAW_DIR / f"{item['source_key']}.mp4"
    dur = item.get("duration")
    try:
        download_mp4(item["video_url"], dest)
        acc = pick_next_account(cfg)
        vid_id = add_video(
            source_key=item["source_key"],
            raw_path=str(dest),
            account_name=acc,
            status="NEW",
            duration=float(dur) if dur is not None else None,
        )
        if vid_id:
            logger.info(f"📥 [{tag}] @{channel} #{item['msg_id']} ({dur}с) -> ID #{vid_id} [{acc}]")
            return True
        dest.unlink(missing_ok=True)
        return False
    except Exception as e:
        logger.warning(f"Не удалось скачать кружок {item['source_key']}: {e}")
        return False


def collect_from_channel(channel: str, cfg: Dict[str, Any], max_needed: int) -> int:
    """
    Collects up to max_needed round videos from a specific public channel:
    1. Checks latest page https://t.me/s/{channel}.
    2. If needed and channel history is not exhausted, walks back via ?before={oldest_id}.
    3. Filters duration (6..58s default) before downloading.
    4. Downloads, deduplicates, and adds to DB.
    """
    if max_needed <= 0:
        return 0

    ch = normalize_channel(channel)
    if not ch:
        return 0

    tg_cfg = cfg.get("telegram", {})
    min_dur = int(tg_cfg.get("min_duration", 6))
    max_dur = int(tg_cfg.get("max_duration", 58))

    cursor = get_channel_cursor(ch)
    downloaded_count = 0

    # 1. Fetch fresh page
    try:
        res = fetch_channel_page(ch)
    except Exception as e:
        logger.warning(f"Ошибка запроса канала @{ch}: {e}")
        return 0

    if res.get("empty"):
        if cursor.get("newest_id", 0) == 0:
            logger.warning(f"⚠️ Канал @{ch} закрытый (нет web-превью) — пересылайте кружки из него напрямую боту.")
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
        if _try_download_and_queue(item, ch, cfg, tag="Collector"):
            downloaded_count += 1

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

        current_oldest = hist_min
        update_channel_cursor(ch, oldest_id=current_oldest)

        for item in res_hist.get("items", []):
            if downloaded_count >= max_needed:
                break
            dur = item.get("duration")
            if dur is not None and (dur < min_dur or dur > max_dur):
                continue
            if exists_source_key(item["source_key"]):
                continue
            if _try_download_and_queue(item, ch, cfg, tag="Collector Backfill"):
                downloaded_count += 1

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

    # Disk space check: prevent filling 500 MB Volume
    from modules.config import get_volume_breakdown
    vbreak = get_volume_breakdown()
    used_mb = vbreak.get("used_mb", 0)
    free_mb = vbreak.get("free_mb", 500)
    if used_mb >= 400 or free_mb < 70:
        msg = f"⚠️ <b>Диск Volume почти полон ({used_mb:.0f} / 500 МБ).</b>\nУдалите лишние ролики или фоны перед продолжением сбора."
        logger.warning(f"Disk protection triggered: used={used_mb}MB, free={free_mb}MB. Stopping collect.")
        return (0, msg) if return_details else 0

    tg_cfg = cfg.get("telegram", {})
    channels = tg_cfg.get("channels", [])
    configured_buffer = int(tg_cfg.get("max_queue_buffer", 5))
    accounts = cfg.get("accounts", {})
    total_ppd = sum(int(a.get("posts_per_day", 3)) for a in accounts.values()) if accounts else 3
    # Dynamic buffer: at least configured_buffer (default 5), ceiling at 8 to keep disk strictly under limits
    max_queue_buffer = max(configured_buffer, min(8, total_ppd))
    min_dur = int(tg_cfg.get("min_duration", 6))
    max_dur = int(tg_cfg.get("max_duration", 58))

    active_count = count_active_queue()
    if active_count >= max_queue_buffer:
        msg = (
            f"🛡️ <b>Буфер очереди полон!</b>\n"
            f"Сейчас в обработке <b>{active_count} из {max_queue_buffer}</b> роликов.\n"
            f"Сбор приостановлен для защиты лимита диска (500 МБ Volume).\n"
            f"Новые кружки скачаются автоматически по мере освобождения очереди после публикации."
        )
        logger.info(f"🛡️ Буфер очереди полон ({active_count}/{max_queue_buffer} активных роликов). Сбор пропущен.")
        return (0, msg) if return_details else 0

    needed = max_queue_buffer - active_count
    if limit_batch is not None and limit_batch > 0:
        needed = min(needed, limit_batch)

    if not channels:
        msg = (
            "⚠️ <b>Нет настроенных каналов в Telegram!</b>\n"
            "Добавьте публичные каналы через команду <code>/add_channel &lt;имя&gt;</code> (например <code>/add_channel krugodon</code>) "
            "или в <code>config.yaml</code>."
        )
        logger.info("ℹ️ Нет настроенных каналов в config.yaml (telegram.channels).")
        return (0, msg) if return_details else 0

    channels_display = ", ".join([f"@{normalize_channel(c)}" for c in channels])
    logger.info(f"🚀 Запуск сбора кружков из {len(channels)} каналов (нужно пополнить очередь на {needed} шт)...")
    total_downloaded = 0
    for ch in channels:
        if total_downloaded >= needed:
            break
        to_fetch = needed - total_downloaded
        downloaded = collect_from_channel(ch, cfg, max_needed=to_fetch)
        total_downloaded += downloaded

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
    init_db()
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    INPUT_LOCAL_DIR.mkdir(parents=True, exist_ok=True)

    cfg = load_config()
    count = 0
    for ext in ("*.mp4", "*.mov"):
        for filepath in INPUT_LOCAL_DIR.glob(ext):
            fname = filepath.name.lower()
            # Do NOT send test_circle.mp4 or test_* files to the real Instagram queue
            if fname == "test_circle.mp4" or fname.startswith("test_"):
                continue

            try:
                # Compute hash for unique key
                with open(filepath, "rb") as f:
                    file_hash = hashlib.sha256(f.read(65536)).hexdigest()[:16]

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

                assigned_acc = pick_next_account(cfg)
                vid_id = add_video(
                    source_key=source_key,
                    raw_path=str(target_raw),
                    account_name=assigned_acc,
                    status="NEW",
                )
                if vid_id:
                    logger.info(f"📥 [Input Local] Добавлено видео {filepath.name} -> ID #{vid_id} [{assigned_acc}]")
                    count += 1
                else:
                    target_raw.unlink(missing_ok=True)
            except Exception as e:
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
