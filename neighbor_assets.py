"""Persistent on-demand portraits for the neighbor guide."""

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
MAX_SIDE = 512
_slots = asyncio.Semaphore(6)
_locks: dict[Path, asyncio.Lock] = {}
_retry_after: dict[tuple[Path, str], float] = {}


def _valid_cached_portrait(path: Path) -> bool:
    """Check an existing download or a manually installed offline portrait.

    Args:
        path: Expected WebP path in persistent storage.

    Returns:
        Whether the file is readable and fits the portrait bounds.
    """
    try:
        if 0 < path.stat().st_size <= MAX_BYTES:
            with Image.open(path, formats=("WEBP",)) as image:
                if max(image.size) <= MAX_SIDE:
                    image.load()
                    return True
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return False


def _store_portrait(target: Path, body: bytes) -> None:
    """Validate and atomically install a display-sized portrait.

    Args:
        target: Version-specific destination in the plugin's data directory.
        body: Bounded image bytes downloaded from the catalog or configured mirror.

    Raises:
        OSError: The image cannot be decoded or the cache cannot be written.
        ValueError: The source dimensions exceed the expected artwork size.
    """
    with Image.open(BytesIO(body), formats=("PNG", "WEBP")) as image:
        if max(image.size) > 2048:
            raise ValueError("Oversized neighbor portrait")
        image.load()
        if image.format != "WEBP" or max(image.size) > MAX_SIDE:
            image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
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


async def _download_portrait(url: str, target: Path) -> None:
    """Fetch one portrait within the shared concurrency and byte budgets.

    Args:
        url: Catalog URL or operator-configured mirror URL.
        target: Destination file for the validated image.

    Raises:
        aiohttp.ClientError: The network request failed.
        ValueError: The origin returned an unexpected status, size, or image.
        OSError: The image cannot be read or cached.
    """
    async with _slots, aiohttp.ClientSession(trust_env=True) as session:
        async with session.get(url, allow_redirects=False) as response:
            if response.status != 200 or (response.content_length or 0) > MAX_BYTES:
                raise ValueError("Invalid neighbor portrait response")
            body = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                body.extend(chunk)
                if len(body) > MAX_BYTES:
                    raise ValueError("Oversized neighbor portrait response")
    await asyncio.to_thread(_store_portrait, target, bytes(body))


async def neighbor_portrait(
    record: dict, cache_dir: Path, base_url: str = ""
) -> Path | None:
    """Return the cached illustration, coalescing simultaneous cache misses.

    Args:
        record: Neighbor entry from the bundled catalog.
        cache_dir: Persistent neighbors directory under the plugin's data folder.
        base_url: Optional HTTPS directory serving the separate WebP resource pack.

    Returns:
        The local WebP path, or None when the portrait is unavailable.
    """
    source = record.get("portrait", "")
    if not isinstance(source, str) or not source.startswith(SOURCE):
        return None
    filename = hashlib.sha256(source.encode()).hexdigest()[:20] + ".webp"
    target = cache_dir / filename
    async with _locks.setdefault(target, asyncio.Lock()):
        if await asyncio.to_thread(_valid_cached_portrait, target):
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
                url = f"{base}/{filename}"
            await asyncio.wait_for(_download_portrait(url, target), timeout=4)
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
