import logging
import os
import shutil
import tempfile
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Optional
import yaml
from dotenv import load_dotenv

# Root directory of the reels_factory project
PROJECT_ROOT = Path(__file__).resolve().parent.parent
_CONFIG_WRITE_LOCK = threading.Lock()


def resolve_project_path(path_str: Optional[str]) -> Optional[Path]:
    """Resolves a path string cleanly whether stored as absolute or relative to PROJECT_ROOT."""
    if not path_str:
        return None
    p = Path(path_str)
    if p.exists():
        return p
    if not p.is_absolute():
        rel_p = PROJECT_ROOT / p
        if rel_p.exists():
            return rel_p
    return p


def cleanup_volume_storage(force: bool = False) -> Dict[str, Any]:
    """
    Railway Volume 500 MB protection:
    Aggressively scans and purges heavy files (e.g. accidental banner_alpha.mov which is >400MB),
    removes corrupted 0-byte cache files, trims old logs, and keeps disk clean.
    Never deletes active queue files ('NEW', 'PROCESSING', 'NEEDS_REVIEW', 'APPROVED', 'PUBLISHING')
    or user-uploaded media in data/uploads/ and data/input_local/.
    When force=True, skips the 10-minute grace window for non-active files.
    """
    cleaned_files = []
    freed_bytes = 0
    grace_sec = 0 if force else 600

    candidate_dirs = [
        PROJECT_ROOT / "data",
        Path("/app/data"),
        Path("/data"),
        Path("/mnt/data"),
    ]
    seen_dirs = set()

    # 0. Emergency check: if free disk space < 40 MB, purge all test reels and all studio_cache before opening DB
    for base_dir in candidate_dirs:
        try:
            if not base_dir.exists():
                continue
            t_b, u_b, f_b = shutil.disk_usage(str(base_dir))
            free_mb = f_b / (1024 * 1024)
            if free_mb < 40:
                c_dir = base_dir / "studio_cache"
                if c_dir.exists():
                    for cf in c_dir.glob("*"):
                        try:
                            if cf.is_file():
                                sz = cf.stat().st_size
                                cf.unlink()
                                freed_bytes += sz
                        except Exception:
                            pass
                r_dir = base_dir / "rendered"
                if r_dir.exists():
                    for tr in r_dir.glob("test_reel_*.mp4"):
                        try:
                            if tr.is_file():
                                sz = tr.stat().st_size
                                tr.unlink()
                                freed_bytes += sz
                        except Exception:
                            pass
        except Exception:
            pass

    for base_dir in candidate_dirs:
        try:
            if not base_dir.exists() or not base_dir.is_dir():
                continue
            resolved = base_dir.resolve()
            if resolved in seen_dirs:
                continue
            seen_dirs.add(resolved)
        except Exception:
            continue

        # 1. Delete any banner_alpha.* anywhere on the volume, and accidental *.mov outside uploads/input_local/raw
        # (raw/*.mov is handled safely in Step 4 after checking active DB records!)
        for p in resolved.rglob("banner_alpha.*"):
            try:
                if p.is_file():
                    sz = p.stat().st_size
                    p.unlink()
                    cleaned_files.append({"path": str(p), "size_mb": round(sz / (1024 * 1024), 2)})
                    freed_bytes += sz
            except Exception:
                pass
        for p in resolved.rglob("*.mov"):
            try:
                if any(part in ("uploads", "input_local", "raw") for part in p.parts):
                    continue
                if p.is_file():
                    sz = p.stat().st_size
                    p.unlink()
                    cleaned_files.append({"path": str(p), "size_mb": round(sz / (1024 * 1024), 2)})
                    freed_bytes += sz
            except Exception:
                pass

        # 1b. Delete any corrupted test_circle.mp4 in input_local/
        clean_sample = PROJECT_ROOT / "assets" / "samples" / "test_circle.mp4"
        sample_size = clean_sample.stat().st_size if clean_sample.exists() else 0
        input_local_dir = resolved / "input_local"
        if input_local_dir.exists() and sample_size > 0:
            for p in input_local_dir.glob("test_circle.mp4"):
                try:
                    if p.is_file() and p.stat().st_size != sample_size:
                        sz = p.stat().st_size
                        p.unlink()
                        cleaned_files.append({"path": str(p), "size_mb": round(sz / (1024 * 1024), 2)})
                        freed_bytes += sz
                except Exception:
                    pass

        # 2. Clean studio_cache: remove 0-byte/corrupted files (<500 bytes) or old files
        cache_dir = resolved / "studio_cache"
        if cache_dir.exists():
            try:
                for f in cache_dir.glob("*.*"):
                    if f.is_file():
                        sz = f.stat().st_size
                        if sz < 500:
                            f.unlink()
                            cleaned_files.append({"path": str(f), "size_mb": 0.0})
                            continue
                # If cache is still > 20 MB, delete oldest files
                cached = sorted(cache_dir.glob("*.*"), key=lambda x: x.stat().st_mtime)
                tot_c = sum(x.stat().st_size for x in cached)
                if tot_c > 20 * 1024 * 1024:
                    for f in cached[:len(cached) // 2]:
                        sz = f.stat().st_size
                        f.unlink()
                        freed_bytes += sz
                        cleaned_files.append({"path": str(f), "size_mb": round(sz / (1024 * 1024), 2)})
            except Exception:
                pass

        # 3. Clean rendered reels safely:
        # Never delete rendered files of active videos ('PROCESSING', 'NEEDS_REVIEW', 'APPROVED', 'PUBLISHING'),
        # the latest 3 test_reel_*.mp4 files, or any files younger than 10 minutes (600s)!
        active_rendered = set()
        active_raw = set()
        rendered_dir = resolved / "rendered"
        now_ts = time.time()
        if rendered_dir.exists():
            rendered_db_ok = True
            try:
                has_active_render = False
                try:
                    from modules.database import get_db_connection
                    with get_db_connection() as conn:
                        rows = conn.execute(
                            "SELECT status, rendered_path FROM videos WHERE status IN ('RENDERED', 'PROCESSING', 'NEEDS_REVIEW', 'APPROVED', 'PUBLISHING', 'MANUAL_READY')"
                        ).fetchall()
                        for r in rows:
                            try:
                                keys = r.keys() if hasattr(r, "keys") else []
                                if "status" in keys and r["status"] == "PROCESSING":
                                    has_active_render = True
                            except Exception:
                                pass
                            rp = r["rendered_path"]
                            if rp:
                                p_obj = Path(rp)
                                active_rendered.add(p_obj.resolve())
                                if not p_obj.is_absolute():
                                    active_rendered.add((PROJECT_ROOT / p_obj).resolve())
                except Exception as db_err:
                    rendered_db_ok = False
                    logging.getLogger("reels_factory").warning(f"Skipping rendered cleanup due to DB error: {db_err}")

                if rendered_db_ok:
                    # Protect last 3 test_reel_*.mp4 files from deletion
                    test_reels = sorted(
                        [f for f in rendered_dir.glob("test_reel_*.mp4") if f.is_file()],
                        key=lambda x: x.stat().st_mtime,
                        reverse=True,
                    )
                    for tr in test_reels[:3]:
                        active_rendered.add(tr.resolve())

                    for f in rendered_dir.glob("*.mp4"):
                        try:
                            resolved_f = f.resolve()
                            if resolved_f in active_rendered:
                                continue
                            # Keep very fresh files (<120s) even when force=True during active render
                            min_protect = max(grace_sec, 120) if has_active_render else grace_sec
                            if min_protect > 0 and (now_ts - f.stat().st_mtime) < min_protect:
                                continue

                            sz = f.stat().st_size
                            f.unlink()
                            # Clean associated thumbnail if present
                            thumb = f.with_suffix(".thumb.jpg")
                            if thumb.exists():
                                thumb.unlink(missing_ok=True)
                            freed_bytes += sz
                            cleaned_files.append({"path": str(f), "size_mb": round(sz / (1024 * 1024), 2)})
                        except Exception:
                            pass

                    # Clean orphaned .thumb.jpg files (if corresponding .mp4 is missing)
                    for thumb in rendered_dir.glob("*.thumb.jpg"):
                        try:
                            base_name = thumb.name[:-10]
                            cand1 = thumb.parent / (base_name + ".mp4")
                            cand2 = thumb.with_suffix("")
                            if not cand1.exists() and not cand2.exists():
                                sz = thumb.stat().st_size
                                thumb.unlink()
                                freed_bytes += sz
                                cleaned_files.append({"path": str(thumb), "size_mb": round(sz / (1024 * 1024), 2)})
                        except Exception:
                            pass
            except Exception:
                pass

        # 4. Clean raw queue files safely:
        # Protect raw files belonging to unrendered or currently processing videos ('NEW', 'PROCESSING')
        # and any raw files younger than 10 minutes
        raw_dir = resolved / "raw"
        if raw_dir.exists():
            raw_db_ok = True
            try:
                try:
                    from modules.database import get_db_connection
                    with get_db_connection() as conn:
                        rows = conn.execute(
                            "SELECT raw_path FROM videos WHERE status IN ('NEW', 'PROCESSING') AND raw_path IS NOT NULL"
                        ).fetchall()
                        for r in rows:
                            rp = r["raw_path"]
                            if rp:
                                p_obj = Path(rp)
                                active_raw.add(p_obj.resolve())
                                if not p_obj.is_absolute():
                                    active_raw.add((PROJECT_ROOT / p_obj).resolve())
                except Exception as db_err:
                    raw_db_ok = False
                    logging.getLogger("reels_factory").warning(f"Skipping raw cleanup due to DB error: {db_err}")

                if raw_db_ok:
                    for pattern in ("*.mp4", "*.mov"):
                        for f in raw_dir.glob(pattern):
                            try:
                                resolved_f = f.resolve()
                                if resolved_f in active_raw:
                                    continue
                                if grace_sec > 0 and (now_ts - f.stat().st_mtime) < grace_sec:
                                    continue

                                sz = f.stat().st_size
                                f.unlink()
                                freed_bytes += sz
                                cleaned_files.append({"path": str(f), "size_mb": round(sz / (1024 * 1024), 2)})
                            except Exception:
                                pass
            except Exception:
                pass

        # 5. Clean logs: delete rotated farm.log.* and truncate farm.log if > 3 MB
        logs_dir = resolved / "logs"
        if logs_dir.exists():
            for log_rot in logs_dir.glob("farm.log.*"):
                try:
                    if log_rot.is_file():
                        sz = log_rot.stat().st_size
                        log_rot.unlink()
                        freed_bytes += sz
                        cleaned_files.append({"path": str(log_rot), "size_mb": round(sz / (1024 * 1024), 2)})
                except Exception:
                    pass
            log_file = logs_dir / "farm.log"
            if log_file.exists():
                try:
                    if log_file.stat().st_size > 3 * 1024 * 1024:
                        content = log_file.read_bytes()
                        log_file.write_bytes(content[-200 * 1024:])
                        freed_bytes += len(content) - 200 * 1024
                except Exception:
                    pass

        # 6. Safety catch: remove large temporary files (> 25 MB) on volume
        # NEVER delete active rendered videos, raw queue circles, databases, user assets, or fresh files (< 10 min)!
        # Active uniquifier job directories are cleaned by worker finally blocks; reap stale (>30m) orphans here.
        uniq_tmp_dir = resolved / "uniquifier_tmp"
        if uniq_tmp_dir.exists():
            for uj in uniq_tmp_dir.iterdir():
                try:
                    age_s = now_ts - uj.stat().st_mtime
                    if age_s > 1800:
                        if uj.is_dir():
                            shutil.rmtree(uj, ignore_errors=True)
                        elif uj.is_file():
                            sz = uj.stat().st_size
                            uj.unlink(missing_ok=True)
                            freed_bytes += sz
                except Exception:
                    pass

        try:
            protected_dirs = {"backgrounds", "music", "fonts", "covers", "assets", "uploads", "input_local", "rendered", "raw", "uniquifier_tmp"}
            for f in resolved.rglob("*"):
                if f.is_file():
                    res_path = f.resolve()
                    # Skip protected files
                    if res_path in active_rendered or res_path in active_raw:
                        continue
                    if grace_sec > 0 and (now_ts - f.stat().st_mtime) < grace_sec:
                        continue
                    if f.suffix in (".db", ".db-wal", ".db-shm", ".yaml", ".yml", ".json"):
                        continue
                    if any(p in f.parts for p in protected_dirs):
                        continue
                    # Only purge orphan temporary or discarded files > 25 MB
                    if f.stat().st_size > 25 * 1024 * 1024:
                        sz = f.stat().st_size
                        f.unlink()
                        freed_bytes += sz
                        cleaned_files.append({"path": str(f), "size_mb": round(sz / (1024 * 1024), 2)})
        except Exception:
            pass

        # 7. Ensure Volume config does not point banner_alpha back to data/
        vol_config = resolved / "config.yaml"
        if vol_config.exists():
            try:
                with open(vol_config, "r", encoding="utf-8") as f:
                    vcfg = yaml.safe_load(f) or {}
                paths = vcfg.get("paths") or {}
                if isinstance(paths, dict) and "data/banner_alpha" in str(paths.get("banner_alpha") or ""):
                    paths["banner_alpha"] = "assets/banner_alpha.mov"
                    vcfg["paths"] = paths
                    save_config(vcfg, vol_config)
            except Exception:
                pass

    return {
        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
        "cleaned_files": cleaned_files,
    }


def get_volume_stats() -> Dict[str, Any]:
    """Returns disk usage statistics for persistent volume."""
    candidates = [PROJECT_ROOT / "data", Path("/app/data"), Path("/data"), Path("/")]
    results = {}
    seen = set()
    for c in candidates:
        try:
            if c.exists():
                resolved = str(c.resolve())
                if resolved in seen:
                    continue
                seen.add(resolved)
                total, used, free = shutil.disk_usage(resolved)
                results[str(c)] = {
                    "path": str(c),
                    "total_mb": round(total / (1024 * 1024), 1),
                    "used_mb": round(used / (1024 * 1024), 1),
                    "free_mb": round(free / (1024 * 1024), 1),
                    "used_pct": round((used / total) * 100, 1) if total > 0 else 0,
                }
        except Exception:
            pass
    return results


def get_volume_breakdown() -> Dict[str, Any]:
    """
    Returns accurate disk usage and directory breakdown in MB for data/ volume partition.
    Accounts for 500 MB Railway volume quota.
    """
    data_dir = PROJECT_ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    def _get_dir_size_mb(path: Path) -> float:
        if not path.exists():
            return 0.0
        total_bytes = 0
        seen_inodes = set()
        try:
            for p in path.rglob("*"):
                if p.is_file():
                    st = p.stat()
                    if st.st_ino:
                        inode_key = (st.st_dev, st.st_ino)
                        if inode_key in seen_inodes:
                            continue
                        seen_inodes.add(inode_key)
                    total_bytes += st.st_size
        except Exception:
            pass
        return round(total_bytes / (1024 * 1024), 1)

    rendered_mb = _get_dir_size_mb(data_dir / "rendered")
    raw_mb = _get_dir_size_mb(data_dir / "raw")
    uploads_mb = _get_dir_size_mb(data_dir / "uploads")

    db_bytes = 0
    for db_name in ("state.db", "state.db-wal", "state.db-shm"):
        db_file = data_dir / db_name
        if db_file.exists():
            try:
                db_bytes += db_file.stat().st_size
            except Exception:
                pass
    db_mb = round(db_bytes / (1024 * 1024), 1)

    data_total_mb = _get_dir_size_mb(data_dir)
    other_mb = max(0.0, round(data_total_mb - (rendered_mb + raw_mb + uploads_mb + db_mb), 1))

    try:
        total_b, used_b, free_b = shutil.disk_usage(str(data_dir))
        phys_total_mb = round(total_b / (1024 * 1024), 1)
        phys_used_mb = round(used_b / (1024 * 1024), 1)
        phys_free_mb = round(free_b / (1024 * 1024), 1)
    except Exception:
        phys_total_mb, phys_used_mb, phys_free_mb = 500.0, data_total_mb, max(0.0, 500.0 - data_total_mb)

    # 500 MB volume semantics ONLY when actually on a small/Railway volume or explicitly capped via VOLUME_LIMIT_MB.
    # On larger dedicated VPS/servers, expose real disk capacity so multi-account scaling is never artificially halted.
    explicit_limit = os.getenv("VOLUME_LIMIT_MB", "").strip()
    is_railway = bool(os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_VOLUME_MOUNT_PATH"))
    if explicit_limit and explicit_limit.replace(".", "", 1).isdigit():
        total_mb = float(explicit_limit)
        used_mb = data_total_mb
        free_mb = max(0.0, round(total_mb - used_mb, 1))
        used_pct = round((used_mb / total_mb) * 100, 1) if total_mb > 0 else 0.0
    elif (is_railway and phys_total_mb > 50000.0) or phys_total_mb <= 1000.0:
        total_mb = 500.0 if phys_total_mb > 1000.0 else phys_total_mb
        used_mb = data_total_mb if phys_total_mb > 1000.0 else phys_used_mb
        free_mb = max(0.0, round(total_mb - used_mb, 1)) if phys_total_mb > 1000.0 else phys_free_mb
        used_pct = round((used_mb / total_mb) * 100, 1) if total_mb > 0 else 0.0
    else:
        total_mb = phys_total_mb
        used_mb = phys_used_mb
        free_mb = phys_free_mb
        used_pct = round((used_mb / total_mb) * 100, 1) if total_mb > 0 else 0.0

    return {
        "total_mb": total_mb,
        "used_mb": used_mb,
        "free_mb": free_mb,
        "used_pct": used_pct,
        "rendered_mb": rendered_mb,
        "raw_mb": raw_mb,
        "uploads_mb": uploads_mb,
        "db_mb": db_mb,
        "other_mb": other_mb,
    }


def ensure_data_dirs():
    """Ensures all required persistent directories inside data/ and assets/ exist."""
    dirs = [
        PROJECT_ROOT / "data" / "raw",
        PROJECT_ROOT / "data" / "rendered",
        PROJECT_ROOT / "data" / "input_local",
        PROJECT_ROOT / "data" / "logs",
        PROJECT_ROOT / "data" / "uploads" / "backgrounds",
        PROJECT_ROOT / "data" / "uploads" / "music",
        PROJECT_ROOT / "assets" / "masks",
        PROJECT_ROOT / "assets" / "samples",
    ]
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)


# Ensure directories exist on module import
ensure_data_dirs()

# Load environment variables: data/.env first (Volume secrets), then root .env,
# with override=False so system/Railway environment variables take top precedence.
data_env = PROJECT_ROOT / "data" / ".env"
root_env = PROJECT_ROOT / ".env"
if data_env.exists():
    load_dotenv(data_env, override=False)
if root_env.exists():
    load_dotenv(root_env, override=False)


def get_logger(name: str = "reels_factory") -> logging.Logger:
    """Returns a configured logger writing to console and data/logs/farm.log."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        log_dir = PROJECT_ROOT / "data" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "farm.log"

        # Rotating file handler (5MB, 3 backups)
        fh = RotatingFileHandler(str(log_file), maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        fh.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
        logger.addHandler(fh)

        # Console handler
        ch = logging.StreamHandler()
        ch.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s]: %(message)s", datefmt="%H:%M:%S"))
        logger.addHandler(ch)
    return logger


def get_ffmpeg_bin() -> str:
    """
    Locates ffmpeg executable:
    1. ./bin/ffmpeg.exe or ./bin/ffmpeg
    2. shutil.which("ffmpeg")
    3. WinGet Links directory (%LOCALAPPDATA%/Microsoft/WinGet/Links/ffmpeg.exe)
    4. /usr/bin/ffmpeg or /usr/local/bin/ffmpeg
    """
    # 1. Project local bin/
    local_bin_win = PROJECT_ROOT / "bin" / "ffmpeg.exe"
    local_bin_nix = PROJECT_ROOT / "bin" / "ffmpeg"
    if local_bin_win.exists():
        return str(local_bin_win)
    if local_bin_nix.exists() and os.access(str(local_bin_nix), os.X_OK):
        return str(local_bin_nix)

    # 2. System PATH
    found = shutil.which("ffmpeg")
    if found:
        return found

    # 3. WinGet Links
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        winget_link = Path(local_app_data) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"
        if winget_link.exists():
            return str(winget_link)

    # 4. Standard Linux locations
    for p in ["/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg"]:
        if Path(p).exists():
            return p

    raise FileNotFoundError("FFmpeg binary not found in ./bin, PATH, or WinGet links.")


def get_ffprobe_bin() -> str:
    """
    Locates ffprobe executable:
    1. ./bin/ffprobe.exe or ./bin/ffprobe
    2. shutil.which("ffprobe")
    3. WinGet Links directory (%LOCALAPPDATA%/Microsoft/WinGet/Links/ffprobe.exe)
    4. /usr/bin/ffprobe or /usr/local/bin/ffprobe
    """
    # 1. Project local bin/
    local_bin_win = PROJECT_ROOT / "bin" / "ffprobe.exe"
    local_bin_nix = PROJECT_ROOT / "bin" / "ffprobe"
    if local_bin_win.exists():
        return str(local_bin_win)
    if local_bin_nix.exists() and os.access(str(local_bin_nix), os.X_OK):
        return str(local_bin_nix)

    # 2. System PATH
    found = shutil.which("ffprobe")
    if found:
        return found

    # 3. WinGet Links
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        winget_link = Path(local_app_data) / "Microsoft" / "WinGet" / "Links" / "ffprobe.exe"
        if winget_link.exists():
            return str(winget_link)

    # 4. Standard Linux locations
    for p in ["/usr/bin/ffprobe", "/usr/local/bin/ffprobe"]:
        if Path(p).exists():
            return p

    raise FileNotFoundError("FFprobe binary not found in ./bin, PATH, or WinGet links.")


def _deep_merge_missing_keys(target: Dict[str, Any], source: Dict[str, Any], parent_key: str = "") -> bool:
    """Recursively adds keys from source into target ONLY if missing in target. Returns True if changed."""
    changed = False
    for k, v in source.items():
        # NEVER resurrect accounts or channels that were intentionally deleted/configured by user
        if parent_key == "accounts" or (parent_key == "" and k == "accounts" and "accounts" in target):
            continue
        if parent_key == "telegram" and k == "channels" and "channels" in target:
            continue
        if k not in target:
            target[k] = v
            changed = True
        elif isinstance(v, dict) and isinstance(target.get(k), dict):
            if _deep_merge_missing_keys(target[k], v, parent_key=k):
                changed = True
    return changed


def get_config_path() -> Path:
    """
    Returns the active configuration file path: data/config.yaml (on persistent Volume).
    If data/config.yaml does not exist, copies root config.yaml.
    If it exists, merges missing base keys from root config.yaml without overwriting user settings.
    """
    ensure_data_dirs()
    active_cfg = PROJECT_ROOT / "data" / "config.yaml"
    root_cfg = PROJECT_ROOT / "config.yaml"

    if not active_cfg.exists():
        if root_cfg.exists():
            shutil.copy2(root_cfg, active_cfg)
        else:
            with open(active_cfg, "w", encoding="utf-8") as f:
                yaml.safe_dump({}, f)
    else:
        # Merge missing keys from root_cfg into active_cfg if root_cfg exists
        if root_cfg.exists():
            try:
                with open(active_cfg, "r", encoding="utf-8") as f:
                    user_cfg = yaml.safe_load(f) or {}
                with open(root_cfg, "r", encoding="utf-8") as f:
                    base_cfg = yaml.safe_load(f) or {}

                if _deep_merge_missing_keys(user_cfg, base_cfg):
                    save_config(user_cfg, active_cfg)
            except Exception as e:
                logging.getLogger("reels_factory").warning(f"Config merge warning: {e}")

    return active_cfg


def load_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """Loads configuration dictionary from data/config.yaml (or specified path)."""
    if config_path is None:
        config_path = get_config_path()

    if not config_path.exists():
        # Fallback to root config if data/config.yaml somehow still doesn't exist
        root_cfg = PROJECT_ROOT / "config.yaml"
        if root_cfg.exists():
            config_path = root_cfg
        else:
            raise FileNotFoundError(f"Configuration file not found: {config_path}")

    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}

    return config


def save_config(config: Dict[str, Any], config_path: Optional[Path] = None) -> Path:
    """Saves updated configuration dictionary atomically to data/config.yaml (or specified path)."""
    if config_path is None:
        config_path = get_config_path()

    config_path.parent.mkdir(parents=True, exist_ok=True)
    with _CONFIG_WRITE_LOCK:
        fd, tmp_name = tempfile.mkstemp(dir=str(config_path.parent), prefix=".cfg_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                yaml.safe_dump(config, f, allow_unicode=True, sort_keys=False)
            os.replace(tmp_name, config_path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

    return config_path


def get_telegram_channels(cfg: Optional[Dict[str, Any]] = None) -> List[str]:
    """Returns clean list of monitored telegram channels."""
    if cfg is None:
        cfg = load_config()
    channels = (cfg.get("telegram") or {}).get("channels", [])
    if isinstance(channels, list):
        return [str(c).strip().lstrip("@") for c in channels if str(c).strip()]
    return []


def _canonicalize_channel_entry(raw: str) -> str:
    """Canonicalizes Telegram channel names: lowercase public handles, preserve +InviteHash case."""
    import re
    s = str(raw or "").strip()
    s = re.sub(r"^https?://(t\.me|telegram\.me)/(s/)?", "", s)
    if s.startswith("joinchat/"):
        s = "+" + s[len("joinchat/"):]
    s = s.lstrip("@").split("/")[0].split("?")[0].strip()
    if s and not s.startswith("+"):
        s = s.lower()
    return s


def add_telegram_channel(channel: str) -> bool:
    """Adds a telegram channel to config.yaml (and data/config.yaml) and saves it."""
    clean = _canonicalize_channel_entry(channel)
    if not clean:
        return False
    cfg = load_config()
    if not isinstance(cfg.get("telegram"), dict):
        cfg["telegram"] = {}
    channels = list(cfg["telegram"].get("channels") or [])
    cleaned_existing = [_canonicalize_channel_entry(c) for c in channels]
    if clean not in cleaned_existing:
        channels.append(clean)
        cfg["telegram"]["channels"] = channels
        save_config(cfg)
        try:
            root_cfg_path = PROJECT_ROOT / "config.yaml"
            if root_cfg_path.exists():
                with open(root_cfg_path, "r", encoding="utf-8") as f:
                    root_data = yaml.safe_load(f) or {}
                if not isinstance(root_data.get("telegram"), dict):
                    root_data["telegram"] = {}
                root_channels = list(root_data["telegram"].get("channels") or [])
                if clean not in [_canonicalize_channel_entry(c) for c in root_channels]:
                    root_channels.append(clean)
                    root_data["telegram"]["channels"] = root_channels
                    save_config(root_data, root_cfg_path)
        except Exception:
            pass
        return True
    return False


def remove_telegram_channel(channel: str) -> bool:
    """Removes a telegram channel from config.yaml and saves it."""
    clean = _canonicalize_channel_entry(channel)
    cfg = load_config()
    if not isinstance(cfg.get("telegram"), dict):
        return False
    channels = list(cfg["telegram"].get("channels") or [])
    new_channels = [c for c in channels if _canonicalize_channel_entry(c) != clean]
    if len(new_channels) != len(channels):
        cfg["telegram"]["channels"] = new_channels
        save_config(cfg)
        try:
            root_cfg_path = PROJECT_ROOT / "config.yaml"
            if root_cfg_path.exists():
                with open(root_cfg_path, "r", encoding="utf-8") as f:
                    root_data = yaml.safe_load(f) or {}
                tg_root = root_data.get("telegram")
                if isinstance(tg_root, dict) and isinstance(tg_root.get("channels"), list):
                    tg_root["channels"] = [
                        c for c in tg_root["channels"] if _canonicalize_channel_entry(c) != clean
                    ]
                    save_config(root_data, root_cfg_path)
        except Exception:
            pass
        return True
    return False


def get_env_var(key: str, default: Optional[str] = None, required: bool = False) -> str:
    """Retrieves an environment variable with optional requirement check."""
    val = os.getenv(key, default)
    if required and (val is None or val == ""):
        raise ValueError(f"Required environment variable '{key}' is not set in .env")
    return val or ""


def get_hidden_assets(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, list]:
    """Returns dictionary with lists of hidden backgrounds and music."""
    if cfg is None:
        cfg = load_config()
    ha = cfg.get("hidden_assets")
    if not isinstance(ha, dict):
        ha = {}
    return {
        "backgrounds": list(ha.get("backgrounds") or []),
        "music": list(ha.get("music") or []),
    }


def add_hidden_asset(asset_type: str, asset_identifier: str) -> None:
    """
    Adds relative path or filename (e.g. 'assets/backgrounds/acc1/bg_beach.mp4')
    to hidden_assets in data/config.yaml (persistent Volume), so it never appears again across redeploys.
    """
    cfg = load_config()
    if not isinstance(cfg.get("hidden_assets"), dict):
        cfg["hidden_assets"] = {"backgrounds": [], "music": []}
    if not isinstance(cfg["hidden_assets"].get(asset_type), list):
        cfg["hidden_assets"][asset_type] = []

    norm_path = asset_identifier.replace("\\", "/").strip()
    if norm_path not in cfg["hidden_assets"][asset_type]:
        cfg["hidden_assets"][asset_type].append(norm_path)
        save_config(cfg)


def unhide_asset(asset_type: str, asset_identifier: str, account_name: Optional[str] = None):
    """Removes previously hidden asset identifiers when a file with that name is re-uploaded."""
    cfg = load_config()
    ha = cfg.get("hidden_assets")
    if not isinstance(ha, dict) or asset_type not in ha or not isinstance(ha[asset_type], list):
        return
    norm_name = Path(asset_identifier.replace("\\", "/").strip()).name
    candidates = {
        asset_identifier.replace("\\", "/").strip(),
        norm_name,
        f"assets/{asset_type}/{norm_name}",
    }
    if account_name and asset_type == "backgrounds":
        candidates.add(f"assets/backgrounds/{account_name}/{norm_name}")
    new_list = [x for x in ha[asset_type] if str(x).replace("\\", "/").strip() not in candidates]
    if len(new_list) != len(ha[asset_type]):
        cfg["hidden_assets"][asset_type] = new_list
        save_config(cfg)


def is_asset_hidden(asset_type: str, path: Path, cfg: Optional[Dict[str, Any]] = None) -> bool:
    """Checks if an asset file is marked as hidden in config."""
    ha = get_hidden_assets(cfg)
    hidden_list = ha.get(asset_type, [])
    if not hidden_list:
        return False

    name = path.name
    try:
        rel = path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        rel = path.as_posix()

    return rel in hidden_list or name in hidden_list


def get_available_backgrounds(account_name: str, cfg: Optional[Dict[str, Any]] = None) -> List[Path]:
    """
    Returns available background video files for an account:
    (assets/... + data/uploads/...) MINUS hidden_assets.
    """
    if cfg is None:
        cfg = load_config()

    accs_dict = cfg.get("accounts") or {}
    acc_cfg = accs_dict.get(account_name)
    if not isinstance(acc_cfg, dict):
        acc_cfg = {}
    dirs = [
        PROJECT_ROOT / "data" / "uploads" / "backgrounds" / account_name,
        PROJECT_ROOT / (acc_cfg.get("bg_dir") or f"assets/backgrounds/{account_name}"),
        PROJECT_ROOT / "assets" / "backgrounds" / account_name,
    ]

    candidates: List[Path] = []
    seen = set()
    for d in dirs:
        if d.exists():
            for ext in ("*.mp4", "*.mov"):
                for p in d.glob(ext):
                    if p.name not in seen and not is_asset_hidden("backgrounds", p, cfg):
                        seen.add(p.name)
                        candidates.append(p)

    if not candidates:
        # Fallback to any non-hidden background in data/uploads/backgrounds or assets/backgrounds
        for base_dir in (PROJECT_ROOT / "data" / "uploads" / "backgrounds", PROJECT_ROOT / "assets" / "backgrounds"):
            if not base_dir.exists():
                continue
            for ext in ("*.mp4", "*.mov"):
                for p in base_dir.glob(f"*/{ext}"):
                    if p.name not in seen and not is_asset_hidden("backgrounds", p, cfg):
                        seen.add(p.name)
                        candidates.append(p)

    return candidates


def get_available_music(cfg: Optional[Dict[str, Any]] = None) -> List[Path]:
    """
    Returns available music audio files:
    (assets/... + data/uploads/...) MINUS hidden_assets.
    """
    if cfg is None:
        cfg = load_config()

    paths_dict = cfg.get("paths") or {}
    dirs = [
        PROJECT_ROOT / "data" / "uploads" / "music",
        PROJECT_ROOT / (paths_dict.get("music_dir") or "assets/music"),
        PROJECT_ROOT / "assets" / "music",
    ]

    candidates: List[Path] = []
    seen = set()
    for d in dirs:
        if d.exists():
            for ext in ("*.mp3", "*.wav", "*.m4a", "*.aac", "*.ogg"):
                for p in d.glob(ext):
                    if p.name not in seen and not is_asset_hidden("music", p, cfg):
                        seen.add(p.name)
                        candidates.append(p)

    return candidates


def get_data_dir_stats() -> Dict[str, Any]:
    """Calculates disk usage statistics delegating to get_volume_breakdown() for full VPS scaling."""
    vb = get_volume_breakdown()
    limit_mb = vb.get("total_mb", 500.0)
    used_mb = vb.get("used_mb", 0.0)
    return {
        "used_mb": used_mb,
        "limit_mb": limit_mb,
        "free_mb": vb.get("free_mb", 0.0),
        "percent": vb.get("used_pct", 0.0),
    }


def cleanup_temporary_files() -> Dict[str, Any]:
    """
    Purges temporary test renders, caches, and deleted/rejected files to free Volume space.
    """
    freed_bytes = 0
    cleaned_items = []

    # 1. Clean test renders: keep only the newest 1 file
    rendered_dir = PROJECT_ROOT / "data" / "rendered"
    if rendered_dir.exists():
        test_files = sorted(rendered_dir.glob("test_reel_*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        for f in test_files[1:]:
            try:
                sz = f.stat().st_size
                f.unlink()
                thumb = f.with_suffix(".thumb.jpg")
                if thumb.exists():
                    thumb.unlink(missing_ok=True)
                freed_bytes += sz
                cleaned_items.append(f.name)
            except Exception:
                pass

    # 2. Clean REJECTED and FAILED video files from database
    try:
        from modules.database import get_db_connection
        with get_db_connection() as conn:
            rows = conn.execute("SELECT id, raw_path, rendered_path FROM videos WHERE status IN ('REJECTED', 'FAILED')").fetchall()
            for r in rows:
                for p_str in (r["rendered_path"], r["raw_path"]):
                    if p_str:
                        p = resolve_project_path(p_str)
                        if p and p.exists() and p.is_file():
                            try:
                                sz = p.stat().st_size
                                p.unlink()
                                thumb = p.with_suffix(".thumb.jpg")
                                if thumb.exists():
                                    thumb.unlink(missing_ok=True)
                                freed_bytes += sz
                                cleaned_items.append(p.name)
                            except Exception:
                                pass
    except Exception:
        pass

    # 3. Purge studio_cache (and stale >30m uniquifier temp jobs)
    cache_dir = PROJECT_ROOT / "data" / "studio_cache"
    if cache_dir.exists():
        for f in cache_dir.glob("*.*"):
            try:
                sz = f.stat().st_size
                f.unlink()
                freed_bytes += sz
                cleaned_items.append(f.name)
            except Exception:
                pass
    uniq_dir = PROJECT_ROOT / "data" / "uniquifier_tmp"
    if uniq_dir.exists():
        now_t = time.time()
        for uj in uniq_dir.iterdir():
            try:
                if (now_t - uj.stat().st_mtime) > 1800:
                    if uj.is_dir():
                        shutil.rmtree(uj, ignore_errors=True)
                    elif uj.is_file():
                        uj.unlink(missing_ok=True)
                    cleaned_items.append(uj.name)
            except Exception:
                pass

    # 4. Standard volume cleanup
    vol_res = cleanup_volume_storage()
    freed_mb = round(freed_bytes / (1024 * 1024) + vol_res.get("freed_mb", 0.0), 2)

    return {
        "freed_mb": freed_mb,
        "cleaned_count": len(cleaned_items) + len(vol_res.get("cleaned_files", [])),
    }


def get_effective_cover_path(
    video_record: Optional[Dict[str, Any]] = None,
    account_name: Optional[str] = None,
    cfg: Optional[Dict[str, Any]] = None,
) -> Optional[Path]:
    """
    Finds the cover image path for a video:
    1. Video-specific cover (from video_record["cover_path"])
    2. Account-specific cover (from cfg["accounts"][acc]["cover_path"])
    3. Global default cover (from cfg["default_cover"] or cfg["paths"]["default_cover"])
    4. Auto-discovery fallback: if no cover is set in config, scans data/uploads/covers/
       and assets/covers/ for the most recent valid cover image.
    Returns resolved Path if file exists on disk, otherwise None.
    """
    if cfg is None:
        cfg = load_config()

    candidates = []

    # 1. Video-specific
    if video_record and video_record.get("cover_path"):
        candidates.append(video_record["cover_path"])

    # 2. Account-specific
    acc = account_name or (video_record.get("account_name") if video_record else None)
    if acc:
        acc_cfg = (cfg.get("accounts") or {}).get(acc) or {}
        if isinstance(acc_cfg, dict) and acc_cfg.get("cover_path"):
            candidates.append(acc_cfg["cover_path"])

    # 3. Global default cover
    if cfg.get("default_cover"):
        candidates.append(cfg["default_cover"])
    paths_dict = cfg.get("paths") or {}
    if isinstance(paths_dict, dict) and paths_dict.get("default_cover"):
        candidates.append(paths_dict["default_cover"])

    for c in candidates:
        if not c:
            continue
        c_str = str(c).strip()
        if ".." in Path(c_str).parts:
            continue
        p = Path(c_str)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        if p.exists() and p.is_file():
            return p

    # 4. Auto-discovery fallback: scan covers directories for most recent valid image
    cover_dirs = [
        PROJECT_ROOT / "data" / "uploads" / "covers",
        PROJECT_ROOT / "assets" / "covers",
    ]
    found_covers = []
    for cdir in cover_dirs:
        if cdir.exists():
            for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
                for cp in cdir.glob(ext):
                    if cp.is_file() and cp.stat().st_size > 500:
                        found_covers.append(cp)

    if found_covers:
        # Sort by modification time DESC (newest first)
        found_covers.sort(key=lambda x: x.stat().st_mtime, reverse=True)
        chosen = found_covers[0]
        # Self-heal default_cover in active config if missing
        try:
            rel = str(chosen.relative_to(PROJECT_ROOT)).replace("\\", "/")
            if not cfg.get("default_cover"):
                cfg["default_cover"] = rel
                if not isinstance(cfg.get("paths"), dict):
                    cfg["paths"] = {}
                cfg["paths"]["default_cover"] = rel
                save_config(cfg)
        except Exception:
            pass
        return chosen

    return None


SUPPORTED_PLATFORMS = ("instagram", "vk", "youtube")


def get_account_platform(account_name: Optional[str], cfg: Optional[Dict[str, Any]] = None) -> str:
    """Returns normalized platform for account ('instagram', 'vk', or 'youtube'). Defaults to 'instagram'."""
    if not account_name:
        return "instagram"
    if cfg is None:
        cfg = load_config()
    acc_cfg = (cfg.get("accounts") or {}).get(account_name)
    if not isinstance(acc_cfg, dict):
        acc_cfg = {}
    plat = str(acc_cfg.get("platform") or "").strip().lower()
    if plat in (*SUPPORTED_PLATFORMS, "tiktok", "manual_tg"):
        return plat
    low = account_name.strip().lower()
    if low.startswith("vk"):
        return "vk"
    if low.startswith("yt") or low.startswith("youtube"):
        return "youtube"
    return "instagram"


def get_platform_badge(platform: str) -> str:
    """Returns human-readable icon + label for platform."""
    p = (platform or "instagram").strip().lower()
    if p == "vk":
        return "💙 VK"
    if p == "youtube":
        return "▶️ YouTube"
    return "📸 IG"


def get_distribution_mode(cfg: Optional[Dict[str, Any]] = None) -> str:
    """Returns video distribution mode across configured accounts: 'round_robin' or 'crosspost_platforms'."""
    if cfg is None:
        cfg = load_config()
    if not isinstance(cfg, dict):
        return "round_robin"
    tg_cfg = cfg.get("telegram") if isinstance(cfg.get("telegram"), dict) else {}
    mode = str(cfg.get("distribution_mode", tg_cfg.get("distribution_mode", "round_robin"))).strip().lower()
    return mode if mode in ("round_robin", "crosspost_platforms") else "round_robin"


_ENV_WRITE_LOCK = threading.Lock()


def update_env_file(
    raw_updates: Dict[str, Any],
    env_path: Optional[Path] = None,
    strip_values: bool = False,
) -> Dict[str, str]:
    """Thread-safely and atomically updates key=value pairs in data/.env and os.environ."""
    import re

    target_env = env_path if env_path is not None else (PROJECT_ROOT / "data" / ".env")
    incoming: Dict[str, str] = {}
    for k, v in (raw_updates or {}).items():
        key_str = str(k or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_]+", key_str):
            continue
        val_str = str(v if v is not None else "").replace("\r", "").replace("\n", "")
        if strip_values:
            val_str = val_str.strip()
        incoming[key_str] = val_str

    if not incoming:
        return {}

    with _ENV_WRITE_LOCK:
        existing_lines: List[str] = []
        source_env = target_env if target_env.exists() else (PROJECT_ROOT / ".env")
        if source_env.exists():
            with open(source_env, "r", encoding="utf-8") as f:
                existing_lines = f.readlines()

        written_keys = set()
        new_lines: List[str] = []
        for line in existing_lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k, _ = stripped.split("=", 1)
                k = k.strip()
                if k in incoming:
                    val = incoming[k]
                    new_lines.append(f"{k}={val}\n")
                    os.environ[k] = val
                    written_keys.add(k)
                    continue
            new_lines.append(line)

        for k, val in incoming.items():
            if k not in written_keys:
                new_lines.append(f"{k}={val}\n")
                os.environ[k] = val

        target_env.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_name = tempfile.mkstemp(
            dir=str(target_env.parent), prefix=f".tmp_{target_env.name}_", suffix=".env"
        )
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                f.writelines(new_lines)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, target_env)
        except Exception:
            try:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            except Exception:
                pass
            raise
    return incoming


_RESOLVED_TG_ADMIN_IDS: Dict[str, int] = {}


def _split_tg_tokens(raw_val: str) -> List[str]:
    import re
    if not raw_val:
        return []
    return [t.strip() for t in re.split(r"[\s,;]+", str(raw_val)) if t and t.strip()]


def get_admin_chat_ids(cfg: Optional[Dict[str, Any]] = None) -> List[int]:
    """
    Returns deduplicated numeric Telegram admin IDs from env vars
    (ADMIN_CHAT_ID, ADMIN_CHAT_IDS, ALLOWED_TG_USERS) and config.yaml
    (telegram.allowed_users, telegram.resolved_admin_ids).
    """
    ids: List[int] = []
    seen = set()

    def _add_id(val: Any) -> None:
        s = str(val or "").strip()
        if s.lstrip("-").isdigit():
            uid = int(s)
            if uid != 0 and uid not in seen:
                seen.add(uid)
                ids.append(uid)

    for env_key in ("ADMIN_CHAT_ID", "ADMIN_CHAT_IDS", "ALLOWED_TG_USERS"):
        for tok in _split_tg_tokens(os.getenv(env_key, "")):
            _add_id(tok)

    if cfg is None:
        try:
            cfg = load_config()
        except Exception:
            cfg = {}
    tg_cfg = (cfg.get("telegram") or {}) if isinstance(cfg, dict) and isinstance(cfg.get("telegram"), dict) else {}

    allowed_raw = tg_cfg.get("allowed_users")
    if isinstance(allowed_raw, (list, tuple, set)):
        for item in allowed_raw:
            _add_id(item)

    resolved_map = tg_cfg.get("resolved_admin_ids")
    if isinstance(resolved_map, dict):
        allowed_names = {
            str(item).strip().lstrip("@").lower()
            for item in (allowed_raw or [])
            if str(item or "").strip() and not str(item).strip().lstrip("-").isdigit()
        }
        for env_tok in _split_tg_tokens(os.getenv("ALLOWED_TG_USERS", "")):
            if not env_tok.lstrip("-").isdigit():
                allowed_names.add(env_tok.lstrip("@").lower())
        for uname, uid_val in resolved_map.items():
            norm_u = str(uname or "").strip().lstrip("@").lower()
            if not allowed_names or norm_u in allowed_names:
                _add_id(uid_val)

    for norm_u, uid_val in list(_RESOLVED_TG_ADMIN_IDS.items()):
        _add_id(uid_val)

    return ids


def get_allowed_tg_usernames(cfg: Optional[Dict[str, Any]] = None) -> set:
    """Returns normalized lowercase Telegram usernames (without '@') allowed to use the bot."""
    names = set()
    for tok in _split_tg_tokens(os.getenv("ALLOWED_TG_USERS", "")):
        if not tok.lstrip("-").isdigit():
            clean = tok.lstrip("@").lower()
            if clean:
                names.add(clean)

    if cfg is None:
        try:
            cfg = load_config()
        except Exception:
            cfg = {}
    tg_cfg = (cfg.get("telegram") or {}) if isinstance(cfg, dict) and isinstance(cfg.get("telegram"), dict) else {}
    allowed_raw = tg_cfg.get("allowed_users")
    if isinstance(allowed_raw, (list, tuple, set)):
        for item in allowed_raw:
            s = str(item or "").strip()
            if s and not s.lstrip("-").isdigit():
                names.add(s.lstrip("@").lower())
    return names


def register_resolved_admin_username(username: str, user_id: int) -> None:
    """Caches and persists numeric user_id for an allowed @username upon first interaction."""
    norm_u = str(username or "").strip().lstrip("@").lower()
    if not norm_u or not isinstance(user_id, int) or user_id <= 0:
        return
    if _RESOLVED_TG_ADMIN_IDS.get(norm_u) == user_id:
        return
    _RESOLVED_TG_ADMIN_IDS[norm_u] = user_id
    try:
        cfg_path = get_config_path()
        cfg = load_config(cfg_path)
        if not isinstance(cfg, dict):
            cfg = {}
        if not isinstance(cfg.get("telegram"), dict):
            cfg["telegram"] = {}
        res_map = cfg["telegram"].get("resolved_admin_ids")
        if not isinstance(res_map, dict):
            res_map = {}
            cfg["telegram"]["resolved_admin_ids"] = res_map
        if res_map.get(norm_u) != user_id:
            res_map[norm_u] = user_id
            save_config(cfg, cfg_path)
            logging.getLogger("reels_factory").info(
                f"🔑 Resolved Telegram user @{norm_u} -> user_id={user_id}"
            )
    except Exception:
        pass


def add_allowed_tg_user(target: str, config_path: Optional[Path] = None) -> str:
    """Adds a Telegram user ID or @username to telegram.allowed_users and returns normalized entry."""
    clean = str(target or "").strip()
    if not clean:
        raise ValueError("Empty Telegram user")
    norm = clean if clean.lstrip("-").isdigit() else clean.lstrip("@")
    path = config_path or get_config_path()
    cfg = load_config(path)
    if not isinstance(cfg, dict):
        cfg = {}
    if not isinstance(cfg.get("telegram"), dict):
        cfg["telegram"] = {}
    users = cfg["telegram"].get("allowed_users")
    if not isinstance(users, list):
        users = []
    existing_norm = {str(u).strip().lstrip("@").lower() for u in users}
    if norm.lstrip("@").lower() not in existing_norm:
        users.append(norm)
    cfg["telegram"]["allowed_users"] = users
    save_config(cfg, path)
    return norm


def remove_allowed_tg_user(target: str, config_path: Optional[Path] = None) -> bool:
    """Removes a Telegram user ID or @username from telegram.allowed_users and cached resolved IDs."""
    norm_low = str(target or "").strip().lstrip("@").lower()
    if not norm_low:
        return False
    _RESOLVED_TG_ADMIN_IDS.pop(norm_low, None)
    path = config_path or get_config_path()
    cfg = load_config(path)
    if not isinstance(cfg, dict) or not isinstance(cfg.get("telegram"), dict):
        return False
    users = cfg["telegram"].get("allowed_users")
    removed = False
    if isinstance(users, list):
        new_users = [u for u in users if str(u).strip().lstrip("@").lower() != norm_low]
        if len(new_users) != len(users):
            cfg["telegram"]["allowed_users"] = new_users
            removed = True
    res_map = cfg["telegram"].get("resolved_admin_ids")
    if isinstance(res_map, dict) and norm_low in res_map:
        del res_map[norm_low]
        removed = True
    if removed:
        save_config(cfg, path)
    return removed


