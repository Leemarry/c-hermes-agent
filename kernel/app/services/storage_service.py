import hashlib
import io
from functools import lru_cache
import anyio
from minio import Minio
from PIL import Image
from app.core.config import get_settings
from app.core.platform_limits import default_limit


@lru_cache
def get_minio_client() -> Minio:
    settings = get_settings()
    return Minio(
        settings.minio_endpoint,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key,
        secure=settings.minio_secure,
    )


def _ensure_bucket_sync(bucket_name: str) -> None:
    client = get_minio_client()
    if not client.bucket_exists(bucket_name):
        client.make_bucket(bucket_name)


async def ensure_bucket() -> None:
    settings = get_settings()
    await anyio.to_thread.run_sync(_ensure_bucket_sync, settings.minio_bucket)


def _put_bytes_sync(bucket: str, object_key: str, data: bytes, content_type: str) -> None:
    client = get_minio_client()
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)
    if object_key.startswith('blobs/'):
        try:
            client.stat_object(bucket, object_key)
            return
        except Exception:
            pass
    client.put_object(
        bucket,
        object_key,
        io.BytesIO(data),
        length=len(data),
        content_type=content_type or 'application/octet-stream',
    )


def _get_bytes_sync(bucket: str, object_key: str) -> bytes:
    client = get_minio_client()
    resp = client.get_object(bucket, object_key)
    try:
        return resp.read()
    finally:
        resp.close()
        resp.release_conn()


def make_thumbnail_webp(data: bytes, max_size: tuple[int, int] = (480, 480)) -> bytes | None:
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.mode in ('RGBA', 'LA', 'P'):
                img = img.convert('RGBA')
            else:
                img = img.convert('RGB')
            img.thumbnail(max_size, Image.Resampling.LANCZOS)
            out = io.BytesIO()
            img.save(out, format='WEBP', quality=82)
            return out.getvalue()
    except Exception:
        return None


async def store_asset_blob(data: bytes, mime_type: str) -> tuple[str, str, str | None]:
    """Store raw file deduplicated by SHA-256 and generate a WebP thumbnail for images."""
    settings = get_settings()
    sha256 = hashlib.sha256(data).hexdigest()
    object_key = f'blobs/{sha256[:2]}/{sha256}'
    await anyio.to_thread.run_sync(
        _put_bytes_sync, settings.minio_bucket, object_key, data, mime_type
    )
    thumb_key: str | None = None
    if mime_type.startswith('image/') and mime_type != 'image/svg+xml':
        thumb_bytes = await anyio.to_thread.run_sync(make_thumbnail_webp, data)
        if thumb_bytes:
            thumb_key = f'thumbs/{sha256[:2]}/{sha256}.webp'
            await anyio.to_thread.run_sync(
                _put_bytes_sync, settings.minio_bucket, thumb_key, thumb_bytes, 'image/webp'
            )
    return (sha256, object_key, thumb_key)


MAX_RUNTIME_ARTIFACT_BYTES = default_limit('max_runtime_artifact_mb') * 1024 * 1024


async def store_runtime_artifact(
    tenant_id, artifact_id, data: bytes, mime_type: str, *, max_bytes: int | None = None
) -> str:
    """Store a temporary sandbox-generated artifact in MinIO (configurable MB cap)."""
    cap = max_bytes if max_bytes is not None else MAX_RUNTIME_ARTIFACT_BYTES
    if not data or len(data) > cap:
        cap_mb = max(1, cap // (1024 * 1024))
        raise ValueError(f'附件大小不合法或超过 {cap_mb} MB 限制')
    settings = get_settings()
    object_key = f'runtime-artifacts/{tenant_id}/{artifact_id}'
    await anyio.to_thread.run_sync(
        _put_bytes_sync, settings.minio_bucket, object_key, data, mime_type
    )
    return object_key


async def read_runtime_artifact(tenant_id, artifact_id) -> bytes:
    settings = get_settings()
    object_key = f'runtime-artifacts/{tenant_id}/{artifact_id}'
    return await anyio.to_thread.run_sync(_get_bytes_sync, settings.minio_bucket, object_key)


async def read_object_bytes(object_key: str) -> bytes:
    settings = get_settings()
    return await anyio.to_thread.run_sync(_get_bytes_sync, settings.minio_bucket, object_key)
