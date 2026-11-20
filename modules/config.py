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

# Load environment variables
load_dotenv(PROJECT_ROOT / ".env")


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


def load_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """Loads config.yaml and resolves path strings to Path objects."""
    if config_path is None:
        config_path = PROJECT_ROOT / "config.yaml"

    if not config_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {config_path}")

    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}

    return config


def get_env_var(key: str, default: Optional[str] = None, required: bool = False) -> str:
    """Retrieves an environment variable with optional requirement check."""
    val = os.getenv(key, default)
    if required and (val is None or val == ""):
        raise ValueError(f"Required environment variable '{key}' is not set in .env")
    return val or ""
