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
from .creature_filters import FILTER_HELP, apply_conditions
from .flower_cards import (
    ROUTES_PER_PAGE,
    flower_detail_pages,
    flower_route_section,
    render_flower_card,
)
from .flowers import find_flowers
from .recipe_cards import render_recipe_card

ROOT = Path(__file__).resolve().parent
PREFIX = re.compile(r"^/?(?:杏鲍菇攻略|星布谷地攻略|xbgd?攻略)(?=\s|$)", re.IGNORECASE)
PAGE = re.compile(r"(?:^|\s)(?:第\s*)?([+-]?[0-9]+)\s*页?$")
PER_PAGE = 6
RECIPE_COMMANDS = {"菜肴", "菜谱", "食谱", "料理"}
CATEGORIES = {
    "全部生物": ("", "生物 全部 全部生物 图鉴 筛选"),
    "水生生物": ("fish", "水生生物 水生 鱼 钓鱼 鱼类"),
    "陆地生物": ("land", "陆地生物 陆地 虫 虫子 昆虫"),
    "海岸生物": ("shore", "海岸生物 海岸 虾 蟹 海产"),
}
HELP = (
    "星布谷地图鉴手册\n"
    "杏鲍菇攻略 鲜花　查看花种目录\n"
    "杏鲍菇攻略 小丽花　查星海采集岛屿和培育图\n"
    "杏鲍菇攻略 黑绒百合　查这个花色从哪两株开始培育\n"
    "杏鲍菇攻略 菜谱　查看菜肴列表\n"
    "杏鲍菇攻略 鲜果叻沙海鲜　查看食材用量和食用效果\n"
    "杏鲍菇攻略 菜谱 食材 小麦　按食材找菜\n"
    "杏鲍菇攻略 生物　查看全部 269 种\n"
    "杏鲍菇攻略 筛选　查看生物筛选条件\n"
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
        self.conditions = {"秋": "season", "晴天": "weather"}
        for record in self.records:
            for field in ("region", "habitat", "season", "time", "weather", "rarity"):
                for value in record[field] if field == "season" else [record[field]]:
                    self.conditions[value.replace(" ", "").upper()] = field
        self.recipes = json.loads((ROOT / "data/recipes.json").read_text("utf-8"))
        catalogue = json.loads((ROOT / "data/flowers.json").read_text("utf-8"))
        locations = json.loads((ROOT / "data/flower_locations.json").read_text("utf-8"))
        species = {item["name"]: item for item in catalogue["species"]}
        self.flowers = [
            {
                **species[name],
                "locations": location["locations"],
                "flowers": [f for f in catalogue["flowers"] if f["species"] == name],
                "recipes": [r for r in catalogue["recipes"] if r["species"] == name],
            }
            for name, location in locations.items()
        ]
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
        if query in {"筛选", "生物筛选", "生物 筛选", "筛选帮助"}:
            yield event.plain_result(FILTER_HELP)
            return
        if query.split()[0] in {"友邻", "亲密度", "友邻亲密度"}:
            yield event.plain_result(
                "这一栏还在整理中。发送「杏鲍菇攻略 生物」可以查看已收录的图鉴。"
            )
            return
        if len(query) > 100:
            yield event.plain_result(
                "请输入简短的生物名、菜名、花名或分类，例如「杏鲍菇攻略 小丽花」。"
            )
            return
        reader = (event.unified_msg_origin, event.get_sender_id())
        if query in {"上一页", "下一页", "上页", "下页"}:
            previous = self.last_lists.get(reader)
            if previous is None:
                yield event.plain_result(
                    "先发送「xbg攻略 鲜花」「xbg攻略 生物」或「xbg攻略 菜谱」，再翻页。"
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

        try:
            flower_match = find_flowers(query, self.flowers)
        except ValueError as exc:
            yield event.plain_result(str(exc))
            return
        if flower_match:
            async for reply in self._flower_page(event, query, flower_match, page):
                yield reply
            return

        tokens = query.split()
        recipe_query = bool(tokens and tokens[0] in RECIPE_COMMANDS)
        if recipe_query:
            tokens.pop(0)
        else:
            recipe_query = any(r["name"] == query for r in self.recipes)
        title = "菜谱" if recipe_query else "全部生物"
        matches = self.recipes if recipe_query else self.records
        ingredient_query = recipe_query and tokens[:1] == ["食材"]
        if ingredient_query:
            tokens.pop(0)
            if not tokens:
                yield event.plain_result(
                    "食材后加上名称，例如「xbg攻略 菜谱 食材 小麦」。"
                )
                return
        scope = ""
        while tokens and not recipe_query and not scope:
            category = next(
                (
                    (name, kind)
                    for name, (kind, words) in CATEGORIES.items()
                    if tokens[0] in words.split()
                ),
                None,
            )
            if not category:
                break
            title, scope = category
            tokens.pop(0)
        if scope:
            matches = [r for r in matches if r["type"] == scope]

        conditions = []
        if not recipe_query:
            if tokens[:1] == ["筛选"]:
                tokens.pop(0)
            matches, tokens, conditions = apply_conditions(
                matches, tokens, self.conditions
            )
            if conditions:
                title += " " + " ".join(conditions)
                if not matches:
                    yield event.plain_result(
                        f"没有符合「{title}」的生物，可以减少一个条件再试。"
                    )
                    return
        term = " ".join(tokens)
        detail = bool(conditions) and len(matches) == 1
        if term:
            if ingredient_query:
                matches = [
                    r
                    for r in matches
                    if term in r.get("ingredientOptions", ())
                    or any(term in slot for slot in r["ingredients"])
                ]
            else:
                exact = [
                    r
                    for r in matches
                    if term == r["name"] or term in r.get("alias", "").split("、")
                ]
                matches = exact or [
                    r
                    for r in matches
                    if term in r["name"]
                    or term in r.get("alias", "")
                    or (recipe_query and term == r.get("utensil"))
                ]
            if not matches:
                yield event.plain_result(
                    f"在{title}中没找到「{term}」。发送「xbg攻略 帮助」可以查看用法。"
                )
                return
            detail = len(matches) == 1
            if detail:
                title = matches[0]["name"]
            elif ingredient_query:
                title = f"食材 · {term}"
            else:
                title = f"{title} {term}" if scope or conditions else term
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
                    render_recipe_card if recipe_query else render_card,
                    selected,
                    title,
                    page,
                    pages,
                    detail,
                )
        except (OSError, ValueError):
            logger.exception("Failed to render the field guide card")
            lines = [f"{title} · 第 {page}/{pages} 页"]
            for item in selected:
                if recipe_query:
                    ingredients = "、".join(item["ingredients"]) or "用量待核实"
                    lines.append(
                        f"{item['name']} · {ingredients} · {item['effect'] or '食用效果待核实'}"
                    )
                    continue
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
        async for reply in self._send_card(
            event, png, None if detail else query or "生物", page, pages
        ):
            yield reply

    async def _flower_page(
        self,
        event: AstrMessageEvent,
        query: str,
        flower_match: tuple[list[dict], str, str],
        page: int,
    ):
        """Render a flower catalogue or a page of a cultivar's breeding chart.

        Args:
            event: Incoming guide event.
            query: Original command without the guide prefix or page number.
            flower_match: Matching species, title and optional cultivar name.
            page: Requested one-based page.

        Yields:
            Guide page or an explanation for an invalid page number.
        """
        matches, title, cultivar = flower_match
        detail = len(matches) == 1
        pages = (
            flower_detail_pages(matches[0], cultivar)
            if detail
            else (len(matches) + PER_PAGE - 1) // PER_PAGE
        )
        if not 1 <= page <= pages:
            yield event.plain_result(
                f"「{title}」共有 {pages} 页，请输入 1 到 {pages} 的页码。"
            )
            return
        entries = (
            matches if detail else matches[(page - 1) * PER_PAGE : page * PER_PAGE]
        )
        try:
            async with self.render_slots:
                card = await asyncio.to_thread(
                    render_flower_card,
                    entries,
                    title,
                    page,
                    pages,
                    detail,
                    cultivar,
                )
        except (OSError, ValueError):
            logger.exception("Failed to render the flower guide card")
            lines = [f"{title} · 第 {page}/{pages} 页"]
            for item in entries:
                lines.append(f"{item['name']} · {item['origin']}")
                if not detail:
                    continue
                if item["locations"]:
                    lines.append("花种采集地点")
                    for loc in item["locations"]:
                        note = (
                            f"（{loc['color']}{item['name']}）" if loc["color"] else ""
                        )
                        lines.append(f"{loc['region']} · {loc['island']}{note}")
                else:
                    lines.append("基础花色可在初始地区野外采集。")
                section, routes = flower_route_section(item, cultivar)
                if cultivar and not any(
                    r["result"] == cultivar for r in item["recipes"]
                ):
                    lines.append(f"{cultivar}为基础花色。")
                lines.append(section)
                for route in routes[
                    (page - 1) * ROUTES_PER_PAGE : page * ROUTES_PER_PAGE
                ]:
                    first, second = route["parent1"], route["parent2"]
                    method = "自交" if first == second else "杂交"
                    lines.append(f"{method}　{first} × {second} → {route['result']}")
            card = "\n".join(lines)
        async for reply in self._send_card(event, card, query, page, pages):
            yield reply

    async def _send_card(
        self,
        event: AstrMessageEvent,
        png: bytes | str,
        list_query: str | None,
        page: int,
        pages: int,
    ):
        """Deliver a guide page and retain its navigation context.

        Args:
            event: Incoming event to reply to.
            png: Rendered PNG bytes or fallback text.
            list_query: Command to use for navigation, or None for a standalone reply.
            page: Current one-based page.
            pages: Number of pages in the result.

        Yields:
            An AstrBot result when the official QQ API does not deliver the page directly.
        """
        if list_query is not None:
            reader = (event.unified_msg_origin, event.get_sender_id())
            self.last_lists[reader] = (list_query, page, pages)
            self.last_lists.move_to_end(reader)
            if len(self.last_lists) > 512:
                self.last_lists.popitem(last=False)
        if isinstance(png, str):
            yield event.plain_result(png)
            return
        image = Image.fromBytes(png)
        if (
            list_query is None
            or pages < 2
            or event.get_platform_name()
            not in {
                "qq_official",
                "qq_official_webhook",
            }
        ):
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
