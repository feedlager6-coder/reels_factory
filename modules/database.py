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
    conn.execute("PRAGMA foreign_keys=ON;")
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


def _add_video_on_conn(
    conn,
    source_key: str,
    raw_path: str,
    account_name: Optional[str] = None,
    caption: Optional[str] = None,
    status: str = "NEW",
    duration: Optional[float] = None,
    qa_score: Optional[float] = None,
    cover_path: Optional[str] = None,
    content_hash: Optional[str] = None,
    platform: Optional[str] = None,
) -> Optional[int]:
    """Inserts a video atomically on an open DB_WRITE_LOCK-held connection using SAVEPOINT."""
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("SAVEPOINT sp_add_video;")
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
        conn.execute("RELEASE SAVEPOINT sp_add_video;")
        return cur.lastrowid
    except sqlite3.IntegrityError:
        conn.execute("ROLLBACK TO SAVEPOINT sp_add_video;")
        conn.execute("RELEASE SAVEPOINT sp_add_video;")
        return None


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
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            vid_id = _add_video_on_conn(
                conn,
                source_key=source_key,
                raw_path=raw_path,
                account_name=account_name,
                caption=caption,
                status=status,
                duration=duration,
                qa_score=qa_score,
                cover_path=cover_path,
                content_hash=content_hash,
                platform=platform,
            )
            conn.commit()
            return vid_id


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


ACTIVE_QUEUE_STATUSES = ("NEW", "PROCESSING", "RENDERED", "QA_PASSED", "NEEDS_REVIEW", "APPROVED", "PUBLISHING", "MANUAL_READY")


def count_active_queue(db_path: Optional[Path] = None) -> int:
    """Returns count of active videos in queue ('NEW', 'PROCESSING', 'RENDERED', 'QA_PASSED', 'NEEDS_REVIEW', 'APPROVED', 'PUBLISHING', 'MANUAL_READY')."""
    placeholders = ",".join(["?"] * len(ACTIVE_QUEUE_STATUSES))
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            f"SELECT COUNT(*) as cnt FROM videos WHERE status IN ({placeholders})",
            ACTIVE_QUEUE_STATUSES,
        ).fetchone()
        return int(row["cnt"]) if row else 0


def get_queue_counts_by_account(db_path: Optional[Path] = None) -> Dict[str, int]:
    """Returns active queue counts keyed by account_name."""
    placeholders = ",".join(["?"] * len(ACTIVE_QUEUE_STATUSES))
    try:
        with get_db_connection(db_path) as conn:
            rows = conn.execute(
                f"SELECT COALESCE(NULLIF(account_name, ''), 'acc1') AS acc, COUNT(*) AS cnt "
                f"FROM videos WHERE status IN ({placeholders}) GROUP BY acc",
                ACTIVE_QUEUE_STATUSES,
            ).fetchall()
            return {str(r["acc"]): int(r["cnt"] or 0) for r in rows}
    except sqlite3.OperationalError:
        return {}


def get_paused_account_names(db_path: Optional[Path] = None) -> set:
    """Returns set of account names currently paused in accounts_state."""
    try:
        with get_db_connection(db_path) as conn:
            rows = conn.execute("SELECT account_name FROM accounts_state WHERE is_paused = 1").fetchall()
            return {str(r["account_name"]) for r in rows if r["account_name"]}
    except sqlite3.OperationalError:
        return set()


def get_active_queue_snapshot(db_path: Optional[Path] = None) -> Tuple[int, Dict[str, int], set]:
    """Atomically reads (total_active, by_account, paused_accounts) inside a single SQLite connection."""
    placeholders = ",".join(["?"] * len(ACTIVE_QUEUE_STATUSES))
    try:
        with get_db_connection(db_path) as conn:
            rows = conn.execute(
                f"SELECT COALESCE(NULLIF(account_name, ''), 'acc1') AS acc, COUNT(*) AS cnt "
                f"FROM videos WHERE status IN ({placeholders}) GROUP BY acc",
                ACTIVE_QUEUE_STATUSES,
            ).fetchall()
            by_acc = {str(r["acc"]): int(r["cnt"] or 0) for r in rows}
            p_rows = conn.execute("SELECT account_name FROM accounts_state WHERE is_paused = 1").fetchall()
            paused = {str(r["account_name"]) for r in p_rows if r["account_name"]}
            return sum(by_acc.values()), by_acc, paused
    except sqlite3.OperationalError:
        return 0, {}, set()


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
        if error_msg == "":
            updates.append("error_msg = NULL")
        else:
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


