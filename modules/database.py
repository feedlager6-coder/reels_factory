from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import hashlib
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from modules.config import PROJECT_ROOT, get_logger, resolve_project_path

logger = get_logger("database")
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "state.db"
MSK_TZ = timezone(timedelta(hours=3), name="MSK")
DB_WRITE_LOCK = threading.RLock()


def compute_file_sha256(file_path: Path) -> str:
    """Computes full-file SHA-256 hex digest in small chunks without loading file into RAM."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


@contextmanager
def get_db_connection(db_path: Optional[Path] = None):
    """Context manager yielding a SQLite connection and always closing its file descriptor."""
    if db_path is None:
        db_path = DEFAULT_DB_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db(db_path: Optional[Path] = None) -> None:
    """Initializes tables, indexes, and journal mode in SQLite."""
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            try:
                conn.execute("PRAGMA journal_mode=DELETE;")
                conn.execute("PRAGMA synchronous=NORMAL;")
            except Exception as e:
                logger.warning(f"Failed configuring SQLite journal mode in init_db: {e}")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS videos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_key TEXT UNIQUE NOT NULL,
                    account_name TEXT,
                    raw_path TEXT,
                    rendered_path TEXT,
                    caption TEXT,
                    status TEXT NOT NULL DEFAULT 'NEW',
                    error_msg TEXT,
                    scheduled_at TEXT,
                    ig_media_id TEXT,
                    qa_score REAL,
                    duration REAL,
                    cover_path TEXT,
                    content_hash TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Migrate columns if DB existed earlier without them
            for col, col_type in [
                ("qa_score", "REAL"),
                ("duration", "REAL"),
                ("cover_path", "TEXT"),
                ("scheduled_at", "TEXT"),
                ("account_name", "TEXT"),
                ("content_hash", "TEXT"),
            ]:
                try:
                    conn.execute(f"ALTER TABLE videos ADD COLUMN {col} {col_type};")
                except sqlite3.OperationalError:
                    pass

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS accounts_state (
                    account_name TEXT PRIMARY KEY,
                    access_token TEXT,
                    token_updated_at TEXT,
                    is_paused INTEGER DEFAULT 0,
                    pause_reason TEXT,
                    last_post_at TEXT
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS channel_cursors (
                    channel TEXT PRIMARY KEY,
                    newest_id INTEGER DEFAULT 0,
                    oldest_id INTEGER DEFAULT 0,
                    history_exhausted INTEGER DEFAULT 0,
                    last_checked_at TEXT
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_sources (
                    source_key TEXT PRIMARY KEY,
                    seen_at TEXT NOT NULL
                );
                """
            )
            # One-time backfill of existing source_keys from videos to seen_sources
            conn.execute(
                """
                INSERT OR IGNORE INTO seen_sources (source_key, seen_at)
                SELECT source_key, COALESCE(created_at, datetime('now'))
                FROM videos
                WHERE source_key IS NOT NULL AND source_key != '';
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_videos_status ON videos (status);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_videos_scheduled ON videos (scheduled_at);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_videos_acc ON videos (account_name);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_videos_content_hash ON videos (content_hash);")
            conn.commit()


def mark_source_seen(source_key: str, db_path: Optional[Path] = None) -> None:
    """Permanently records source_key into seen_sources to avoid duplicate processing."""
    now = datetime.now(timezone.utc).isoformat()
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO seen_sources (source_key, seen_at) VALUES (?, ?);",
                (source_key, now),
            )
            conn.commit()


def add_video(
    source_key: str,
    raw_path: str,
    account_name: Optional[str] = None,
    caption: Optional[str] = None,
    status: str = "NEW",
    duration: Optional[float] = None,
    qa_score: Optional[float] = None,
    cover_path: Optional[str] = None,
    db_path: Optional[Path] = None,
    content_hash: Optional[str] = None,
    platform: Optional[str] = None,
) -> Optional[int]:
    """Adds a new video record or ignores if duplicate source_key. Records seen_sources & optional content_hash."""
    now = datetime.now(timezone.utc).isoformat()
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO seen_sources (source_key, seen_at) VALUES (?, ?);",
                    (source_key, now),
                )
                if content_hash:
                    hash_scope = (platform or "all").strip().lower()
                    conn.execute(
                        "INSERT OR IGNORE INTO seen_sources (source_key, seen_at) VALUES (?, ?);",
                        (f"hash:{hash_scope}:{content_hash}", now),
                    )
                    if hash_scope == "all":
                        conn.execute(
                            "INSERT OR IGNORE INTO seen_sources (source_key, seen_at) VALUES (?, ?);",
                            (f"hash:global:{content_hash}", now),
                        )
            except Exception:
                pass

            try:
                cur = conn.execute(
                    """
                    INSERT INTO videos (
                        source_key, account_name, raw_path, caption, status,
                        duration, qa_score, cover_path, content_hash, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_key,
                        account_name,
                        raw_path,
                        caption,
                        status,
                        duration,
                        qa_score,
                        cover_path,
                        content_hash,
                        now,
                        now,
                    ),
                )
                conn.commit()
                return cur.lastrowid
            except sqlite3.IntegrityError:
                # Video already exists
                return None


