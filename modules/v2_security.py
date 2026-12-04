"""Security, SSRF protection, command sanitization, and token helpers for Reels Factory v2."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import secrets
import socket
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple
from urllib.parse import urlparse


ALLOWED_STREAM_HOSTS = frozenset(
    {
        "twitch.tv",
        "www.twitch.tv",
        "m.twitch.tv",
        "clips.twitch.tv",
        "kick.com",
        "www.kick.com",
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "youtu.be",
    }
)

ALLOWED_HLS_SUFFIXES = (
    "ttvnw.net",
    "live-video.net",
    "googlevideo.com",
    "kick.com",
    "twitch.tv",
)

HANDLE_RE = re.compile(r"^[A-Za-z0-9_.-]{2,64}$")
ACCOUNT_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
TG_CHANNEL_RE = re.compile(
    r"^(?:@?[A-Za-z][A-Za-z0-9_]{3,31}|https://t\.me/(?:\+[A-Za-z0-9_-]{8,64}|[A-Za-z][A-Za-z0-9_]{3,31}))$"
)

# Matches key:value / key=value pairs and known token formats (Bearer, OpenAI/Groq, Google AIza, VK, TG)
_KEY_VAL_RE = re.compile(
    r"""(["']?(?:access_token|refresh_token|client_secret|api_key|token|password|secret)["']?\s*[:=]\s*["']?)[^\s"',}&]+""",
    re.IGNORECASE,
)
_KNOWN_TOKEN_RE = re.compile(
    r"(bearer\s+[A-Za-z0-9._~+/=-]{6,}|sk-[A-Za-z0-9_-]{10,}|gsk_[A-Za-z0-9_-]{10,}|AIza[A-Za-z0-9_-]{15,}|vk1\.a\.[A-Za-z0-9_-]{10,}|\b\d{7,12}:AA[A-Za-z0-9_-]{25,})",
    re.IGNORECASE,
)


def redact_secrets(text: str) -> str:
    """Redacts API keys, OAuth/VK/Telegram tokens, and URL credentials from logs and errors."""
    if not text:
        return ""
    cleaned = re.sub(r"(https?://)[^/@\s]+:[^/@\s]+@", r"\1[REDACTED]@", str(text))
    cleaned = _KEY_VAL_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _KNOWN_TOKEN_RE.sub("[REDACTED]", cleaned)
    return cleaned


