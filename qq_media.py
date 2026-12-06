"""QQ Markdown image material uploads."""

import asyncio
import hashlib
import re
from urllib.parse import urlsplit

import aiohttp
from yarl import URL


async def upload_card(api, png: bytes) -> tuple[str, str]:
    """Upload a PNG for use in a QQ Markdown message.

    Args:
        api: The current QQ bot's authenticated BotAPI.
        png: Encoded PNG image bytes.

    Returns:
        The Markdown image URI and the ID to release after sending.

    Raises:
        ValueError: The image or a server response is invalid.
        RuntimeError: The storage service rejected the upload.
    """
    from botpy.http import Route

    if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > 10_000_000:
        raise ValueError("Invalid QQ card image")
    checksum = hashlib.md5(png, usedforsecurity=False).hexdigest()
    metadata = {
        "file_name": f"field-guide-{checksum}.png",
        "file_size": len(png),
        "content_type": "image/png",
        "md5": checksum,
        "sha1": hashlib.sha1(png, usedforsecurity=False).hexdigest(),
    }
    prepared = await asyncio.wait_for(
        api._http.request(Route("POST", "/v2/media-images/prepare"), json=metadata),
        timeout=20,
    )
    if not isinstance(prepared, dict) or not prepared.get("upload_id"):
        raise ValueError("Missing QQ upload ID")
    address = prepared.get("presigned_url")
    parsed = urlsplit(address) if isinstance(address, str) else None
    if (
        not parsed
        or parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
    ):
        raise ValueError("Invalid QQ storage URL")

    # Preserve the signed query bytes and keep bot credentials off storage requests.
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=30)
    ) as session:
        async with session.put(
            URL(address, encoded=True),
            data=png,
            headers={"Content-Type": "image/png"},
            allow_redirects=False,
        ) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError(f"QQ image storage returned HTTP {response.status}")
            etag = response.headers.get("ETag", "").strip('"').lower()
            if etag != checksum:
                raise ValueError("QQ image storage checksum mismatch")

    completed = await asyncio.wait_for(
        api._http.request(
            Route("POST", "/v2/media-images/complete"),
            json={"upload_id": prepared["upload_id"], "md5": etag},
        ),
        timeout=20,
    )
    if not isinstance(completed, dict) or not isinstance(
        completed.get("image_id"), str
    ):
        raise ValueError("Missing QQ material ID")
    image_id = completed["image_id"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", image_id):
        raise ValueError("Invalid QQ material ID")
    uri = completed.get("url")
    if not isinstance(uri, str) or not re.fullmatch(
        r"qqbot-media://image/v1/[a-zA-Z0-9._~%+/=-]+", uri
    ):
        await delete_card(api, image_id)
        raise ValueError("Invalid QQ Markdown image URI")
    return uri, image_id


async def delete_card(api, image_id: str) -> None:
    """Release a material after QQ has copied it into a sent message.

    Args:
        api: The current QQ bot's authenticated BotAPI.
        image_id: Material identifier returned by the complete operation.

    Raises:
        ValueError: The material identifier is invalid.
    """
    from botpy.http import Route

    if not re.fullmatch(r"[a-zA-Z0-9_-]+", image_id):
        raise ValueError("Invalid QQ material ID")
    await asyncio.wait_for(
        api._http.request(Route("DELETE", f"/v2/media-images/{image_id}/delete")),
        timeout=15,
    )