def get_daily_posted_count(
    account_name: Optional[str] = None,
    target_date: Optional[str] = None,
    db_path: Optional[Path] = None,
    include_manual_ready: bool = False,
) -> int:
    """Returns number of videos posted on the given date (default: today MSK YYYY-MM-DD), converting UTC timestamps to MSK."""
    if target_date is None:
        target_date = datetime.now(MSK_TZ).strftime("%Y-%m-%d")
    try:
        # Filter in SQL to the target MSK calendar day +- 1 day (in ISO UTC) to avoid scanning old history
        day_start = datetime.strptime(target_date, "%Y-%m-%d").replace(tzinfo=MSK_TZ) - timedelta(hours=12)
        min_utc_iso = day_start.astimezone(timezone.utc).isoformat()
    except Exception:
        min_utc_iso = ""

    status_filter = "status IN ('POSTED', 'MANUAL_READY')" if include_manual_ready else "status = 'POSTED'"
    with get_db_connection(db_path) as conn:
        if account_name and min_utc_iso:
            cur = conn.execute(
                f"SELECT updated_at FROM videos WHERE {status_filter} AND account_name = ? AND updated_at >= ?",
                (account_name, min_utc_iso),
            )
        elif account_name:
            cur = conn.execute(
                f"SELECT updated_at FROM videos WHERE {status_filter} AND account_name = ?",
                (account_name,),
            )
        elif min_utc_iso:
            cur = conn.execute(
                f"SELECT updated_at FROM videos WHERE {status_filter} AND updated_at >= ?",
                (min_utc_iso,),
            )
        else:
            cur = conn.execute(
                f"SELECT updated_at FROM videos WHERE {status_filter}"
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


def purge_queue_scope(
    account_name: Optional[str] = None,
    platform: Optional[str] = None,
    cfg: Optional[Dict[str, Any]] = None,
    statuses: Tuple[str, ...] = ("NEW", "PENDING_VOD", "PROCESSING", "RENDERED", "QA_PASSED", "NEEDS_REVIEW", "APPROVED", "MANUAL_READY"),
    db_path: Optional[Path] = None,
) -> Dict[str, int]:
    """
    Clears queued/pending videos (never interrupting an active PUBLISHING upload)
    for a specific account, platform, or all accounts, deleting unreferenced files on disk
    and preserving seen_sources so rejected items are not re-downloaded.
    """
    from modules.config import get_account_platform, load_config

    if cfg is None and platform:
        cfg = load_config()

    norm_plat = str(platform or "").strip().lower() if platform else ""
    now = datetime.now(timezone.utc).isoformat()
    placeholders = ",".join(["?"] * len(statuses))
    candidate_files: List[Path] = []
    still_referenced: set = set()
    cleared_ids: List[int] = []
    cleared_clone_src_keys: List[str] = []
    cleared_ids_and_clone_keys: List[Tuple[int, str]] = []
    cleared_clone_id_suffixes: List[Tuple[int, str]] = []
    cleared_plat_hashes: List[Tuple[str, str]] = []

    def _norm_path_key(p: Optional[Path]) -> str:
        if p is None:
            return ""
        try:
            return str(p.resolve())
        except Exception:
            return str(p)

    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            rows = conn.execute(
                f"SELECT id, account_name, source_key, content_hash, raw_path, rendered_path FROM videos WHERE status IN ({placeholders})",
                statuses,
            ).fetchall()
            for r in rows:
                acc = str(r["account_name"] or "acc1")
                if account_name and acc != account_name:
                    continue
                row_plat = get_account_platform(acc, cfg)
                if norm_plat and row_plat != norm_plat:
                    continue
                vid_id = int(r["id"])
                cleared_ids.append(vid_id)
                sk = str(r["source_key"] or "")
                if f"__to_{acc}" in sk:
                    cleared_clone_src_keys.append(sk)
                    cleared_ids_and_clone_keys.append((vid_id, sk))
                cleared_clone_id_suffixes.append((vid_id, acc))
                if (account_name or norm_plat) and r["content_hash"]:
                    cleared_plat_hashes.append((row_plat, str(r["content_hash"])))
                for p_col in (r["rendered_path"], r["raw_path"]):
                    if p_col:
                        rp = resolve_project_path(p_col)
                        if rp:
                            candidate_files.append(rp)

            if cleared_ids:
                id_ph = ",".join(["?"] * len(cleared_ids))
                conn.execute(
                    f"""
                    UPDATE videos
                    SET status = 'REJECTED', scheduled_at = NULL, rendered_path = NULL, raw_path = NULL, updated_at = ?
                    WHERE id IN ({id_ph})
                    """,
                    [now, *cleared_ids],
                )
                # Rename source_key on purged clone rows so user can re-clone cleanly later if needed
                for vid_id_cl, c_sk in cleared_ids_and_clone_keys:
                    conn.execute(
                        "UPDATE videos SET source_key = ? WHERE id = ?",
                        (f"{c_sk}__purged_{vid_id_cl}", vid_id_cl),
                    )
                # Allow re-cloning explicitly purged clone rows if target queue was cleared
                for c_sk in cleared_clone_src_keys:
                    conn.execute("DELETE FROM seen_sources WHERE source_key = ?", (c_sk,))
                for _, acc_k in cleared_clone_id_suffixes:
                    conn.execute("DELETE FROM seen_sources WHERE source_key LIKE ?", (f"clone:%:{acc_k}",))
                for p_plat, p_hash in cleared_plat_hashes:
                    # Only clear platform hash if no POSTED or active row on THAT platform still uses it
                    other_rows = conn.execute(
                        "SELECT account_name FROM videos WHERE content_hash = ? AND status IN ('NEW','PENDING_VOD','PROCESSING','RENDERED','QA_PASSED','NEEDS_REVIEW','APPROVED','PUBLISHING','MANUAL_READY','POSTED')",
                        (p_hash,),
                    ).fetchall()
                    same_plat_active = any(
                        get_account_platform(str(rr["account_name"] or "acc1"), cfg) == p_plat
                        for rr in other_rows
                    )
                    if not same_plat_active:
                        conn.execute("DELETE FROM seen_sources WHERE source_key = ?", (f"hash:{p_plat}:{p_hash}",))
                conn.commit()

            ref_rows = conn.execute(
                "SELECT raw_path, rendered_path FROM videos WHERE status NOT IN ('REJECTED', 'FAILED', 'POSTED')"
            ).fetchall()
            for rr in ref_rows:
                for p_col in (rr["rendered_path"], rr["raw_path"]):
                    if p_col:
                        rp = resolve_project_path(p_col)
                        if rp:
                            still_referenced.add(_norm_path_key(rp))

    files_removed = 0
    for fp in candidate_files:
        if _norm_path_key(fp) in still_referenced:
            continue
        try:
            if fp.exists():
                fp.unlink(missing_ok=True)
                files_removed += 1
            thumb = fp.with_suffix(".thumb.jpg")
            if thumb.exists():
                thumb.unlink(missing_ok=True)
        except Exception:
            pass

    return {"cleared": len(cleared_ids), "files_removed": files_removed}


def clone_ready_videos_to_account(
    source_account: str,
    target_account: str,
    cfg: Optional[Dict[str, Any]] = None,
    limit: int = 10,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Clones already-rendered vertical videos from source_account (APPROVED / NEEDS_REVIEW)
    into target_account using hardlinks (0 extra Volume MB where supported) or copy fallback,
    enforcing atomic target-platform deduplication and scheduling safely.
    """
    import os
    import re
    import shutil
    import uuid
    from modules.config import get_account_platform, load_config
    from modules.publisher import schedule_video_time

    if cfg is None:
        cfg = load_config()
    if source_account == target_account:
        return {"cloned": 0, "skipped": 0, "items": []}

    accounts = (cfg.get("accounts") or {}) if isinstance(cfg, dict) else {}
    target_cfg = accounts.get(target_account)
    if not isinstance(target_cfg, dict):
        return {"cloned": 0, "skipped": 0, "items": []}

    target_plat = get_account_platform(target_account, cfg)
    tg_cfg = (cfg.get("telegram") or {}) if isinstance(cfg, dict) else {}
    autopilot = bool(cfg.get("autopilot", False) or tg_cfg.get("autopilot", False))
    safe_tgt = re.sub(r"[^a-zA-Z0-9_-]+", "_", target_account).strip("_") or "acc"
    known_accs_pattern = "|".join(re.escape(str(k)) for k in accounts.keys()) if accounts else ""

    with get_db_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM videos
            WHERE account_name = ? AND status IN ('APPROVED', 'NEEDS_REVIEW')
            ORDER BY COALESCE(scheduled_at, created_at) ASC, id ASC
            """,
            (source_account,),
        ).fetchall()

    cloned_items: List[Dict[str, Any]] = []
    skipped = 0

    for r in rows:
        if len(cloned_items) >= max(1, int(limit)):
            break
        orig = dict(r)
        src_mp4 = resolve_project_path(orig.get("rendered_path"))
        if not src_mp4 or not src_mp4.exists():
            skipped += 1
            continue

        orig_id = int(orig["id"])
        raw_sk = str(orig.get("source_key") or f"vid_{orig_id}")
        base_src = re.sub(r"__to_[A-Za-z0-9_-]+$", "", raw_sk)
        if known_accs_pattern:
            base_src = re.sub(rf"__(?:{known_accs_pattern})$", "", base_src)
        clone_src_key = f"{base_src}__to_{target_account}"
        clone_id_key = f"clone:{orig_id}:{target_account}"
        c_hash = orig.get("content_hash")

        dst_mp4 = src_mp4.parent / f"{src_mp4.stem}__to_{safe_tgt}_{uuid.uuid4().hex[:6]}{src_mp4.suffix}"
        try:
            try:
                os.link(src_mp4, dst_mp4)
            except OSError:
                shutil.copy2(src_mp4, dst_mp4)
        except Exception:
            dst_mp4.unlink(missing_ok=True)
            skipped += 1
            continue

        caption = str(orig.get("caption") or "").strip() or str(target_cfg.get("default_caption") or "").strip()
        target_status = "APPROVED" if (orig.get("status") == "APPROVED" or autopilot) else "NEEDS_REVIEW"
        sched_at = schedule_video_time(target_account, cfg, db_path=db_path) if target_status == "APPROVED" else None
        now_iso = datetime.now(timezone.utc).isoformat()

        new_id: Optional[int] = None
        dup_found = False
        with DB_WRITE_LOCK:
            with get_db_connection(db_path) as conn:
                if conn.execute(
                    "SELECT 1 FROM seen_sources WHERE source_key IN (?, ?) LIMIT 1",
                    (clone_src_key, clone_id_key),
                ).fetchone():
                    dup_found = True
                elif conn.execute(
                    "SELECT 1 FROM videos WHERE source_key = ? AND status != 'REJECTED' LIMIT 1",
                    (clone_src_key,),
                ).fetchone():
                    dup_found = True
                elif c_hash:
                    if conn.execute(
                        "SELECT 1 FROM seen_sources WHERE source_key = ? LIMIT 1",
                        (f"hash:{target_plat}:{c_hash}",),
                    ).fetchone() or conn.execute(
                        "SELECT 1 FROM videos WHERE account_name = ? AND content_hash = ? AND status != 'REJECTED' LIMIT 1",
                        (target_account, c_hash),
                    ).fetchone():
                        dup_found = True

                if not dup_found:
                    try:
                        conn.execute(
                            "INSERT OR IGNORE INTO seen_sources (source_key, seen_at) VALUES (?, ?);",
                            (clone_src_key, now_iso),
                        )
                        conn.execute(
                            "INSERT OR IGNORE INTO seen_sources (source_key, seen_at) VALUES (?, ?);",
                            (clone_id_key, now_iso),
                        )
                        if c_hash:
                            conn.execute(
                                "INSERT OR IGNORE INTO seen_sources (source_key, seen_at) VALUES (?, ?);",
                                (f"hash:{target_plat}:{c_hash}", now_iso),
                            )
                        cur = conn.execute(
                            """
                            INSERT INTO videos (
                                source_key, account_name, raw_path, rendered_path, caption, status,
                                scheduled_at, duration, qa_score, cover_path, content_hash, created_at, updated_at
                            )
                            VALUES (?, ?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                clone_src_key,
                                target_account,
                                str(dst_mp4),
                                caption,
                                target_status,
                                sched_at,
                                orig.get("duration"),
                                orig.get("qa_score"),
                                orig.get("cover_path"),
                                c_hash,
                                now_iso,
                                now_iso,
                            ),
                        )
                        conn.commit()
                        new_id = cur.lastrowid
                    except sqlite3.IntegrityError:
                        new_id = None

        if dup_found or not new_id:
            dst_mp4.unlink(missing_ok=True)
            skipped += 1
            continue

        cloned_items.append({
            "id": new_id,
            "source_id": orig_id,
            "account_name": target_account,
            "status": target_status,
            "scheduled_at": sched_at,
        })

    return {"cloned": len(cloned_items), "skipped": skipped, "items": cloned_items}


