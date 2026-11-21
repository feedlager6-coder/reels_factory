import logging
import os
import shutil
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, Optional
import yaml
from dotenv import load_dotenv

# Root directory of the reels_factory project
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def cleanup_volume_storage():
    """
    Railway Volume 500 MB protection:
    Removes any accidental heavy files from data/ (like data/banner_alpha.* which is >1GB)
    so the 500 MB persistent disk stays cleanly under 20-40 MB.
    """
    data_dir = PROJECT_ROOT / "data"
    for p in data_dir.glob("banner_alpha.*"):
        try:
            p.unlink()
        except Exception:
            pass

    cache_dir = data_dir / "studio_cache"
    if cache_dir.exists():
        try:
            cached_files = sorted(cache_dir.glob("*.*"), key=lambda f: f.stat().st_mtime)
            total_size = sum(f.stat().st_size for f in cached_files)
            if total_size > 40 * 1024 * 1024:
                for f in cached_files[:len(cached_files)//2]:
                    try:
                        f.unlink()
                    except Exception:
                        pass
        except Exception:
            pass

    # Ensure Volume config does not point banner_alpha back to data/
    vol_config = data_dir / "config.yaml"
    if vol_config.exists():
        try:
            with open(vol_config, "r", encoding="utf-8") as f:
                vcfg = yaml.safe_load(f) or {}
            paths = vcfg.get("paths", {})
            if "data/banner_alpha" in paths.get("banner_alpha", ""):
                paths["banner_alpha"] = "assets/banner_alpha.mov"
                with open(vol_config, "w", encoding="utf-8") as f:
                    yaml.safe_dump(vcfg, f, allow_unicode=True, sort_keys=False)
        except Exception:
            pass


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

    cleanup_volume_storage()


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


def _deep_merge_missing_keys(target: Dict[str, Any], source: Dict[str, Any]) -> bool:
    """Recursively adds keys from source into target ONLY if missing in target. Returns True if changed."""
    changed = False
    for k, v in source.items():
        if k not in target:
            target[k] = v
            changed = True
        elif isinstance(v, dict) and isinstance(target.get(k), dict):
            if _deep_merge_missing_keys(target[k], v):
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
                    with open(active_cfg, "w", encoding="utf-8") as f:
                        yaml.safe_dump(user_cfg, f, allow_unicode=True, sort_keys=False)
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
    """Saves updated configuration dictionary to data/config.yaml (or specified path)."""
    if config_path is None:
        config_path = get_config_path()

    config_path.parent.mkdir(parents=True, exist_ok=True)
    with open(config_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(config, f, allow_unicode=True, sort_keys=False)

    return config_path


def get_env_var(key: str, default: Optional[str] = None, required: bool = False) -> str:
    """Retrieves an environment variable with optional requirement check."""
    val = os.getenv(key, default)
    if required and (val is None or val == ""):
        raise ValueError(f"Required environment variable '{key}' is not set in .env")
    return val or ""
