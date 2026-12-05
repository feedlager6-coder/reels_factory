"""Reels Factory v2 relational data layer (SQLite DELETE-mode now, PostgreSQL-compatible schema).

Supports per-call `db_path` isolation for tests, non-resurrecting initial seed state,
atomic quota metering in workspace timezone, safe ref-counted media blobs,
and sync with `modules.config` Telegram channel helpers.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

import modules.database as _db
from modules.config import (
    PROJECT_ROOT,
    add_telegram_channel,
    get_logger,
    load_config,
    remove_telegram_channel,
)
from modules.database import DB_WRITE_LOCK, get_db_connection, init_db
from modules.v2_security import ensure_safe_path_within, validate_tracked_source

logger = get_logger("v2_db")
_V2_INIT_LOCK = threading.Lock()
_V2_INITIALIZED_DBS: Set[str] = set()
_V2_SEEDED_DBS: Set[str] = set()
_PROD_DEFAULT_DB_PATH: str = str(_db.DEFAULT_DB_PATH.resolve())


def _resolve_db_path(db_path: Optional[Path]) -> Path:
    return db_path if db_path is not None else _db.DEFAULT_DB_PATH


def _is_prod_db_and_config(db_path: Optional[Path], target_db: Path) -> bool:
    return db_path is None or str(target_db.resolve()) == str(_db.DEFAULT_DB_PATH.resolve())


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today_in_tz(tz_name: str) -> str:
    key = tz_name or "Europe/Moscow"
    try:
        tz = ZoneInfo(key)
    except Exception:
        tz = {
            "Europe/Moscow": timezone(timedelta(hours=3)),
            "Europe/Kyiv": timezone(timedelta(hours=2)),
            "Asia/Almaty": timezone(timedelta(hours=5)),
        }.get(key, timezone.utc)
    return datetime.now(tz).strftime("%Y-%m-%d")


def compute_interval_iou(s1: float, e1: float, s2: float, e2: float) -> float:
    """Computes Intersection-over-Union [0..1] for two [start_s, end_s] intervals."""
    inter = max(0.0, min(e1, e2) - max(s1, s2))
    if inter <= 0.0:
        return 0.0
    union = max(e1, e2) - min(s1, s2)
    return inter / union if union > 0 else 0.0


def init_v2_db(db_path: Optional[Path] = None, seed_defaults: Optional[bool] = None) -> None:
    """Initializes v2 schema safely (supports temp test db_path without mutating prod config)."""
    target_db = _resolve_db_path(db_path)
    cache_key = str(target_db.resolve())
    should_seed = (db_path is None) if seed_defaults is None else bool(seed_defaults)

    with _V2_INIT_LOCK:
        schema_ready = cache_key in _V2_INITIALIZED_DBS and target_db.exists()
        if not schema_ready:
            _V2_SEEDED_DBS.discard(cache_key)
        seed_ready = (not should_seed) or (cache_key in _V2_SEEDED_DBS)
        if schema_ready and seed_ready:
            return
        if not schema_ready:
            _create_v2_schema(target_db)
        _V2_INITIALIZED_DBS.add(cache_key)
        if should_seed and cache_key not in _V2_SEEDED_DBS:
            _seed_v2_initial_data(target_db)
            _V2_SEEDED_DBS.add(cache_key)


def _create_v2_schema(target_db: Path) -> None:
    init_db(target_db)
    with DB_WRITE_LOCK:
        with get_db_connection(target_db) as conn:
            conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS v2_meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS v2_workspaces (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        workspace_key TEXT UNIQUE NOT NULL,
                        name TEXT NOT NULL DEFAULT 'Reels Agency #1',
                        timezone TEXT NOT NULL DEFAULT 'Europe/Moscow',
                        locale TEXT NOT NULL DEFAULT 'ru',
                        plan_tier TEXT NOT NULL DEFAULT 'starter',
                        plan_expires_at TEXT,
                        asr_seconds_quota_month INTEGER NOT NULL DEFAULT 7200,
                        storage_bytes_quota INTEGER NOT NULL DEFAULT 2147483648,
                        tg_linked_username TEXT DEFAULT '@yusup_admin',
                        tg_notify_review INTEGER NOT NULL DEFAULT 1,
                        tg_notify_manual INTEGER NOT NULL DEFAULT 1,
                        tg_notify_summary INTEGER NOT NULL DEFAULT 0,
                        groq_api_key_set INTEGER NOT NULL DEFAULT 0,
                        gemini_api_key_set INTEGER NOT NULL DEFAULT 0,
                        r2_mode TEXT NOT NULL DEFAULT 'managed',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS v2_presets (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        workspace_id INTEGER NOT NULL DEFAULT 1,
                        preset_key TEXT NOT NULL,
                        name TEXT NOT NULL,
                        layout_mode TEXT NOT NULL DEFAULT 'gaming_split',
                        shape TEXT NOT NULL DEFAULT 'rounded_square',
                        corner_radius INTEGER NOT NULL DEFAULT 28,
                        circle_border_px INTEGER NOT NULL DEFAULT 4,
                        mirror_circle INTEGER NOT NULL DEFAULT 0,
                        monetization_safe INTEGER NOT NULL DEFAULT 1,
                        bg_dim REAL NOT NULL DEFAULT 0.15,
                        bg_blur INTEGER NOT NULL DEFAULT 0,
                        bg_asset TEXT DEFAULT '',
                        slime_asset TEXT DEFAULT '',
                        music_mode TEXT NOT NULL DEFAULT 'auto',
                        music_volume REAL NOT NULL DEFAULT 0.15,
                        ducking_strength TEXT NOT NULL DEFAULT 'x4',
                        end_fade_s REAL NOT NULL DEFAULT 0.5,
                        banner_asset TEXT DEFAULT '',
                        banner_y INTEGER NOT NULL DEFAULT 140,
                        banner_scale REAL NOT NULL DEFAULT 1.0,
                        banner_x_offset INTEGER NOT NULL DEFAULT 0,
                        circle_y INTEGER NOT NULL DEFAULT 760,
                        circle_size INTEGER NOT NULL DEFAULT 620,
                        circle_x_offset INTEGER NOT NULL DEFAULT 0,
                        circle_shadow INTEGER NOT NULL DEFAULT 1,
                        music_asset TEXT DEFAULT '',
                        crop_coords_json TEXT DEFAULT '{"x":0.5,"y":0.18,"w":0.32,"h":0.32}',
                        subtitles_enabled INTEGER NOT NULL DEFAULT 1,
                        subtitle_style_json TEXT DEFAULT '{"font":"Inter Black","highlight":"#FF9F0A","words_per_line":"1-3"}',
                        hook_enabled INTEGER NOT NULL DEFAULT 1,
                        hook_style TEXT NOT NULL DEFAULT 'dark_pill',
                        hook_mode TEXT NOT NULL DEFAULT 'ai_auto',
                        hook_bank_json TEXT DEFAULT '["ДОСМОТРИ ДО КОНЦА 😱","ЧТО ОН СДЕЛАЛ?!","ЖЕСТКИЙ МОМЕНТ НА СТРИМЕ"]',
                        uniquify_enabled INTEGER NOT NULL DEFAULT 1,
                        crf_quality INTEGER NOT NULL DEFAULT 22,
                        max_duration_s REAL NOT NULL DEFAULT 59.4,
                        updated_at TEXT NOT NULL,
                        UNIQUE (workspace_id, preset_key)
                    );

                    CREATE TABLE IF NOT EXISTS v2_sources (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        workspace_id INTEGER NOT NULL DEFAULT 1,
                        source_type TEXT NOT NULL,
                        handle_or_url TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        is_private INTEGER NOT NULL DEFAULT 0,
                        is_live INTEGER NOT NULL DEFAULT 0,
                        is_demo INTEGER NOT NULL DEFAULT 0,
                        live_duration_label TEXT DEFAULT '',
                        scan_state TEXT DEFAULT 'idle',
                        scan_progress INTEGER NOT NULL DEFAULT 0,
                        auto_collect_enabled INTEGER NOT NULL DEFAULT 1,
                        distribution_mode TEXT NOT NULL DEFAULT 'crosspost',
                        min_duration_s INTEGER NOT NULL DEFAULT 3,
                        max_duration_s INTEGER NOT NULL DEFAULT 85,
                        max_queue_buffer INTEGER NOT NULL DEFAULT 25,
                        last_checked_at TEXT,
                        created_at TEXT NOT NULL,
                        UNIQUE (workspace_id, source_type, handle_or_url)
                    );

                    CREATE TABLE IF NOT EXISTS v2_source_targets (
                        source_id INTEGER NOT NULL,
                        workspace_id INTEGER NOT NULL DEFAULT 1,
                        account_key TEXT NOT NULL,
                        PRIMARY KEY (source_id, account_key),
                        FOREIGN KEY (source_id) REFERENCES v2_sources(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS v2_global_vod_index (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        platform TEXT NOT NULL,
                        external_vod_id TEXT NOT NULL,
                        is_public_vod INTEGER NOT NULL DEFAULT 1,
                        streamer_handle TEXT NOT NULL,
                        vod_title TEXT NOT NULL,
                        vod_duration_s INTEGER NOT NULL DEFAULT 0,
                        chat_summary_gz_path TEXT,
                        expires_at TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        UNIQUE (platform, external_vod_id)
                    );

                    CREATE TABLE IF NOT EXISTS v2_clip_candidates (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        workspace_id INTEGER NOT NULL DEFAULT 1,
                        source_id INTEGER,
                        vod_id INTEGER,
                        platform TEXT NOT NULL DEFAULT 'twitch',
                        external_vod_id TEXT NOT NULL,
                        title TEXT NOT NULL DEFAULT '',
                        hook_text TEXT NOT NULL DEFAULT '',
                        start_s REAL NOT NULL,
                        end_s REAL NOT NULL,
                        peak_chat_zscore REAL NOT NULL DEFAULT 1.0,
                        peak_chat_cpm INTEGER NOT NULL DEFAULT 0,
                        peak_audio_db REAL NOT NULL DEFAULT 0.0,
                        is_quiet_clutch INTEGER NOT NULL DEFAULT 0,
                        has_dmca_mute INTEGER NOT NULL DEFAULT 0,
                        collision_count INTEGER NOT NULL DEFAULT 0,
                        rank_label TEXT NOT NULL DEFAULT 'Топ-5% стрима',
                        checklist_json TEXT NOT NULL DEFAULT '{}',
                        transcript_snippet TEXT NOT NULL DEFAULT '',
                        word_timestamps_json TEXT DEFAULT '[]',
                        sparkline_json TEXT DEFAULT '[]',
                        grid_preview_url TEXT DEFAULT '',
                        preset_key TEXT DEFAULT 'tg_circles',
                        status TEXT NOT NULL DEFAULT 'TRIAGE_NEW',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS v2_vod_claims (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        vod_id INTEGER,
                        platform TEXT NOT NULL,
                        external_vod_id TEXT NOT NULL,
                        workspace_id INTEGER NOT NULL DEFAULT 1,
                        candidate_id INTEGER,
                        start_s REAL NOT NULL,
                        end_s REAL NOT NULL,
                        created_at TEXT NOT NULL,
                        UNIQUE (platform, external_vod_id, workspace_id, candidate_id)
                    );

                    CREATE TABLE IF NOT EXISTS v2_media_blobs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        workspace_id INTEGER NOT NULL DEFAULT 1,
                        storage_backend TEXT NOT NULL DEFAULT 'nvme',
                        storage_key TEXT UNIQUE NOT NULL,
                        sha256 TEXT NOT NULL,
                        size_bytes INTEGER NOT NULL DEFAULT 0,
                        ref_count INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS v2_assets (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        workspace_id INTEGER,
                        is_system_shared INTEGER NOT NULL DEFAULT 0,
                        asset_type TEXT NOT NULL,
                        category TEXT NOT NULL DEFAULT 'Общее',
                        display_name TEXT NOT NULL,
                        filename TEXT NOT NULL,
                        storage_key TEXT NOT NULL,
                        size_bytes INTEGER NOT NULL DEFAULT 0,
                        duration_s REAL NOT NULL DEFAULT 0.0,
                        is_default_ig_cover INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS v2_workspace_usage_daily (
                        workspace_id INTEGER NOT NULL DEFAULT 1,
                        usage_date TEXT NOT NULL,
                        asr_seconds_used INTEGER NOT NULL DEFAULT 0,
                        render_seconds_used INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (workspace_id, usage_date)
                    );
                    """
                )
            # Idempotent additive schema migrations for existing volumes
            migrations = [
                ("v2_presets", "slime_asset", "ALTER TABLE v2_presets ADD COLUMN slime_asset TEXT DEFAULT ''"),
                ("v2_presets", "banner_x_offset", "ALTER TABLE v2_presets ADD COLUMN banner_x_offset INTEGER NOT NULL DEFAULT 0"),
                ("v2_presets", "circle_x_offset", "ALTER TABLE v2_presets ADD COLUMN circle_x_offset INTEGER NOT NULL DEFAULT 0"),
                ("v2_presets", "circle_shadow", "ALTER TABLE v2_presets ADD COLUMN circle_shadow INTEGER NOT NULL DEFAULT 1"),
                ("v2_presets", "music_asset", "ALTER TABLE v2_presets ADD COLUMN music_asset TEXT DEFAULT ''"),
                ("v2_sources", "is_demo", "ALTER TABLE v2_sources ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0"),
                ("v2_clip_candidates", "is_demo", "ALTER TABLE v2_clip_candidates ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0"),
            ]
            for tbl, col, stmt in migrations:
                cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if col not in cols:
                    conn.execute(stmt)
            # Only migrate default 23 -> 22 once cleanly so explicit user choices of 23 persist across restarts
            mig_row = conn.execute(
                "SELECT value FROM v2_meta WHERE key = 'crf_23_to_22_migrated'"
            ).fetchone() if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='v2_meta'").fetchone() else None
            if not mig_row:
                conn.execute("CREATE TABLE IF NOT EXISTS v2_meta (key TEXT PRIMARY KEY, value TEXT)")
                conn.execute("UPDATE v2_presets SET crf_quality = 22 WHERE crf_quality = 23")
                conn.execute("INSERT OR REPLACE INTO v2_meta (key, value) VALUES ('crf_23_to_22_migrated', '1')")


