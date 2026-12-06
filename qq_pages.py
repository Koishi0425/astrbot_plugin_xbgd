"""Deliver illustrated guide pages as passive replies on official QQ."""

import base64
from collections.abc import Sequence
from io import BytesIO

from PIL import Image as PillowImage

from astrbot.api import logger
from astrbot.api.message_components import Image

from . import qq_media


class QQPageDeliveryUnknown(RuntimeError):
    """QQ may have received the page despite a missing delivery confirmation."""


async def send_qq_page(
    api,
    png_or_text: bytes | str,
    *,
    group_id: str | None = None,
    user_id: str | None = None,
    msg_id: str | None = None,
    event_id: str | None = None,
    buttons: Sequence[dict] = (),
    command_links: Sequence[str] = (),
) -> bool:
    """Send a page in response to its originating QQ message or interaction.

    Args:
        api: The receiving bot's authenticated BotAPI.
        png_or_text: A rendered card or a plain-text reply.
        group_id: Group openid for a group reply.
        user_id: User openid for a C2C reply.
        msg_id: The inbound user message ID for an initial page.
        event_id: The interaction's outer event ID for a button-triggered page.
        buttons: Buttons displayed below the card.
        command_links: Inline navigation for accounts without custom keyboards.

    Returns:
        True on delivery, False when the caller can safely use another format.

    Raises:
        ValueError: If a recipient or a passive reply ID is ambiguous or missing.
        QQPageDeliveryUnknown: If a send has no definitive result. Do not resend.
    """
    from botpy.errors import (
        ForbiddenError,
        MethodNotAllowedError,
        NotFoundError,
        ServerError,
    )
    from botpy.http import Route

    if bool(group_id) == bool(user_id) or bool(msg_id) == bool(event_id):
        raise ValueError(
            "Exactly one QQ recipient and one passive reply ID are required"
        )
    send = api.post_group_message if group_id else api.post_c2c_message
    recipient = {"group_openid": group_id} if group_id else {"openid": user_id}
    reference = {"event_id": event_id} if event_id else {"msg_id": msg_id}
    seq = 10001

    async def post(**payload) -> bool:
        """Send one format to the same conversation and classify a rejected reply.

        Args:
            **payload: QQ message fields for the selected format.

        Returns:
            True on confirmation, False for an explicit API rejection.

        Raises:
            QQPageDeliveryUnknown: If QQ might already have delivered the message.
        """
        nonlocal seq
        try:
            result = await send(**recipient, **reference, msg_seq=seq, **payload)
        except (ForbiddenError, MethodNotAllowedError, NotFoundError):
            return False
        except ServerError as exc:
            # botpy maps both HTTP 400 and gateway timeouts to ServerError.
            reason = str(exc).lower()
            if any(
                phrase in reason
                for phrase in (
                    "不允许",
                    "无权限",
                    "权限不足",
                    "未开通",
                    "不支持",
                    "not allowed",
                    "permission denied",
                    "not enabled",
                    "not supported",
                    "invalid keyboard",
                )
            ):
                return False
            raise QQPageDeliveryUnknown("QQ could not confirm page delivery") from exc
        except Exception as exc:
            raise QQPageDeliveryUnknown("QQ could not confirm page delivery") from exc
        finally:
            seq += 1
        # botpy can return None on a timeout, including after an internal retry.
        if result is None:
            raise QQPageDeliveryUnknown("QQ returned no delivery confirmation")
        return True

    if isinstance(png_or_text, str):
        return await post(msg_type=0, content=png_or_text)

    material_id = None
    try:
        try:
            url, material_id = await qq_media.upload_card(api, png_or_text)
        except Exception as exc:
            logger.debug("QQ Markdown card upload unavailable: %s", type(exc).__name__)
            try:
                url = await Image.fromBytes(png_or_text).register_to_file_service()
            except Exception as exc:
                logger.debug("QQ card file service unavailable: %s", type(exc).__name__)
                url = None
        if url:
            with PillowImage.open(BytesIO(png_or_text)) as card:
                content = f"![图鉴 #{card.width}px #{card.height}px]({url})"
            if buttons:
                keyboard = {"content": {"rows": [{"buttons": list(buttons)}]}}
                if await post(
                    msg_type=2, markdown={"content": content}, keyboard=keyboard
                ):
                    return True
                if command_links:
                    content += "\n\n" + "　".join(command_links)
            if await post(msg_type=2, markdown={"content": content}):
                return True
    finally:
        if material_id:
            try:
                await qq_media.delete_card(api, material_id)
            except Exception as exc:
                logger.warning(
                    "Could not remove QQ card material %s: %s",
                    material_id,
                    type(exc).__name__,
                )

    # Initial queries can use the adapter's normal image reply. An interaction
    # needs its own event-bound media send because there is no incoming message.
    if not event_id:
        return False
    path = "/v2/groups/{group_openid}/files" if group_id else "/v2/users/{openid}/files"
    try:
        media = await api._http.request(
            Route("POST", path, **recipient),
            json={
                "file_type": 1,
                "file_data": base64.b64encode(png_or_text).decode("ascii"),
                "srv_send_msg": False,
            },
        )
    except Exception as exc:
        logger.debug("QQ native card upload unavailable: %s", type(exc).__name__)
        return False
    if not isinstance(media, dict) or not media.get("file_info"):
        return False
    return await post(msg_type=7, content=" ", media={"file_info": media["file_info"]})
