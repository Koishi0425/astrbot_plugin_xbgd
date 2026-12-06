"""QQ field guide for Petit Planet."""

import asyncio
import json
import re
from collections import OrderedDict
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from PIL import Image as PillowImage

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image
from astrbot.api.star import Context, Star

from .cards import render_card

ROOT = Path(__file__).resolve().parent
PREFIX = re.compile(r"^/?(?:杏鲍菇攻略|星布谷地攻略|xbgd?攻略)(?=\s|$)", re.IGNORECASE)
PAGE = re.compile(r"(?:^|\s)(?:第\s*)?([+-]?[0-9]+)\s*页?$")
PER_PAGE = 6
CATEGORIES = {
    "全部生物": ("", "生物 全部 全部生物 图鉴"),
    "水生生物": ("fish", "水生生物 水生 鱼 钓鱼 鱼类"),
    "陆地生物": ("land", "陆地生物 陆地 虫 虫子 昆虫"),
    "海岸生物": ("shore", "海岸生物 海岸 虾 蟹 海产"),
}
HELP = (
    "星布谷地 · 生物图鉴\n"
    "杏鲍菇攻略 生物　查看全部 269 种\n"
    "杏鲍菇攻略 钓鱼　查看水生生物（115 种）\n"
    "杏鲍菇攻略 虫子　查看陆地生物（84 种）\n"
    "杏鲍菇攻略 海产　查看海岸生物（70 种）\n"
    "杏鲍菇攻略 虹鳟　查看这只生物的收集条件\n"
    "杏鲍菇攻略 海产 2　查看第二页\n"
    "xbg攻略 上页 / xbg攻略 下页　翻动你刚查看的列表"
)


