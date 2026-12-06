"""Persistent on-demand portraits and gift icons for the neighbor guide."""

import asyncio
import hashlib
import time
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import aiohttp
from PIL import Image

SOURCE = "https://bugu.nsun200512.cc/media/neighbors/portraits/"
MAX_BYTES = 2 * 1024 * 1024
GIFT_SOURCE = "https://bugu.nsun200512.cc/assets/items/"
PORTRAIT_SIDE = 800
GIFT_SIDE = 144
_slots = asyncio.Semaphore(6)
_locks: dict[Path, asyncio.Lock] = {}
_retry_after: dict[tuple[Path, str], float] = {}


def _valid_cached_artwork(path: Path, max_side: int) -> bool:
    """Check an existing download or a manually installed offline portrait.

    Args:
        path: Expected WebP path in persistent storage.
        max_side: Maximum supported pixel dimension.

    Returns:
        Whether the file is readable and fits the artwork bounds.
    """
    try:
        if 0 < path.stat().st_size <= MAX_BYTES:
            with Image.open(path, formats=("WEBP",)) as image:
                if max(image.size) <= max_side:
                    image.load()
                    return True
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return False


def _store_artwork(target: Path, body: bytes, max_side: int) -> None:
    """Validate and atomically install display-sized artwork.

    Args:
        target: Version-specific destination in the plugin's data directory.
        body: Bounded image bytes downloaded from the catalog or configured mirror.
        max_side: Longest output edge in pixels.

    Raises:
        OSError: The image cannot be decoded or the cache cannot be written.
        ValueError: The source dimensions exceed the expected artwork size.
    """
    with Image.open(BytesIO(body), formats=("PNG", "WEBP")) as image:
        if max(image.size) > 2048:
            raise ValueError("Oversized neighbor artwork")
        image.load()
        if image.format != "WEBP" or max(image.size) > max_side:
            image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            encoded = BytesIO()
            image.convert("RGBA").save(encoded, "WEBP", quality=88, method=4)
            body = encoded.getvalue()

    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        staged = Path(temp.name)
    try:
        staged.write_bytes(body)
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)


async def _download_artwork(
    url: str, target: Path, max_side: int, fallback: str | None
) -> None:
    """Download and validate one artwork file before publishing it to readers.

    Args:
        url: Catalog URL or operator-configured mirror URL.
        target: Destination of the validated WebP.
        max_side: Longest output edge in pixels.
        fallback: Original gift icon URL for mirrors missing the new gift pack.

    Raises:
        aiohttp.ClientError: The network request failed.
        ValueError: The response or image is invalid.
        OSError: The image cannot be read or cached.
    """
    urls = (url, fallback) if fallback else (url,)
    async with _slots, aiohttp.ClientSession(trust_env=True) as session:
        for candidate in urls:
            async with session.get(candidate, allow_redirects=False) as response:
                if candidate != urls[-1] and response.status in (404, 410):
                    continue
                if response.status != 200 or (response.content_length or 0) > MAX_BYTES:
                    raise ValueError("Invalid neighbor artwork response")
                body = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        raise ValueError("Oversized neighbor artwork response")
                break
    await asyncio.to_thread(_store_artwork, target, bytes(body), max_side)


async def _cached_artwork(
    source: str, cache_dir: Path, base_url: str, *, gift: bool
) -> Path | None:
    """Resolve, fetch and cache artwork shared across guide queries.

    Args:
        source: Artwork URL from the bundled catalog.
        cache_dir: Neighbors directory under the persistent plugin data folder.
        base_url: Optional HTTPS directory serving a separate artwork pack.
        gift: Use the gift icon origin, mirror subdirectory and size limit.

    Returns:
        The local image path on success, or None when unavailable.
    """
    prefix = GIFT_SOURCE if gift else SOURCE
    if not isinstance(source, str) or not source.startswith(prefix):
        return None
    filename = hashlib.sha256(source.encode()).hexdigest()[:20] + ".webp"
    relative = f"gifts/{filename}" if gift else filename
    target = cache_dir / relative
    max_side = GIFT_SIDE if gift else PORTRAIT_SIDE
    async with _locks.setdefault(target, asyncio.Lock()):
        if await asyncio.to_thread(_valid_cached_artwork, target, max_side):
            return target

        if not isinstance(base_url, str):
            return None
        base = base_url.strip().rstrip("/")
        key = target, base
        if _retry_after.get(key, 0) > time.monotonic():
            return None
        try:
            url = source
            if base:
                parts = urlsplit(base)
                if (
                    parts.scheme != "https"
                    or not parts.hostname
                    or parts.username
                    or parts.password
                    or parts.query
                    or parts.fragment
                ):
                    return None
                url = f"{base}/{relative}"
            await asyncio.wait_for(
                _download_artwork(
                    url, target, max_side, source if gift and base else None
                ),
                timeout=4,
            )
        except (
            asyncio.TimeoutError,
            aiohttp.ClientError,
            OSError,
            ValueError,
            Image.DecompressionBombError,
        ):
            _retry_after[key] = time.monotonic() + 30
            return None
        _retry_after.pop(key, None)
        return target


async def neighbor_portrait(
    record: dict, cache_dir: Path, base_url: str = ""
) -> Path | None:
    """Resolve a catalog portrait from the shared asset cache.

    Args:
        record: Neighbor entry from the bundled catalog.
        cache_dir: Persistent neighbors directory under the plugin's data folder.
        base_url: Optional HTTPS directory serving the artwork pack.

    Returns:
        A local portrait file, or None if no portrait is available.
    """
    return await _cached_artwork(
        record.get("portrait", ""), cache_dir, base_url, gift=False
    )


async def neighbor_gift_icon(
    source: str, cache_dir: Path, base_url: str = ""
) -> Path | None:
    """Resolve a favorite item's icon from the shared asset cache.

    Args:
        source: Verified gift icon URL from the bundled item index.
        cache_dir: Persistent neighbors directory under the plugin's data folder.
        base_url: Optional HTTPS directory serving the artwork pack.

    Returns:
        A local gift icon file, or None if unavailable.
    """
    return await _cached_artwork(source, cache_dir, base_url, gift=True)