def _seed_v2_initial_data(db_path: Path) -> None:
    """Seeds default workspace, presets, and starter demo sources ONCE (never resurrects deleted items)."""
    now = _utc_now_iso()
    cfg = load_config()
    tg_cfg = cfg.get("telegram") or {}
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            done_flag = conn.execute("SELECT value FROM v2_meta WHERE key = 'seed_v2_completed'").fetchone()
            ws = conn.execute("SELECT id FROM v2_workspaces WHERE id = 1").fetchone()
            if not ws:
                conn.execute(
                    """
                    INSERT INTO v2_workspaces (
                        id, workspace_key, name, timezone, locale, plan_tier,
                        groq_api_key_set, gemini_api_key_set, created_at, updated_at
                    ) VALUES (1, 'ws_94a2f', 'Reels Agency #1', 'Europe/Moscow', 'ru', 'starter', ?, ?, ?, ?)
                    """,
                    (
                        1 if os.getenv("GROQ_API_KEY") else 0,
                        1 if os.getenv("GEMINI_API_KEY") else 0,
                        now,
                        now,
                    ),
                )

            preset_count = conn.execute("SELECT COUNT(*) FROM v2_presets WHERE workspace_id = 1").fetchone()[0]
            if preset_count == 0:
                presets = [
                    ("gaming_split", "Игровой сплит", "gaming_split", "rounded_square", 1, 1, 1, 22),
                    ("tg_circles", "Кружки ТГ", "circle_bg", "circle", 1, 1, 1, 22),
                    ("talknet_podcast", "Авто-фокус (Подкаст)", "talknet_crop", "rounded_square", 1, 1, 1, 22),
                    ("satisfying_split", "Сплит + Залипалка", "slime_split", "rounded_square", 0, 1, 1, 22),
                ]
                for pkey, pname, lmode, shape, mon_safe, sub_on, hook_on, crf in presets:
                    if pkey == "tg_circles":
                        conn.execute(
                            """
                            INSERT INTO v2_presets (
                                workspace_id, preset_key, name, layout_mode, shape, corner_radius,
                                circle_border_px, circle_shadow, circle_size, circle_y, circle_x_offset,
                                banner_y, banner_scale, banner_x_offset, bg_dim, bg_blur, music_volume,
                                end_fade_s, monetization_safe, subtitles_enabled, hook_enabled, crf_quality, updated_at
                            ) VALUES (1, ?, ?, ?, ?, 120, 0, 1, 950, 730, 0, 0, 1.0, 0, 0.15, 1, 0.25, 0.4, ?, 0, 0, ?, ?)
                            """,
                            (pkey, pname, lmode, shape, mon_safe, crf, now),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT INTO v2_presets (
                                workspace_id, preset_key, name, layout_mode, shape, monetization_safe,
                                subtitles_enabled, hook_enabled, crf_quality, updated_at
                            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (pkey, pname, lmode, shape, mon_safe, sub_on, hook_on, crf, now),
                        )

            # Always sync bundled system satisfying clips against files present on disk (non-destructive)
            shared_clips = [
                ("ASMR Soap", "ASMR Нарезка пастельного мыла", "shared_soap_pastel.mp4", 195.0),
                ("Kinetic Sand", "Кинетический песок под струной", "shared_kinetic_sand.mp4", 160.0),
                ("Hydraulic Press", "Гидравлический пресс vs Стальной куб", "shared_hydraulic_cube.mp4", 304.0),
                ("Parkour", "Паркур от первого лица по крышам", "shared_parkour_pov.mp4", 270.0),
                ("GTA Ramp", "Неоновая рампа GTA на высоте", "shared_gta_ramp.mp4", 118.0),
                ("Marble Run", "Бесконечный лабиринт шариков", "shared_marble_loop.mp4", 225.0),
            ]
            sat_dir = PROJECT_ROOT / "assets" / "satisfying"
            for cat, title, fname, dur in shared_clips:
                fpath = sat_dir / fname
                fsize = fpath.stat().st_size if (fpath.exists() and fpath.is_file()) else 0
                ex = conn.execute(
                    "SELECT id FROM v2_assets WHERE is_system_shared = 1 AND asset_type = 'satisfying_clip' AND filename = ?",
                    (fname,),
                ).fetchone()
                if ex:
                    conn.execute("UPDATE v2_assets SET size_bytes = ? WHERE id = ?", (fsize, ex[0]))
                else:
                    conn.execute(
                        """
                        INSERT INTO v2_assets (
                            workspace_id, is_system_shared, asset_type, category,
                            display_name, filename, storage_key, size_bytes, duration_s, created_at
                        ) VALUES (NULL, 1, 'satisfying_clip', ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (cat, title, fname, f"shared://{fname}", fsize, dur, now),
                    )

            if done_flag:
                return

            # Seed sources from cfg['telegram'] on first bootstrap only (no phantom unsynced TG demo channels)
            tg_channels = tg_cfg.get("channels") or []
            for ch in tg_channels:
                ok, norm, _ = validate_tracked_source("tg_channel", str(ch))
                if ok:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO v2_sources (
                            workspace_id, source_type, handle_or_url, display_name, is_demo,
                            auto_collect_enabled, min_duration_s, max_duration_s, max_queue_buffer, created_at
                        ) VALUES (1, 'tg_channel', ?, ?, 0, ?, ?, ?, ?, ?)
                        """,
                        (
                            norm,
                            norm,
                            1 if tg_cfg.get("channel_collection_enabled") else 0,
                            int(tg_cfg.get("min_duration", 3)),
                            int(tg_cfg.get("max_duration", 85)),
                            int(tg_cfg.get("max_queue_buffer", 25)),
                            now,
                        ),
                    )

            # Demo Phase-1 streamers (explicitly marked is_demo=1 and is_live=0 so real KPIs stay honest)
            starter_streamers = [
                ("twitch", "https://twitch.tv/evelone192", "Evelone192", 0, "", "demo", 0),
                ("kick", "https://kick.com/mellstroy_live", "Mellstroy_Live", 0, "", "demo", 0),
                ("youtube", "https://youtube.com/@podcast_hub", "Podcast_Hub", 0, "", "demo", 0),
            ]
            for stype, url, dname, is_live, ldur, sstate, sprog in starter_streamers:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO v2_sources (
                        workspace_id, source_type, handle_or_url, display_name,
                        is_live, is_demo, live_duration_label, scan_state, scan_progress, created_at
                    ) VALUES (1, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                    """,
                    (stype, url, dname, is_live, ldur, sstate, sprog, now),
                )

            cand_count = conn.execute("SELECT COUNT(*) FROM v2_clip_candidates WHERE workspace_id = 1").fetchone()[0]
            if cand_count == 0:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO v2_global_vod_index (
                        id, platform, external_vod_id, is_public_vod, streamer_handle, vod_title, vod_duration_s, expires_at, created_at
                    ) VALUES (1, 'twitch', 'vod_20261204_evelone', 1, 'Evelone192', 'Стрим 04.12 (4ч 18м) — CS2 + IRL', 15480, '2026-12-18T00:00:00Z', ?)
                    """,
                    (now,),
                )
                sample_cands = [
                    (
                        "Клач 1 в 4 через дым на миду",
                        "ДОСМОТРИ ЕГО РЕАКЦИЮ В КОНЦЕ",
                        6138.0,
                        6182.0,
                        6.8,
                        142,
                        5.4,
                        0,
                        0,
                        4,
                        "Топ-2% стрима",
                        json.dumps({"hook_ok": True, "payoff_ok": True, "speaker_ok": True, "no_dmca": False}, ensure_ascii=False),
                        "Да не может быть, он на 2 ХП выходит в мид — смотри дым! О боже, прострелом в голову через стену!!",
                        json.dumps([10, 14, 18, 28, 62, 95, 100, 74, 48, 22, 16, 12]),
                        "gaming_split",
                    ),
                    (
                        "Тихий клатч на бомбе + крик дискорда",
                        "ТЫ ЭТО ВИДЕЛ?! 1 ХП КЛАТЧ",
                        8410.0,
                        8448.0,
                        5.2,
                        98,
                        6.1,
                        1,
                        0,
                        0,
                        "Топ-5% стрима",
                        json.dumps({"hook_ok": True, "payoff_ok": True, "speaker_ok": True, "no_dmca": True}, ensure_ascii=False),
                        "Тихо-тихо, ни звука... слева шаги! ПОПАЛ! Всю команду положил за три секунды!",
                        json.dumps([8, 6, 5, 4, 5, 7, 92, 98, 86, 55, 30, 15]),
                        "gaming_split",
                    ),
                ]
                for sc in sample_cands:
                    cur = conn.execute(
                        """
                        INSERT INTO v2_clip_candidates (
                            workspace_id, source_id, vod_id, platform, external_vod_id,
                            title, hook_text, start_s, end_s, peak_chat_zscore, peak_chat_cpm,
                            peak_audio_db, is_quiet_clutch, has_dmca_mute, collision_count,
                            rank_label, checklist_json, transcript_snippet, sparkline_json,
                            preset_key, status, is_demo, created_at, updated_at
                        ) VALUES (1, 1, 1, 'twitch', 'vod_20261204_evelone', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'TRIAGE_NEW', 1, ?, ?)
                        """,
                        (*sc, now, now),
                    )
                    cand_id = cur.lastrowid
                    if sc[9] > 0:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO v2_vod_claims (
                                vod_id, platform, external_vod_id, workspace_id, candidate_id, start_s, end_s, created_at
                            ) VALUES (1, 'twitch', 'vod_20261204_evelone', 99, ?, ?, ?, ?)
                            """,
                            (cand_id, sc[2], sc[3], now),
                        )

            conn.execute("INSERT OR REPLACE INTO v2_meta (key, value) VALUES ('seed_v2_completed', '1')")


def get_workspace(workspace_id: int = 1, db_path: Optional[Path] = None) -> Dict[str, Any]:
    init_v2_db(db_path=db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM v2_workspaces WHERE id = ?", (workspace_id,)).fetchone()
        return dict(row) if row else {}


def update_workspace(workspace_id: int, updates: Dict[str, Any], db_path: Optional[Path] = None) -> Dict[str, Any]:
    init_v2_db(db_path=db_path)
    allowed = {
        "name",
        "timezone",
        "locale",
        "tg_notify_review",
        "tg_notify_manual",
        "tg_notify_summary",
        "groq_api_key_set",
        "gemini_api_key_set",
        "r2_mode",
    }
    clean = {k: v for k, v in updates.items() if k in allowed}
    if not clean:
        return get_workspace(workspace_id, db_path=db_path)
    clean["updated_at"] = _utc_now_iso()
    cols = ", ".join(f"{k} = ?" for k in clean)
    vals = list(clean.values()) + [workspace_id]
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            conn.execute(f"UPDATE v2_workspaces SET {cols} WHERE id = ?", vals)
    return get_workspace(workspace_id, db_path=db_path)


def _parse_preset_row(row) -> Dict[str, Any]:
    d = dict(row)
    for jfield, default_val, expected_type in (
        ("crop_coords_json", {}, dict),
        ("subtitle_style_json", {}, dict),
        ("hook_bank_json", [], list),
    ):
        try:
            parsed = json.loads(d.get(jfield) or json.dumps(default_val))
            d[jfield[:-5]] = parsed if isinstance(parsed, expected_type) else default_val
        except Exception:
            d[jfield[:-5]] = default_val
    return d


def list_presets(workspace_id: int = 1, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    init_v2_db(db_path=db_path)
    with get_db_connection(db_path) as conn:
        rows = conn.execute("SELECT * FROM v2_presets WHERE workspace_id = ? ORDER BY id ASC", (workspace_id,)).fetchall()
        return [_parse_preset_row(r) for r in rows]


def save_preset(workspace_id: int, preset_key: str, payload: Dict[str, Any], db_path: Optional[Path] = None) -> Dict[str, Any]:
    init_v2_db(db_path=db_path)
    now = _utc_now_iso()
    scalar_fields = {
        "name",
        "layout_mode",
        "shape",
        "corner_radius",
        "circle_border_px",
        "mirror_circle",
        "monetization_safe",
        "bg_dim",
        "bg_blur",
        "bg_asset",
        "slime_asset",
        "music_mode",
        "music_volume",
        "music_asset",
        "ducking_strength",
        "end_fade_s",
        "banner_asset",
        "banner_y",
        "banner_scale",
        "banner_x_offset",
        "circle_y",
        "circle_size",
        "circle_x_offset",
        "circle_shadow",
        "subtitles_enabled",
        "hook_enabled",
        "hook_style",
        "hook_mode",
        "uniquify_enabled",
        "crf_quality",
        "max_duration_s",
    }
    clean: Dict[str, Any] = {k: payload[k] for k in scalar_fields if k in payload and payload[k] is not None}
    if "layout_mode" in clean and "monetization_safe" not in clean:
        clean["monetization_safe"] = 0 if clean["layout_mode"] == "slime_split" else 1

    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            existing_row = conn.execute(
                "SELECT * FROM v2_presets WHERE workspace_id = ? AND preset_key = ?",
                (workspace_id, preset_key),
            ).fetchone()
            existing_dict = _parse_preset_row(existing_row) if existing_row else {}
            if isinstance(payload.get("crop_coords"), dict):
                merged_crop = {**(existing_dict.get("crop_coords") or {}), **payload["crop_coords"]}
                clean["crop_coords_json"] = json.dumps(merged_crop, ensure_ascii=False)
            if isinstance(payload.get("subtitle_style"), dict):
                merged_sub = {**(existing_dict.get("subtitle_style") or {}), **payload["subtitle_style"]}
                clean["subtitle_style_json"] = json.dumps(merged_sub, ensure_ascii=False)
            if isinstance(payload.get("hook_bank"), list):
                clean["hook_bank_json"] = json.dumps(payload["hook_bank"], ensure_ascii=False)

            if existing_row:
                if clean:
                    clean["updated_at"] = now
                    sets = ", ".join(f"{k} = ?" for k in clean)
                    conn.execute(
                        f"UPDATE v2_presets SET {sets} WHERE workspace_id = ? AND preset_key = ?",
                        list(clean.values()) + [workspace_id, preset_key],
                    )
            else:
                name = str(clean.pop("name", preset_key))
                cols = ["workspace_id", "preset_key", "name", "updated_at"] + list(clean.keys())
                vals = [workspace_id, preset_key, name, now] + list(clean.values())
                placeholders = ", ".join("?" for _ in cols)
                conn.execute(f"INSERT INTO v2_presets ({', '.join(cols)}) VALUES ({placeholders})", vals)
            updated = conn.execute(
                "SELECT * FROM v2_presets WHERE workspace_id = ? AND preset_key = ?",
                (workspace_id, preset_key),
            ).fetchone()
            return _parse_preset_row(updated) if updated else {}


def delete_preset(workspace_id: int, preset_key: str, db_path: Optional[Path] = None) -> bool:
    init_v2_db(db_path=db_path)
    if preset_key in ("gaming_split", "tg_circles", "talknet_podcast", "satisfying_split"):
        raise ValueError("Базовые системные шаблоны нельзя удалить")
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            cur = conn.execute(
                "DELETE FROM v2_presets WHERE workspace_id = ? AND preset_key = ?",
                (workspace_id, preset_key),
            )
            return cur.rowcount > 0


def list_sources(workspace_id: int = 1, source_type: Optional[str] = None, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    init_v2_db(db_path=db_path)
    with get_db_connection(db_path) as conn:
        if source_type == "streamers":
            rows = conn.execute(
                "SELECT * FROM v2_sources WHERE workspace_id = ? AND source_type != 'tg_channel' ORDER BY is_live DESC, id ASC",
                (workspace_id,),
            ).fetchall()
        elif source_type:
            rows = conn.execute(
                "SELECT * FROM v2_sources WHERE workspace_id = ? AND source_type = ? ORDER BY id ASC",
                (workspace_id, source_type),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM v2_sources WHERE workspace_id = ? ORDER BY id ASC", (workspace_id,)).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            targets = conn.execute(
                "SELECT account_key FROM v2_source_targets WHERE source_id = ? AND workspace_id = ?",
                (d["id"], workspace_id),
            ).fetchall()
            d["target_accounts"] = [t[0] for t in targets]
            result.append(d)
        return result


def _source_row_to_dict(conn, row, workspace_id: int) -> Dict[str, Any]:
    d = dict(row)
    targets = conn.execute(
        "SELECT account_key FROM v2_source_targets WHERE source_id = ? AND workspace_id = ?",
        (d["id"], workspace_id),
    ).fetchall()
    d["target_accounts"] = [t[0] for t in targets]
    return d


def add_source(
    workspace_id: int,
    source_type: str,
    handle_or_url: str,
    target_accounts: Optional[List[str]] = None,
    auto_collect_enabled: bool = True,
    distribution_mode: str = "crosspost",
    min_duration_s: int = 3,
    max_duration_s: int = 85,
    max_queue_buffer: int = 25,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    init_v2_db(db_path=db_path)
    ok, normalized, err = validate_tracked_source(source_type, handle_or_url)
    if not ok:
        raise ValueError(err)
    now = _utc_now_iso()
    display_name = normalized.rstrip("/").split("/")[-1] or normalized
    sync_cfg = source_type == "tg_channel" and _is_prod_db_and_config(db_path, _resolve_db_path(db_path))
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            conn.execute(
                """
                INSERT INTO v2_sources (
                    workspace_id, source_type, handle_or_url, display_name, is_demo,
                    auto_collect_enabled, distribution_mode, min_duration_s, max_duration_s,
                    max_queue_buffer, created_at
                ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workspace_id, source_type, handle_or_url) DO UPDATE SET
                    is_demo = 0,
                    auto_collect_enabled = excluded.auto_collect_enabled,
                    distribution_mode = excluded.distribution_mode,
                    min_duration_s = excluded.min_duration_s,
                    max_duration_s = excluded.max_duration_s,
                    max_queue_buffer = excluded.max_queue_buffer
                """,
                (
                    workspace_id,
                    source_type,
                    normalized,
                    display_name,
                    1 if auto_collect_enabled else 0,
                    distribution_mode,
                    min_duration_s,
                    max_duration_s,
                    max_queue_buffer,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM v2_sources WHERE workspace_id = ? AND source_type = ? AND handle_or_url = ?",
                (workspace_id, source_type, normalized),
            ).fetchone()
            src_id = row["id"]
            if target_accounts is not None:
                conn.execute("DELETE FROM v2_source_targets WHERE source_id = ? AND workspace_id = ?", (src_id, workspace_id))
                for acc in target_accounts:
                    if str(acc).strip():
                        conn.execute(
                            "INSERT OR IGNORE INTO v2_source_targets (source_id, workspace_id, account_key) VALUES (?, ?, ?)",
                            (src_id, workspace_id, str(acc).strip()),
                        )
            out = _source_row_to_dict(conn, row, workspace_id)
        if sync_cfg:
            if auto_collect_enabled:
                add_telegram_channel(normalized)
            else:
                remove_telegram_channel(normalized)
    return out


def update_source(
    workspace_id: int,
    source_id: int,
    updates: Dict[str, Any],
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    init_v2_db(db_path=db_path)
    allowed = {"auto_collect_enabled", "distribution_mode", "min_duration_s", "max_duration_s", "max_queue_buffer"}
    clean = {k: updates[k] for k in allowed if k in updates and updates[k] is not None}
    if "auto_collect_enabled" in clean:
        clean["auto_collect_enabled"] = 1 if clean["auto_collect_enabled"] else 0
    target_accounts = updates.get("target_accounts")
    sync_tg_action: Optional[Tuple[str, bool]] = None
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            row = conn.execute("SELECT * FROM v2_sources WHERE id = ? AND workspace_id = ?", (source_id, workspace_id)).fetchone()
            if not row:
                return None
            new_min = int(clean.get("min_duration_s", row["min_duration_s"]))
            new_max = int(clean.get("max_duration_s", row["max_duration_s"]))
            if new_max < new_min:
                raise ValueError("max_duration_s не может быть меньше min_duration_s")
            if clean:
                sets = ", ".join(f"{k} = ?" for k in clean)
                conn.execute(
                    f"UPDATE v2_sources SET {sets} WHERE id = ? AND workspace_id = ?",
                    list(clean.values()) + [source_id, workspace_id],
                )
            if target_accounts is not None:
                conn.execute("DELETE FROM v2_source_targets WHERE source_id = ? AND workspace_id = ?", (source_id, workspace_id))
                for acc in target_accounts:
                    if str(acc).strip():
                        conn.execute(
                            "INSERT OR IGNORE INTO v2_source_targets (source_id, workspace_id, account_key) VALUES (?, ?, ?)",
                            (source_id, workspace_id, str(acc).strip()),
                        )
            updated_row = conn.execute("SELECT * FROM v2_sources WHERE id = ? AND workspace_id = ?", (source_id, workspace_id)).fetchone()
            out = _source_row_to_dict(conn, updated_row, workspace_id)
            if updated_row["source_type"] == "tg_channel" and "auto_collect_enabled" in clean and _is_prod_db_and_config(db_path, _resolve_db_path(db_path)):
                sync_tg_action = (updated_row["handle_or_url"], bool(clean["auto_collect_enabled"]))
        if sync_tg_action:
            ch_handle, enabled = sync_tg_action
            if enabled:
                add_telegram_channel(ch_handle)
            else:
                remove_telegram_channel(ch_handle)
    return out


def delete_source(workspace_id: int, source_id: int, db_path: Optional[Path] = None) -> bool:
    init_v2_db(db_path=db_path)
    with DB_WRITE_LOCK:
        removed_tg: Optional[str] = None
        with get_db_connection(db_path) as conn:
            row = conn.execute(
                "SELECT source_type, handle_or_url FROM v2_sources WHERE id = ? AND workspace_id = ?",
                (source_id, workspace_id),
            ).fetchone()
            if not row:
                return False
            if row[0] == "tg_channel":
                removed_tg = row[1]
            conn.execute("DELETE FROM v2_sources WHERE id = ? AND workspace_id = ?", (source_id, workspace_id))
            if removed_tg:
                still_exists = conn.execute(
                    "SELECT 1 FROM v2_sources WHERE source_type = 'tg_channel' AND handle_or_url = ? AND auto_collect_enabled = 1 LIMIT 1",
                    (removed_tg,),
                ).fetchone()
                if still_exists:
                    removed_tg = None
        if removed_tg and _is_prod_db_and_config(db_path, _resolve_db_path(db_path)):
            remove_telegram_channel(removed_tg)
    return True


def list_candidates(
    workspace_id: int = 1,
    status: str = "TRIAGE_NEW",
    unique_only: bool = False,
    quiet_only: bool = False,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    init_v2_db(db_path=db_path)
    with get_db_connection(db_path) as conn:
        q = "SELECT * FROM v2_clip_candidates WHERE workspace_id = ?"
        params: List[Any] = [workspace_id]
        if status and status != "ALL":
            q += " AND status = ?"
            params.append(status)
        if unique_only:
            q += " AND collision_count = 0"
        if quiet_only:
            q += " AND is_quiet_clutch = 1"
        q += " ORDER BY peak_chat_zscore DESC, id ASC"
        rows = conn.execute(q, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["checklist"] = json.loads(d.get("checklist_json") or "{}")
            except Exception:
                d["checklist"] = {}
            try:
                d["sparkline"] = json.loads(d.get("sparkline_json") or "[]")
            except Exception:
                d["sparkline"] = []
            d["duration_s"] = round(max(0.0, float(d["end_s"]) - float(d["start_s"])), 1)
            out.append(d)
        return out


def _count_vod_collisions_on_conn(conn, platform: str, external_vod_id: str, start_s: float, end_s: float, exclude_workspace_id: Optional[int] = None) -> int:
    rows = conn.execute(
        "SELECT DISTINCT workspace_id, start_s, end_s FROM v2_vod_claims WHERE platform = ? AND external_vod_id = ?",
        (platform, external_vod_id),
    ).fetchall()
    colliding_ws = set()
    for ws_id, cs, ce in rows:
        if exclude_workspace_id is not None and ws_id == exclude_workspace_id:
            continue
        if compute_interval_iou(start_s, end_s, float(cs), float(ce)) > 0.5:
            colliding_ws.add(ws_id)
    return len(colliding_ws)


def count_vod_collisions(platform: str, external_vod_id: str, start_s: float, end_s: float, exclude_workspace_id: Optional[int] = None, db_path: Optional[Path] = None) -> int:
    """Counts distinct external workspaces with IoU > 0.5 on the same public VOD interval."""
    init_v2_db(db_path=db_path)
    with get_db_connection(db_path) as conn:
        return _count_vod_collisions_on_conn(conn, platform, external_vod_id, start_s, end_s, exclude_workspace_id)


def update_candidate_trim(
    workspace_id: int,
    cand_id: int,
    delta_start: float = 0.0,
    delta_end: float = 0.0,
    hook_text: Optional[str] = None,
    preset_key: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    init_v2_db(db_path=db_path)
    now = _utc_now_iso()
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            row = conn.execute("SELECT * FROM v2_clip_candidates WHERE id = ? AND workspace_id = ?", (cand_id, workspace_id)).fetchone()
            if not row:
                return None
            new_start = max(0.0, float(row["start_s"]) + delta_start)
            new_end = max(new_start + 5.0, float(row["end_s"]) + delta_end)
            new_hook = row["hook_text"] if hook_text is None else str(hook_text)[:120]
            new_preset = row["preset_key"] if preset_key is None else str(preset_key)
            collisions = _count_vod_collisions_on_conn(conn, row["platform"], row["external_vod_id"], new_start, new_end, exclude_workspace_id=workspace_id)
            conn.execute(
                """
                UPDATE v2_clip_candidates
                SET start_s = ?, end_s = ?, hook_text = ?, preset_key = ?, collision_count = ?, updated_at = ?
                WHERE id = ? AND workspace_id = ?
                """,
                (new_start, new_end, new_hook, new_preset, collisions, now, cand_id, workspace_id),
            )
    for c in list_candidates(workspace_id, status="ALL", db_path=db_path):
        if c["id"] == cand_id:
            return c
    return None


def reserve_asr_quota(workspace_id: int, seconds_needed: int, db_path: Optional[Path] = None) -> Tuple[bool, int, int]:
    """Atomically reserves daily/monthly ASR seconds in workspace timezone before calling Groq API."""
    if int(seconds_needed) <= 0:
        raise ValueError("seconds_needed must be positive")
    init_v2_db(db_path=db_path)
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            ws = conn.execute("SELECT asr_seconds_quota_month, timezone FROM v2_workspaces WHERE id = ?", (workspace_id,)).fetchone()
            limit = int(ws[0]) if ws else 7200
            today = _today_in_tz(ws[1] if ws else "Europe/Moscow")
            month_prefix = today[:7] + "%"
            used_row = conn.execute(
                "SELECT COALESCE(SUM(asr_seconds_used), 0) FROM v2_workspace_usage_daily WHERE workspace_id = ? AND usage_date LIKE ?",
                (workspace_id, month_prefix),
            ).fetchone()
            used = int(used_row[0]) if used_row else 0
            if used + int(seconds_needed) > limit:
                return False, used, limit
            conn.execute(
                """
                INSERT INTO v2_workspace_usage_daily (workspace_id, usage_date, asr_seconds_used)
                VALUES (?, ?, ?)
                ON CONFLICT(workspace_id, usage_date) DO UPDATE SET
                    asr_seconds_used = asr_seconds_used + excluded.asr_seconds_used
                """,
                (workspace_id, today, int(seconds_needed)),
            )
            return True, used + int(seconds_needed), limit


def register_media_blob(workspace_id: int, storage_key: str, sha256: str, size_bytes: int, storage_backend: str = "nvme", db_path: Optional[Path] = None) -> int:
    """Registers or increments reference count for a local/R2 blob safely."""
    init_v2_db(db_path=db_path)
    now = _utc_now_iso()
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            existing = conn.execute("SELECT id FROM v2_media_blobs WHERE storage_key = ?", (storage_key,)).fetchone()
            if existing:
                conn.execute("UPDATE v2_media_blobs SET ref_count = ref_count + 1 WHERE id = ?", (existing[0],))
                return int(existing[0])
            cur = conn.execute(
                """
                INSERT INTO v2_media_blobs (workspace_id, storage_backend, storage_key, sha256, size_bytes, ref_count, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (workspace_id, storage_backend, storage_key, sha256, size_bytes, now),
            )
            return int(cur.lastrowid)


def release_media_blob(blob_id: int, db_path: Optional[Path] = None) -> bool:
    """Decrements blob ref_count atomically under lock and unlinks local file safely at 0 refs."""
    init_v2_db(db_path=db_path)
    data_root = PROJECT_ROOT / "data"
    with DB_WRITE_LOCK:
        with get_db_connection(db_path) as conn:
            row = conn.execute("SELECT storage_backend, storage_key, ref_count FROM v2_media_blobs WHERE id = ?", (blob_id,)).fetchone()
            if not row:
                return False
            new_ref = max(0, int(row[2]) - 1)
            if new_ref == 0:
                if row[0] == "nvme" and row[1] and not str(row[1]).startswith("shared://"):
                    p = ensure_safe_path_within(data_root, Path(str(row[1])))
                    if p.exists() and p.is_file():
                        p.unlink()
                conn.execute("DELETE FROM v2_media_blobs WHERE id = ?", (blob_id,))
            else:
                conn.execute("UPDATE v2_media_blobs SET ref_count = ? WHERE id = ?", (new_ref, blob_id))
    return True


def list_v2_assets(workspace_id: int = 1, asset_type: Optional[str] = None, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    init_v2_db(db_path=db_path)
    with get_db_connection(db_path) as conn:
        q = "SELECT * FROM v2_assets WHERE (is_system_shared = 1 OR workspace_id = ?)"
        params: List[Any] = [workspace_id]
        if asset_type:
            q += " AND asset_type = ?"
            params.append(asset_type)
        q += " ORDER BY is_system_shared DESC, id ASC"
        return [dict(r) for r in conn.execute(q, params).fetchall()]
