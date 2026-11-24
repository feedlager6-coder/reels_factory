import os
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Generator, Optional, Tuple

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from modules.config import get_logger

logger = get_logger("storage_r2")


def get_r2_client():
    """Builds a boto3 S3 client for Cloudflare R2."""
    account_id = os.getenv("R2_ACCOUNT_ID", "").strip()
    access_key = os.getenv("R2_ACCESS_KEY_ID", "").strip()
    secret_key = os.getenv("R2_SECRET_ACCESS_KEY", "").strip()

    if not (account_id and access_key and secret_key):
        raise ValueError("Cloudflare R2 credentials (R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY) not set in .env")

    endpoint_url = f"https://{account_id}.r2.cloudflarestorage.com"

    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=Config(signature_version="s3v4"),
        region_name="auto",
    )


def _clean_env_val(name: str) -> str:
    return os.getenv(name, "").strip().strip('"').strip("'")


def is_r2_configured() -> bool:
    account_id = _clean_env_val("R2_ACCOUNT_ID")
    access_key = _clean_env_val("R2_ACCESS_KEY_ID")
    secret_key = _clean_env_val("R2_SECRET_ACCESS_KEY")
    bucket_name = _clean_env_val("R2_BUCKET_NAME")
    return bool(account_id and access_key and secret_key and bucket_name)


def test_r2_connection() -> Tuple[bool, str]:
    """Tests R2 connection by uploading a 1-byte test file, checking it, and deleting it."""
    try:
        if not is_r2_configured():
            return False, "Не все параметры R2 настроены в .env (R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET_NAME)"
        client = get_r2_client()
        bucket_name = _clean_env_val("R2_BUCKET_NAME")
        test_key = f"test_connection_{uuid.uuid4().hex[:8]}.txt"
        client.put_object(Bucket=bucket_name, Key=test_key, Body=b"1")
        client.head_object(Bucket=bucket_name, Key=test_key)
        client.delete_object(Bucket=bucket_name, Key=test_key)
        return True, f"Подключение успешно! Бакет '{bucket_name}' доступен на чтение и запись."
    except Exception as e:
        return False, f"Ошибка подключения к R2: {e}"


def upload_to_r2(local_path: Path, key: Optional[str] = None, content_type: Optional[str] = None) -> Tuple[str, str]:
    """
    Uploads a video or image file to Cloudflare R2.
    Returns: (public_url, key)
    """
    if not local_path.exists():
        raise FileNotFoundError(f"Local file does not exist: {local_path}")

    client = get_r2_client()
    bucket_name = os.getenv("R2_BUCKET_NAME", "").strip().strip('"').strip("'")
    public_base = os.getenv("R2_PUBLIC_BASE_URL", "").strip().strip('"').strip("'").rstrip("/")
    if public_base and not public_base.startswith(("http://", "https://")):
        public_base = f"https://{public_base}"

    if not key:
        import re
        safe_name = re.sub(r'[^a-zA-Z0-9_\-\.]', '_', local_path.name)
        if not safe_name or safe_name.startswith('.'):
            safe_name = f"media{local_path.suffix.lower() or '.bin'}"
        key = f"reels/{uuid.uuid4().hex}_{safe_name}"

    if not content_type:
        ext = local_path.suffix.lower()
        if ext in (".jpg", ".jpeg"):
            content_type = "image/jpeg"
        elif ext == ".png":
            content_type = "image/png"
        else:
            content_type = "video/mp4"

    with open(local_path, "rb") as f:
        client.put_object(
            Bucket=bucket_name,
            Key=key,
            Body=f,
            ContentType=content_type,
            CacheControl="public, max-age=3600",
        )

    if public_base:
        public_url = f"{public_base}/{key}"
    else:
        logger.warning(
            "⚠️ R2_PUBLIC_BASE_URL is not configured — falling back to S3 presigned GET URL "
            "(note: HEAD requests fail 403 on presigned get_object URLs; configure R2_PUBLIC_BASE_URL like https://pub-xxx.r2.dev)."
        )
        public_url = client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket_name, "Key": key},
            ExpiresIn=3600,
        )
    return public_url, key


def delete_from_r2(key: str) -> bool:
    """Deletes an object from Cloudflare R2."""
    try:
        client = get_r2_client()
        bucket_name = os.getenv("R2_BUCKET_NAME", "").strip().strip('"').strip("'")
        client.delete_object(Bucket=bucket_name, Key=key)
        return True
    except Exception as e:
        logger.warning(f"⚠️ Error deleting {key} from R2: {e}")
        return False


@contextmanager
def temp_r2_upload(local_path: Path, key: Optional[str] = None, content_type: Optional[str] = None) -> Generator[Tuple[str, str], None, None]:
    """
    Context manager that uploads a file to R2, yields (public_url, key),
    and guarantees deletion of the R2 object in the finally block.
    """
    public_url, obj_key = upload_to_r2(local_path, key=key, content_type=content_type)
    try:
        yield public_url, obj_key
    finally:
        delete_from_r2(obj_key)