def get_video_by_id(video_id: int, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    with get_db_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        return dict(row) if row else None


def get_video_by_source_key(source_key: str, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    with get_db_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM videos WHERE source_key = ?", (source_key,)).fetchone()
        return dict(row) if row else None


def exists_source_key(source_key: str, db_path: Optional[Path] = None) -> bool:
    """Checks whether a video with the given source_key already exists in videos or seen_sources."""
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT 1 FROM videos WHERE source_key = ?
            UNION
            SELECT 1 FROM seen_sources WHERE source_key = ?
            LIMIT 1;
            """,
            (source_key, source_key),
        ).fetchone()
        return row is not None


def exists_content_hash(
    content_hash: str,
    platform: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> bool:
    """Checks whether raw media content_hash was already queued/seen globally or on the target platform."""
    if not content_hash:
        return False
    scope = (platform or "all").strip().lower()
    if scope == "all":
        keys_to_check = [
            f"hash:all:{content_hash}",
            f"hash:global:{content_hash}",
            f"hash:instagram:{content_hash}",
            f"hash:vk:{content_hash}",
            f"hash:youtube:{content_hash}",
        ]
    else:
        keys_to_check = [f"hash:{scope}:{content_hash}", f"hash:global:{content_hash}", f"hash:all:{content_hash}"]
    placeholders = ",".join(["?"] * len(keys_to_check))
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            f"SELECT 1 FROM seen_sources WHERE source_key IN ({placeholders}) LIMIT 1;",
            keys_to_check,
        ).fetchone()
        if row is not None:
            return True
        if scope == "all":
            vrow = conn.execute(
                "SELECT 1 FROM videos WHERE content_hash = ? LIMIT 1;",
                (content_hash,),
            ).fetchone()
            return vrow is not None
        return False


def get_video_by_content_hash(
    content_hash: str,
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Returns the latest video record matching content_hash, if any."""
    if not content_hash:
        return None
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM videos WHERE content_hash = ? ORDER BY id DESC LIMIT 1;",
            (content_hash,),
        ).fetchone()
        return dict(row) if row else None


def prepare_video_for_immediate_publish(
    video_id: int,
    scheduled_at: str,
    db_path: Optional[Path] = None,
) -> bool:
    """
    Atomically promotes only NEEDS_REVIEW or APPROVED videos to APPROVED with scheduled_at
    under DB_WRITE_LOCK, preventing concurrent double-publish of PUBLISHING or POSTED rows.
    """
    now = datetime.now(timezone.utc).isoformat()
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            cur = conn.execute(
                """
                UPDATE videos
                SET status = 'APPROVED', scheduled_at = ?, updated_at = ?
                WHERE id = ? AND status IN ('NEEDS_REVIEW', 'APPROVED');
                """,
                (scheduled_at, now, video_id),
            )
            conn.commit()
            return cur.rowcount == 1


def claim_video_for_publishing(video_id: int, db_path: Optional[Path] = None) -> bool:
    """Atomically transitions video from APPROVED -> PUBLISHING to prevent double publication races."""
    now = datetime.now(timezone.utc).isoformat()
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            cur = conn.execute(
                "UPDATE videos SET status = 'PUBLISHING', updated_at = ? WHERE id = ? AND status = 'APPROVED';",
                (now, video_id),
            )
            conn.commit()
            return cur.rowcount == 1


def count_active_queue(db_path: Optional[Path] = None) -> int:
    """Returns count of active videos in queue ('NEW', 'PROCESSING', 'RENDERED', 'QA_PASSED', 'NEEDS_REVIEW', 'APPROVED', 'PUBLISHING')."""
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) as cnt FROM videos
            WHERE status IN ('NEW', 'PROCESSING', 'RENDERED', 'QA_PASSED', 'NEEDS_REVIEW', 'APPROVED', 'PUBLISHING')
            """
        ).fetchone()
        return int(row["cnt"]) if row else 0


def get_channel_cursor(channel: str, db_path: Optional[Path] = None) -> Dict[str, Any]:
    """Retrieves scraper cursor state for a public channel."""
    with get_db_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM channel_cursors WHERE channel = ?", (channel,)).fetchone()
        if row:
            return dict(row)
        return {
            "channel": channel,
            "newest_id": 0,
            "oldest_id": 0,
            "history_exhausted": 0,
            "last_checked_at": None,
        }


def update_channel_cursor(
    channel: str,
    newest_id: Optional[int] = None,
    oldest_id: Optional[int] = None,
    history_exhausted: Optional[int] = None,
    db_path: Optional[Path] = None,
) -> None:
    """Updates or inserts scraper cursor state for a public channel."""
    now = datetime.now(timezone.utc).isoformat()
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            cur = conn.execute("SELECT * FROM channel_cursors WHERE channel = ?", (channel,)).fetchone()
            if not cur:
                conn.execute(
                    """
                    INSERT INTO channel_cursors (channel, newest_id, oldest_id, history_exhausted, last_checked_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (channel, newest_id or 0, oldest_id or 0, history_exhausted or 0, now),
                )
            else:
                updates = ["last_checked_at = ?"]
                params = [now]
                if newest_id is not None:
                    updates.append("newest_id = MAX(newest_id, ?)")
                    params.append(newest_id)
                if oldest_id is not None and oldest_id > 0:
                    updates.append("oldest_id = CASE WHEN oldest_id = 0 THEN ? ELSE MIN(oldest_id, ?) END")
                    params.extend([oldest_id, oldest_id])
                if history_exhausted is not None:
                    updates.append("history_exhausted = ?")
                    params.append(history_exhausted)
                params.append(channel)
                conn.execute(f"UPDATE channel_cursors SET {', '.join(updates)} WHERE channel = ?", params)
            conn.commit()


