"""Decode portable snapshots from the website's specimen collection."""

import base64
import hashlib
import json
import re
import zlib
from pathlib import Path

# Positions are part of the public format, independent of catalogue display order.
V1_IDS = tuple(
    json.loads((Path(__file__).parent / "data" / "progress-v1.json").read_text("utf-8"))
)


def decode_progress(code: str) -> frozenset[str]:
    """Validate a version-one snapshot and return the collected catalogue IDs.

    Args:
        code: The XBG1-prefixed code copied from the website.

    Returns:
        Collected creature IDs, including an empty set for an empty snapshot.

    Raises:
        ValueError: If the version, encoding, checksum or reserved bits are invalid.
    """
    code = code.strip()
    if not code.startswith("XBG1-"):
        raise ValueError("暂不支持这个口令版本，请从网页的收集进度处重新导出。")
    body = code[5:]
    if not re.fullmatch(r"[A-Za-z0-9_-]{51}", body):
        raise ValueError("口令格式不完整，请复制网页导出的整条指令。")
    raw = base64.urlsafe_b64decode(body + "=")
    bitmap, checksum = raw[:-4], raw[-4:]
    if (
        base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != body
        or bitmap[-1] & 0b11100000
        or checksum != zlib.crc32(bitmap).to_bytes(4, "big")
    ):
        raise ValueError("收集口令校验失败，请重新复制网页上的口令。")
    return frozenset(
        creature_id
        for index, creature_id in enumerate(V1_IDS)
        if bitmap[index // 8] & (1 << (index % 8))
    )


def progress_key(platform_id: str, sender_id: str) -> str:
    """Build a persistent plugin KV key for the verified event sender.

    Args:
        platform_id: AstrBot's configured platform instance ID.
        sender_id: Sender ID supplied by the adapter or signed QQ interaction.

    Returns:
        A stable key scoped to this platform instance and sender.

    Raises:
        ValueError: If the adapter has not identified the platform or sender.
    """
    if not platform_id or not sender_id:
        raise ValueError("未能识别当前用户，请使用自己的 QQ 账号重新发送。")
    identity = json.dumps([platform_id, sender_id], separators=(",", ":")).encode(
        "utf-8"
    )
    return "collection:" + hashlib.sha256(identity).hexdigest()