class FieldGuide(Star):
    """Look up collection records and send illustrated guide cards."""

    def __init__(self, context: Context):
        """Load the bundled catalogue.

        Args:
            context: The AstrBot context for this plugin.
        """
        super().__init__(context)
        self.records = json.loads((ROOT / "data/creatures.json").read_text("utf-8"))
        self.render_slots = asyncio.Semaphore(2)
        self.last_lists: OrderedDict[tuple[str, str], tuple[str, int, int]] = (
            OrderedDict()
        )

    @filter.regex(PREFIX)
    async def guide(self, event: AstrMessageEvent):
        """Handle a field guide query.

        Args:
            event: Incoming chat message containing the guide prefix.

        Yields:
            An illustrated result or a short usage message.
        """
        query = PREFIX.sub("", event.get_message_str().strip(), count=1).strip()
        if query in {"", "帮助", "菜单", "help"}:
            yield event.plain_result(HELP)
            return
        if query.split()[0] in {"菜谱", "食谱", "友邻", "亲密度", "友邻亲密度"}:
            yield event.plain_result(
                "这一栏还在整理中。发送「杏鲍菇攻略 生物」可以查看已收录的图鉴。"
            )
            return
        if len(query) > 100:
            yield event.plain_result(
                "请输入简短的生物名或分类，例如「杏鲍菇攻略 寄居蟹」。"
            )
            return
        reader = (event.unified_msg_origin, event.get_sender_id())
        if query in {"上一页", "下一页", "上页", "下页"}:
            previous = self.last_lists.get(reader)
            if previous is None:
                yield event.plain_result(
                    "先发送「xbg攻略 生物」或选择一个分类，再翻页。"
                )
                return
            last_query, last_page, last_total = previous
            target = last_page + (1 if query.startswith("下") else -1)
            if not 1 <= target <= last_total:
                yield event.plain_result(
                    f"当前是第 {last_page}/{last_total} 页，已经到头了。"
                )
                return
            query = f"{last_query} {target}"
        page = 1
        page_match = PAGE.search(query)
        if page_match:
            page = int(page_match[1])
            query = query[: page_match.start()].strip()

        tokens = query.split()
        scope = ""
        title = "全部生物"
        while tokens:
            category = next(
                (
                    (name, kind)
                    for name, (kind, words) in CATEGORIES.items()
                    if tokens[0] in words.split()
                ),
                None,
            )
            if not category or scope:
                break
            title, scope = category
            tokens.pop(0)
        term = " ".join(tokens)
        matches = [r for r in self.records if not scope or r["type"] == scope]
        detail = False
        if term:
            exact = [
                r
                for r in matches
                if term == r["name"] or term in r.get("alias", "").split("、")
            ]
            matches = exact or [
                r for r in matches if term in r["name"] or term in r.get("alias", "")
            ]
            if not matches:
                yield event.plain_result(
                    f"在{title}中没找到「{term}」。可以试试名称中的一两个字，或发送「杏鲍菇攻略 帮助」。"
                )
                return
            detail = len(matches) == 1
            title = (
                matches[0]["name"] if detail else (f"{title} {term}" if scope else term)
            )
        pages = (len(matches) + PER_PAGE - 1) // PER_PAGE
        if not 1 <= page <= pages:
            yield event.plain_result(
                f"「{title}」共有 {pages} 页，请输入 1 到 {pages} 的页码。"
            )
            return
        selected = matches[(page - 1) * PER_PAGE : page * PER_PAGE]
        try:
            async with self.render_slots:
                png = await asyncio.to_thread(
                    render_card, selected, title, page, pages, detail
                )
        except (OSError, ValueError):
            logger.exception("Failed to render the field guide card")
            lines = [f"{title} · 第 {page}/{pages} 页"]
            for item in selected:
                lines.append(
                    " · ".join(
                        [
                            item["name"],
                            item["rarity"],
                            item["region"],
                            item["habitat"],
                            "、".join(item["season"]),
                            item["time"],
                            item["weather"],
                        ]
                    )
                )
            yield event.plain_result("\n".join(lines))
            return
        image = Image.fromBytes(png)
        if detail:
            yield event.chain_result([image])
            return
        list_query = query or "生物"
        self.last_lists[reader] = (list_query, page, pages)
        self.last_lists.move_to_end(reader)
        if len(self.last_lists) > 512:
            self.last_lists.popitem(last=False)
        if pages < 2 or event.get_platform_name() not in {
            "qq_official",
            "qq_official_webhook",
        }:
            yield event.chain_result([image])
            return

        # Embed the rendered card in the same Markdown message as its keyboard.
        source = event.message_obj.raw_message
        group_id = getattr(source, "group_openid", None)
        user_id = getattr(getattr(source, "author", None), "user_openid", None)
        if not group_id and not user_id:
            yield event.chain_result([image])
            return
        buttons = []
        command_links = []
        for target, label in (
            (page - 1, "上一页"),
            (page, f"{page} / {pages}"),
            (page + 1, "下一页"),
        ):
            if 1 <= target <= pages:
                command = f"杏鲍菇攻略 {list_query} {target}"
                command_links.append(
                    f'<qqbot-cmd-input text="{quote(command, safe="")}" '
                    f'show="{quote(label, safe="")}" reference="false" />'
                )
                buttons.append(
                    {
                        "id": f"page_{target}",
                        "render_data": {
                            "label": label,
                            "visited_label": label,
                            "style": 1,
                        },
                        "action": {
                            "type": 2,
                            "permission": {"type": 2},
                            "data": command,
                            "enter": True,
                            "unsupport_tips": f"请发送：{command}",
                        },
                    }
                )
        from botpy.errors import ForbiddenError, ServerError

        from .qq_media import delete_card, upload_card

        api = event.bot.api
        material_id = None
        try:
            media_url, material_id = await upload_card(api, png)
        except Exception as exc:
            logger.debug(
                "QQ Markdown material upload unavailable: %s", type(exc).__name__
            )
            try:
                media_url = await image.register_to_file_service()
            except Exception:
                yield event.chain_result([image])
                return
        with PillowImage.open(BytesIO(png)) as card:
            content = f"![图鉴 #{card.width}px #{card.height}px]({media_url})"
        payload = {
            "msg_type": 2,
            "msg_id": event.message_obj.message_id,
            "msg_seq": 10001,
            "markdown": {"content": content},
            "keyboard": {"content": {"rows": [{"buttons": buttons}]}},
        }
        send = api.post_group_message if group_id else api.post_c2c_message
        recipient = {"group_openid": group_id} if group_id else {"openid": user_id}
        try:
            try:
                await send(**recipient, **payload)
            except (ForbiddenError, ServerError):
                # Accounts without custom keyboards can still use Markdown command links.
                payload.pop("keyboard")
                payload["msg_seq"] += 1
                payload["markdown"] = {
                    "content": content + "\n\n" + "　".join(command_links)
                }
                await send(**recipient, **payload)
        except Exception as exc:
            logger.debug("QQ interactive page unavailable: %s", type(exc).__name__)
            yield event.chain_result([image])
            return
        finally:
            if material_id:
                try:
                    await delete_card(api, material_id)
                except Exception as exc:
                    logger.warning(
                        "Could not remove QQ card material %s: %s",
                        material_id,
                        type(exc).__name__,
                    )
        event.stop_event()