def update_video(
    video_id: int,
    status: Optional[str] = None,
    rendered_path: Optional[str] = None,
    caption: Optional[str] = None,
    error_msg: Optional[str] = None,
    scheduled_at: Optional[str] = None,
    clear_scheduled_at: bool = False,
    ig_media_id: Optional[str] = None,
    account_name: Optional[str] = None,
    qa_score: Optional[float] = None,
    duration: Optional[float] = None,
    cover_path: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    updates = ["updated_at = ?"]
    params = [now]

    if status is not None:
        updates.append("status = ?")
        params.append(status)
    if rendered_path is not None:
        updates.append("rendered_path = ?")
        params.append(rendered_path)
    if caption is not None:
        updates.append("caption = ?")
        params.append(caption)
    if error_msg is not None:
        updates.append("error_msg = ?")
        params.append(error_msg)
    if clear_scheduled_at:
        updates.append("scheduled_at = NULL")
    elif scheduled_at is not None:
        updates.append("scheduled_at = ?")
        params.append(scheduled_at)
    if ig_media_id is not None:
        updates.append("ig_media_id = ?")
        params.append(ig_media_id)
    if account_name is not None:
        updates.append("account_name = ?")
        params.append(account_name)
    if qa_score is not None:
        updates.append("qa_score = ?")
        params.append(qa_score)
    if duration is not None:
        updates.append("duration = ?")
        params.append(duration)
    if cover_path is not None:
        updates.append("cover_path = ?")
        params.append(cover_path)

    params.append(video_id)
    query = f"UPDATE videos SET {', '.join(updates)} WHERE id = ?"

    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            conn.execute(query, params)
            conn.commit()


def get_stats(db_path: Optional[Path] = None) -> Dict[str, int]:
    """Returns counts of videos grouped by status."""
    with get_db_connection(db_path) as conn:
        cur = conn.execute("SELECT status, count(*) as cnt FROM videos GROUP BY status")
        counts = {row["status"]: row["cnt"] for row in cur.fetchall()}
        return {
            "NEW": counts.get("NEW", 0),
            "PROCESSING": counts.get("PROCESSING", 0),
            "NEEDS_REVIEW": counts.get("NEEDS_REVIEW", 0),
            "APPROVED": counts.get("APPROVED", 0),
            "PUBLISHING": counts.get("PUBLISHING", 0),
            "POSTED": counts.get("POSTED", 0),
            "REJECTED": counts.get("REJECTED", 0),
            "FAILED": counts.get("FAILED", 0),
            "TOTAL": sum(counts.values()),
        }


def get_latest_videos(limit: int = 20, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    with get_db_connection(db_path) as conn:
        cur = conn.execute(
            "SELECT * FROM videos ORDER BY id DESC LIMIT ?",
            (limit,)
        )
        return [dict(r) for r in cur.fetchall()]


def delete_video(video_id: int, db_path: Optional[Path] = None) -> bool:
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            cur = conn.execute("DELETE FROM videos WHERE id = ?", (video_id,))
            conn.commit()
            return cur.rowcount > 0


def get_videos_by_status(status: str, account_name: Optional[str] = None, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    with get_db_connection(db_path) as conn:
        if account_name:
            cur = conn.execute(
                "SELECT * FROM videos WHERE status = ? AND account_name = ? ORDER BY id ASC",
                (status, account_name),
            )
        else:
            cur = conn.execute(
                "SELECT * FROM videos WHERE status = ? ORDER BY id ASC",
                (status,),
            )
        return [dict(r) for r in cur.fetchall()]


def get_due_approved_videos(account_name: str, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Retrieves APPROVED videos whose scheduled_at is <= now (UTC), using robust timezone-aware comparison."""
    now_dt = datetime.now(timezone.utc)
    with get_db_connection(db_path) as conn:
        cur = conn.execute(
            """
            SELECT * FROM videos
            WHERE status = 'APPROVED'
              AND account_name = ?
            ORDER BY scheduled_at ASC, id ASC
            """,
            (account_name,),
        )
        results = []
        for r in cur.fetchall():
            row_dict = dict(r)
            sched_str = row_dict.get("scheduled_at")
            if not sched_str:
                results.append(row_dict)
                continue
            try:
                dt = datetime.fromisoformat(sched_str.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt <= now_dt:
                    results.append(row_dict)
            except Exception:
                if sched_str <= now_dt.isoformat():
                    results.append(row_dict)
        return results


def reject_all_pending(db_path: Optional[Path] = None) -> int:
    """Marks all NEEDS_REVIEW videos as REJECTED and returns count."""
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            cur = conn.execute("UPDATE videos SET status = 'REJECTED' WHERE status = 'NEEDS_REVIEW'")
            conn.commit()
            return cur.rowcount


def demote_approved_to_review(db_path: Optional[Path] = None) -> int:
    """Moves all APPROVED scheduled videos back to NEEDS_REVIEW and clears scheduled_at."""
    now = datetime.now(timezone.utc).isoformat()
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            cur = conn.execute(
                "UPDATE videos SET status = 'NEEDS_REVIEW', scheduled_at = NULL, updated_at = ? WHERE status = 'APPROVED'",
                (now,),
            )
            conn.commit()
            return cur.rowcount


def init_account(
    account_name: str,
    access_token: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            conn.execute(
                """
                INSERT INTO accounts_state (account_name, access_token, token_updated_at, is_paused)
                VALUES (?, ?, ?, 0)
                ON CONFLICT(account_name) DO UPDATE SET
                    access_token = COALESCE(excluded.access_token, accounts_state.access_token)
                """,
                (account_name, access_token or "", now if access_token else None),
            )
            conn.commit()


def get_account_state(account_name: str, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    with get_db_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM accounts_state WHERE account_name = ?", (account_name,)).fetchone()
        return dict(row) if row else None


def update_account_state(
    account_name: str,
    access_token: Optional[str] = None,
    token_updated_at: Optional[str] = None,
    is_paused: Optional[int] = None,
    pause_reason: Optional[str] = None,
    last_post_at: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> None:
    updates = []
    params = []

    if access_token is not None:
        updates.append("access_token = ?")
        params.append(access_token)
    if token_updated_at is not None:
        updates.append("token_updated_at = ?")
        params.append(token_updated_at)
    if is_paused is not None:
        updates.append("is_paused = ?")
        params.append(is_paused)
    if pause_reason is not None:
        updates.append("pause_reason = ?")
        params.append(pause_reason)
    if last_post_at is not None:
        updates.append("last_post_at = ?")
        params.append(last_post_at)

    if not updates:
        return

    params.append(account_name)
    query = f"UPDATE accounts_state SET {', '.join(updates)} WHERE account_name = ?"

    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO accounts_state (account_name, is_paused) VALUES (?, 0)",
                (account_name,),
            )
            conn.execute(query, params)
            conn.commit()


def set_account_paused(account_name: str, is_paused: bool, reason: Optional[str] = None, db_path: Optional[Path] = None) -> None:
    update_account_state(
        account_name=account_name,
        is_paused=1 if is_paused else 0,
        pause_reason=reason if is_paused else "",
        db_path=db_path,
    )


def get_daily_posted_count(account_name: Optional[str] = None, target_date: Optional[str] = None, db_path: Optional[Path] = None) -> int:
    """Returns number of videos posted on the given date (default: today MSK YYYY-MM-DD), converting UTC timestamps to MSK."""
    if target_date is None:
        target_date = datetime.now(MSK_TZ).strftime("%Y-%m-%d")
    try:
        # Filter in SQL to the target MSK calendar day +- 1 day (in ISO UTC) to avoid scanning old history
        day_start = datetime.strptime(target_date, "%Y-%m-%d").replace(tzinfo=MSK_TZ) - timedelta(hours=12)
        min_utc_iso = day_start.astimezone(timezone.utc).isoformat()
    except Exception:
        min_utc_iso = ""

    with get_db_connection(db_path) as conn:
        if account_name and min_utc_iso:
            cur = conn.execute(
                "SELECT updated_at FROM videos WHERE status = 'POSTED' AND account_name = ? AND updated_at >= ?",
                (account_name, min_utc_iso),
            )
        elif account_name:
            cur = conn.execute(
                "SELECT updated_at FROM videos WHERE status = 'POSTED' AND account_name = ?",
                (account_name,),
            )
        elif min_utc_iso:
            cur = conn.execute(
                "SELECT updated_at FROM videos WHERE status = 'POSTED' AND updated_at >= ?",
                (min_utc_iso,),
            )
        else:
            cur = conn.execute(
                "SELECT updated_at FROM videos WHERE status = 'POSTED'"
            )
        cnt = 0
        for r in cur.fetchall():
            ts_str = r["updated_at"]
            if not ts_str:
                continue
            try:
                dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt.astimezone(MSK_TZ).strftime("%Y-%m-%d") == target_date:
                    cnt += 1
            except Exception:
                if str(ts_str)[:10] == target_date:
                    cnt += 1
        return cnt


def get_daily_scheduled_count(account_name: Optional[str] = None, target_date: Optional[str] = None, db_path: Optional[Path] = None) -> int:
    """Returns number of APPROVED/PUBLISHING videos scheduled for the given date (default: today MSK YYYY-MM-DD)."""
    if target_date is None:
        target_date = datetime.now(MSK_TZ).strftime("%Y-%m-%d")
    with get_db_connection(db_path) as conn:
        if account_name:
            cur = conn.execute(
                "SELECT scheduled_at FROM videos WHERE status IN ('APPROVED', 'PUBLISHING') AND scheduled_at IS NOT NULL AND account_name = ?",
                (account_name,),
            )
        else:
            cur = conn.execute(
                "SELECT scheduled_at FROM videos WHERE status IN ('APPROVED', 'PUBLISHING') AND scheduled_at IS NOT NULL"
            )
        cnt = 0
        for r in cur.fetchall():
            ts_str = r["scheduled_at"]
            if not ts_str:
                continue
            try:
                dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt.astimezone(MSK_TZ).strftime("%Y-%m-%d") == target_date:
                    cnt += 1
            except Exception:
                if str(ts_str)[:10] == target_date:
                    cnt += 1
        return cnt


def recover_stuck_videos(db_path: Optional[Path] = None, stale_minutes: Optional[int] = None) -> Dict[str, int]:
    """
    Recovers videos stuck in intermediate states due to crashes, restarts, or hung workers:
    - PROCESSING -> NEW (if raw_path exists, otherwise FAILED)
    - PUBLISHING -> APPROVED (so they can be safely retried)
    When stale_minutes is set (runtime sweep), recovers only rows older than stale_minutes.
    """
    recovered_proc = 0
    failed_proc = 0
    recovered_pub = 0
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    cutoff_dt = (now_dt - timedelta(minutes=stale_minutes)) if stale_minutes is not None else None

    def _is_stale(ts_str: Optional[str]) -> bool:
        if cutoff_dt is None:
            return True
        if not ts_str:
            return True
        try:
            dt = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt <= cutoff_dt
        except Exception:
            return True

    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            proc_rows = conn.execute("SELECT id, raw_path, updated_at FROM videos WHERE status = 'PROCESSING'").fetchall()
            for r in proc_rows:
                if not _is_stale(r["updated_at"]):
                    continue
                vid_id = r["id"]
                raw_p = resolve_project_path(r["raw_path"])
                if raw_p and raw_p.exists():
                    conn.execute("UPDATE videos SET status = 'NEW', updated_at = ? WHERE id = ?", (now_iso, vid_id))
                    recovered_proc += 1
                else:
                    conn.execute(
                        "UPDATE videos SET status = 'FAILED', error_msg = 'Raw input file missing after restart', updated_at = ? WHERE id = ?",
                        (now_iso, vid_id),
                    )
                    failed_proc += 1

            pub_rows = conn.execute("SELECT id, updated_at FROM videos WHERE status = 'PUBLISHING'").fetchall()
            for r in pub_rows:
                if not _is_stale(r["updated_at"]):
                    continue
                conn.execute(
                    "UPDATE videos SET status = 'APPROVED', updated_at = ? WHERE id = ? AND status = 'PUBLISHING'",
                    (now_iso, r["id"]),
                )
                recovered_pub += 1
            conn.commit()

    return {
        "recovered_processing": recovered_proc,
        "failed_processing": failed_proc,
        "recovered_publishing": recovered_pub,
    }


def delete_account(account_name: str, db_path: Optional[Path] = None) -> bool:
    """Removes an account completely from accounts_state."""
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            cur = conn.execute("DELETE FROM accounts_state WHERE account_name = ?", (account_name,))
            conn.commit()
            return cur.rowcount > 0


def clear_history(
    statuses: Tuple[str, ...] = ("REJECTED", "FAILED", "POSTED"),
    delete_files: bool = True,
    db_path: Optional[Path] = None,
) -> Dict[str, int]:
    """
    Purges historical test video records with specified statuses from SQLite
    and deletes any lingering media files on disk (outside DB_WRITE_LOCK).
    Preserves seen_sources so previously processed/rejected source keys are never re-downloaded.
    Returns dictionary with deleted count per status.
    """
    results: Dict[str, int] = {}
    files_to_delete: List[Optional[str]] = []
    placeholders = ",".join(["?"] * len(statuses))
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            if delete_files:
                rows = conn.execute(
                    f"SELECT raw_path, rendered_path FROM videos WHERE status IN ({placeholders})",
                    statuses,
                ).fetchall()
                for r in rows:
                    files_to_delete.extend([r["raw_path"], r["rendered_path"]])

            for s in statuses:
                cur = conn.execute("DELETE FROM videos WHERE status = ?", (s,))
                results[s] = cur.rowcount
            conn.commit()

    if delete_files:
        for p_val in files_to_delete:
            if p_val:
                try:
                    f = resolve_project_path(p_val)
                    if f and f.exists():
                        f.unlink(missing_ok=True)
                    if f:
                        thumb = f.with_suffix(".thumb.jpg")
                        if thumb.exists():
                            thumb.unlink(missing_ok=True)
                except Exception:
                    pass

    return results