def is_ip_blocked(ip_str: str) -> bool:
    """Returns True if IP falls into non-global, CGNAT (100.64/10), private, loopback, or wrapped ranges."""
    try:
        ip_obj = ipaddress.ip_address(ip_str.strip("[]"))
    except ValueError:
        return True
    candidates = [ip_obj]
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            candidates.append(ip_obj.ipv4_mapped)
        if ip_obj.sixtofour is not None:
            candidates.append(ip_obj.sixtofour)
        if ip_obj.teredo is not None:
            candidates.extend(ip_obj.teredo)

    for ip in candidates:
        if (
            not ip.is_global
            or ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return True
    return False


def _host_matches_allowlist(host: str, allowed_hosts: Iterable[str], allowed_suffixes: Iterable[str] = ()) -> bool:
    h = host.lower().rstrip(".")
    if h in {x.lower().rstrip(".") for x in allowed_hosts}:
        return True
    for sfx in allowed_suffixes:
        s = sfx.lower().lstrip(".").rstrip(".")
        if h == s or h.endswith("." + s):
            return True
    return False


def validate_public_https_url(
    url: str,
    allowed_hosts: Optional[Iterable[str]] = None,
    allowed_suffixes: Iterable[str] = (),
    resolve_dns: bool = False,
) -> Tuple[bool, str]:
    """Validates HTTPS scheme, port 443, safe host allowlist, and non-private/non-CGNAT IPs."""
    raw = (url or "").strip()
    if not raw or raw.startswith("-"):
        return False, "Недопустимый URL (пусто или начинается с дефиса)"
    if any(ord(ch) < 32 or ch.isspace() for ch in raw):
        return False, "URL содержит недопустимые управляющие символы"
    try:
        parsed = urlparse(raw)
        port = parsed.port
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return False, "Некорректный формат URL или порта"
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return False, "Разрешены только защищённые HTTPS-ссылки"
    if port not in (None, 443):
        return False, "Разрешён только стандартный порт 443"
    if parsed.username or parsed.password:
        return False, "Запрещены встроенные логины/пароли в URL"
    if not host:
        return False, "Не удалось определить домен"
    hosts_check = ALLOWED_STREAM_HOSTS if allowed_hosts is None else allowed_hosts
    if not _host_matches_allowlist(host, hosts_check, allowed_suffixes):
        return False, f"Домен '{host}' не входит в разрешённый список платформ"
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
        except socket.gaierror:
            return False, f"Не удалось разрешить DNS для '{host}'"
        if not infos:
            return False, f"Пустой DNS-ответ для '{host}'"
        for info in infos:
            ip_addr = info[4][0]
            if is_ip_blocked(ip_addr):
                return False, f"Доступ к внутреннему/приватному IP ({ip_addr}) заблокирован"
    return True, host


def validate_proxy_url(proxy_url: Optional[str]) -> Optional[str]:
    """Validates optional outbound proxy URL scheme/host and rejects argument injection."""
    if not proxy_url:
        return None
    raw = str(proxy_url).strip()
    if not raw or raw.startswith("-") or any(ord(ch) < 32 or ch.isspace() for ch in raw):
        raise ValueError("Некорректный URL прокси")
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https", "socks5", "socks5h") or not parsed.hostname:
        raise ValueError("Прокси должен использовать http/https/socks5")
    return raw


def validate_tracked_source(source_type: str, handle_or_url: str, resolve_dns: bool = False) -> Tuple[bool, str, str]:
    """Validates and normalizes a tracked streamer handle/URL or Telegram donor channel."""
    st = (source_type or "").strip().lower()
    raw = (handle_or_url or "").strip()
    if not raw or raw.startswith("-"):
        return False, "", "Пустой или некорректный идентификатор источника"
    if st == "tg_channel":
        if TG_CHANNEL_RE.match(raw):
            if raw.lower().startswith("https://t.me/"):
                slug = raw.split("://", 1)[1].split("/", 1)[1].strip("/")
                normalized = f"@{slug}" if not slug.startswith("+") else f"https://t.me/{slug}"
            else:
                normalized = raw if raw.startswith("@") else f"@{raw}"
            return True, normalized, ""
        return False, "", "Укажите @channel_name или https://t.me/+InviteHash"

    if st in {"twitch", "kick", "youtube"}:
        low = raw.lower()
        if low.startswith("https://"):
            ok, info = validate_public_https_url(raw, ALLOWED_STREAM_HOSTS, resolve_dns=resolve_dns)
            if not ok:
                return False, "", info
            return True, raw, ""
        if low.startswith("http://") or "://" in low:
            return False, "", "Используйте HTTPS-ссылку вместо небезопасной схемы"
        if HANDLE_RE.match(raw.lstrip("@")):
            clean_handle = raw.lstrip("@")
            return True, clean_handle, ""
        return False, "", "Укажите ник канала (буквы/цифры/_) или полную HTTPS-ссылку"

    return False, "", f"Неизвестный тип источника: {st}"


def build_safe_ytdlp_command(ytdlp_bin: str, args: Iterable[str], url: str, resolve_dns: bool = True) -> list[str]:
    """Constructs a hardened yt-dlp command with --no-config, https-only proto, and `--` separator."""
    ok, reason = validate_public_https_url(url, ALLOWED_STREAM_HOSTS, resolve_dns=resolve_dns)
    if not ok:
        raise ValueError(f"Unsafe URL rejected for yt-dlp: {reason}")
    cmd = [ytdlp_bin, "--no-config", "--proto", "https"]
    cmd.extend(args)
    cmd.extend(["--", url])
    return cmd


def escape_ass_text(text: str) -> str:
    """Safely escapes untrusted text for libass Dialogue lines, neutralizing {tags} and literal \\N."""
    if not text:
        return ""
    sentinel = "\x00NEWLINE\x00"
    s = str(text).replace("\r\n", sentinel).replace("\n", sentinel).replace("\r", " ")
    s = s.replace("\\", "\\\\")
    # Convert braces to fullwidth so libass never parses untrusted text as override tags
    s = s.replace("{", "\uff5b").replace("}", "\uff5d")
    s = s.replace(sentinel, "\\N")
    return s


def ensure_safe_path_within(root_dir: Path, candidate_path: Path) -> Path:
    """Prevents directory traversal outside the designated root directory."""
    resolved_root = root_dir.resolve()
    resolved_candidate = candidate_path.resolve()
    if not resolved_candidate.is_relative_to(resolved_root):
        raise ValueError(f"Path traversal blocked: {resolved_candidate} escapes {resolved_root}")
    return resolved_candidate


_EVENTSUB_LOCK = threading.Lock()


def verify_twitch_eventsub_signature(
    secret: str,
    message_id: str,
    message_timestamp: str,
    raw_body: bytes,
    signature_header: str,
    seen_cache: Optional[Dict[str, float]] = None,
    max_skew_seconds: int = 600,
    max_cache_entries: int = 10000,
) -> Tuple[bool, str]:
    """Verifies Twitch EventSub HMAC-SHA256 signature, TZ-aware 10-min skew, and message replay."""
    if not secret or not message_id or not message_timestamp or not signature_header:
        return False, "Missing required EventSub headers or secret"
    try:
        ts_dt = datetime.fromisoformat(message_timestamp.replace("Z", "+00:00"))
        if ts_dt.tzinfo is None:
            return False, "Missing timezone in EventSub timestamp"
        skew = abs(time.time() - ts_dt.timestamp())
        if skew > max_skew_seconds:
            return False, f"Stale EventSub timestamp (skew={int(skew)}s)"
    except Exception:
        return False, "Invalid EventSub timestamp format"

    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"),
        message_id.encode("utf-8") + message_timestamp.encode("utf-8") + raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature_header.strip()):
        return False, "Invalid EventSub HMAC signature"

    if seen_cache is not None:
        with _EVENTSUB_LOCK:
            now_ts = time.time()
            expired = [k for k, exp in list(seen_cache.items()) if exp <= now_ts]
            for k in expired:
                seen_cache.pop(k, None)
            if len(seen_cache) >= max_cache_entries:
                oldest_key = next(iter(seen_cache))
                seen_cache.pop(oldest_key, None)
            if message_id in seen_cache:
                return False, "Duplicate EventSub replay rejected"
            seen_cache[message_id] = now_ts + 900.0
    return True, "ok"


class OneTimeTokenStore:
    """Thread-safe ephemeral store for OAuth state and Telegram deep-link tokens with atomic consume."""

    def __init__(self, ttl_seconds: int = 600, max_entries: int = 5000):
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._tokens: Dict[str, Tuple[Dict[str, Any], float]] = {}

    def issue(self, payload: Dict[str, Any]) -> str:
        raw_token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        with self._lock:
            self._prune()
            while len(self._tokens) >= self._max_entries:
                oldest = next(iter(self._tokens))
                self._tokens.pop(oldest, None)
            self._tokens[digest] = (dict(payload), time.time() + self._ttl)
        return raw_token

    def consume(self, raw_token: str) -> Optional[Dict[str, Any]]:
        if not raw_token:
            return None
        digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        with self._lock:
            self._prune()
            entry = self._tokens.pop(digest, None)
        if not entry:
            return None
        payload, exp = entry
        if time.time() > exp:
            return None
        return payload

    def _prune(self) -> None:
        now = time.time()
        expired = [k for k, (_, exp) in list(self._tokens.items()) if exp <= now]
        for k in expired:
            self._tokens.pop(k, None)
