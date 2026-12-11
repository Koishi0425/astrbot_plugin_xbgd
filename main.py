"""QQ field guide for Petit Planet."""

import asyncio
import json
import re
import secrets
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from urllib.parse import quote

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image
from astrbot.api.star import Context, Star, StarTools

from .cards import render_card
from .creature_filters import FILTER_HELP, apply_conditions
from .flower_cards import (
    ROUTES_PER_PAGE,
    flower_detail_pages,
    flower_route_section,
    render_flower_card,
)
from .flowers import FlowerNotFound, find_flowers
from .name_search import suggest_names
from .neighbor_assets import neighbor_gift_icon, neighbor_portrait
from .neighbor_cards import render_neighbor_card
from .progress import decode_progress, progress_key
from .qq_callbacks import QQCallbacks
from .qq_pages import QQPageDeliveryUnknown, send_qq_page
from .recipe_cards import render_recipe_card

ROOT = Path(__file__).resolve().parent
PREFIX = re.compile(r"^/?(?:杏鲍菇攻略|星布谷地攻略|xbgd?攻略)(?=\s|$)", re.IGNORECASE)
GUIDE_OR_CODE = re.compile(
    PREFIX.pattern + r"|^/?(?:XBG1-[A-Za-z0-9_-]{51}|XBG2-[A-Za-z0-9_-]{59})$",
    re.IGNORECASE,
)
PAGE = re.compile(r"(?:^|\s)(?:第\s*)?([+-]?[0-9]+)\s*页?$")
PER_PAGE = 6
RECOMMEND_COMMANDS = {"当前推荐", "收集推荐", "推荐"}
RECIPE_COMMANDS = {"菜肴", "菜谱", "食谱", "料理"}
CATEGORIES = {
    "全部生物": ("", "生物 全部 全部生物 图鉴 筛选"),
    "水生生物": ("fish", "水生生物 水生 鱼 钓鱼 鱼类"),
    "陆地生物": ("land", "陆地生物 陆地 虫 虫子 昆虫"),
    "海岸生物": ("shore", "海岸生物 海岸 虾 蟹 海产"),
}
HELP = (
    "星布谷地图鉴手册\n"
    "xbg攻略 沐雪季　查看禾夏 H84 区的生物、采花地点与相关菜谱\n"
    "名字打错时会提示相近条目，发送 xbg攻略 选1 打开第一项\n"
    "xbg攻略 友邻　查看友邻名册，可加星系名筛选\n"
    "xbg攻略 云果　查看送礼偏好与亲密度解锁能力\n"
    "xbg攻略 送礼 苹果　查哪些友邻对这份礼物有偏好\n"
    "xbg攻略 导入进度 口令　从 xbgd.glmg.moe 的收集进度复制整条指令\n"
    "xbg攻略 我的进度　查看三类生物的收集数量\n"
    "xbg攻略 当前推荐 鱼　按当前昼夜找还没收集的鱼，可加季节和天气\n"
    "杏鲍菇攻略 鲜花　查看花种目录\n"
    "杏鲍菇攻略 小丽花　查星海采集岛屿和培育图\n"
    "杏鲍菇攻略 黑绒百合　查这个花色从哪两株开始培育\n"
    "杏鲍菇攻略 菜谱　查看菜肴列表\n"
    "杏鲍菇攻略 鲜果叻沙海鲜　查看食材用量和食用效果\n"
    "杏鲍菇攻略 菜谱 食材 小麦　按食材找菜\n"
    "杏鲍菇攻略 生物　查看全部 {total} 种\n"
    "杏鲍菇攻略 筛选　查看生物筛选条件\n"
    "杏鲍菇攻略 钓鱼　查看水生生物（{fish} 种）\n"
    "杏鲍菇攻略 虫子　查看陆地生物（{land} 种）\n"
    "杏鲍菇攻略 海产　查看海岸生物（{shore} 种）\n"
    "杏鲍菇攻略 虹鳟　查看这只生物的收集条件\n"
    "杏鲍菇攻略 海产 2　查看第二页\n"
    "xbg攻略 上页 / xbg攻略 下页　翻动你刚查看的列表"
)


@dataclass
class GuidePages:
    """A fixed query result shared by typed commands and QQ buttons."""

    query: str
    title: str
    records: list[dict]
    pages: int
    detail: bool
    renderer: Callable[..., bytes]
    cultivar: str | None = None
    show_progress: bool = False

    def entries_for(self, page: int) -> list[dict]:
        """Select the records displayed on one page.

        Args:
            page: Validated one-based page.

        Returns:
            All detail records or the visible catalogue slice.
        """
        if self.detail:
            return self.records
        return self.records[(page - 1) * PER_PAGE : page * PER_PAGE]

    def render(
        self,
        page: int,
        collected: frozenset[str] | None = None,
        *,
        portraits: dict[str, Path] | None = None,
        gifts: dict[str, Path] | None = None,
    ) -> bytes:
        """Render one page from the original query result.

        Args:
            page: Validated one-based page.
            collected: Optional snapshot belonging to the reader of this page.
            portraits: Available local portraits keyed by neighbor name.
            gifts: Available item icons keyed by the exact gift name.

        Returns:
            A PNG ready to send to QQ.
        """
        entries = self.entries_for(page)
        args = (entries, self.title, page, self.pages, self.detail)
        if portraits is not None:
            return self.renderer(*args, portraits=portraits, gifts=gifts)
        if self.cultivar is not None:
            return self.renderer(*args, self.cultivar)
        if self.show_progress and collected is not None:
            return self.renderer(*args, collected=collected)
        return self.renderer(*args)


@dataclass
class QQBook:
    """Associate callback pages with the bot and chat that received the card."""

    client: object
    group_id: str | None
    user_id: str | None
    origin: str
    isolated: bool
    guide: GuidePages
    platform_id: str


class FieldGuide(Star):
    """Look up collection records and send illustrated guide cards."""

    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        """Load the bundled catalogue.

        Args:
            context: The AstrBot context for this plugin.
            config: Optional plugin configuration from the dashboard.
        """
        super().__init__(context)
        self.records = json.loads((ROOT / "data/creatures.json").read_text("utf-8"))
        self.conditions = {
            "秋": "season",
            "晴天": "weather",
            "沐雪季": "event",
            "常驻": "event",
        }
        for record in self.records:
            for island in record.get("islands", []):
                self.conditions[island] = "islands"
            for field in ("region", "habitat", "season", "time", "weather", "rarity"):
                for value in record[field] if field == "season" else [record[field]]:
                    self.conditions[value.replace(" ", "").upper()] = field
        self.recipes = json.loads((ROOT / "data/recipes.json").read_text("utf-8"))
        self.neighbors = json.loads((ROOT / "data/neighbors.json").read_text("utf-8"))[
            "neighbors"
        ]
        self.neighbor_gifts = json.loads(
            (ROOT / "data/neighbor-gifts.json").read_text("utf-8")
        )
        self.neighbor_asset_base_url = (config or {}).get("neighbor_asset_base_url", "")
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
        self.flower_names = [(s["name"], f"鲜花 {s['name']}") for s in self.flowers]
        self.cultivar_names = [
            (f["name"], f"花色 {f['name']}") for s in self.flowers for f in s["flowers"]
        ]
        self.neighbor_names = [(n["name"], f"友邻 {n['name']}") for n in self.neighbors]
        self.catalog_names = (
            [
                (spelling, f"{section} {item['name']}")
                for section, records in (("生物", self.records), ("菜谱", self.recipes))
                for item in records
                for spelling in (item["name"], *item.get("alias", "").split("、"))
                if spelling
            ]
            + self.flower_names
            + self.cultivar_names
            + self.neighbor_names
        )
        self.pending_searches: OrderedDict[tuple[str, str], tuple[float, list[str]]] = (
            OrderedDict()
        )
        self.render_slots = asyncio.Semaphore(2)
        self.last_lists: OrderedDict[tuple[str, str], tuple[str, int, int]] = (
            OrderedDict()
        )
        self.qq_books: OrderedDict[str, QQBook] = OrderedDict()
        self.qq_clicks: OrderedDict[tuple[int, str], None] = OrderedDict()
        self.qq_callbacks = QQCallbacks(self._on_page_click)

    @filter.on_platform_loaded()
    async def on_platform_ready(self):
        """Register the click handler on newly loaded official QQ clients."""
        self.qq_callbacks.sync(self.context.platform_manager.platform_insts)

    async def initialize(self):
        """Attach to already running clients when the plugin is hot-loaded."""
        await self.on_platform_ready()

    async def terminate(self):
        """Remove listeners and release cached queries when unloading."""
        self.qq_callbacks.close()
        self.qq_books.clear()
        self.qq_clicks.clear()
        self.pending_searches.clear()

    def _search_feedback(
        self,
        event: AstrMessageEvent,
        term: str,
        candidates: Iterable[tuple[str, str]],
        miss: str,
    ) -> str:
        """Offer commands the reader can open by number after a failed lookup.

        Args:
            event: Message identifying the current chat and reader.
            term: Unmatched name without the search filters.
            candidates: Searchable spellings and their executable guide commands.
            miss: Existing guidance when the catalogue has no plausible match.

        Returns:
            The numbered suggestions or the original guidance.
        """
        choices = suggest_names(term, candidates)
        if not choices:
            return miss
        reader = (event.unified_msg_origin, event.get_sender_id())
        self.pending_searches[reader] = (monotonic() + 300, choices)
        self.pending_searches.move_to_end(reader)
        if len(self.pending_searches) > 512:
            self.pending_searches.popitem(last=False)
        lines = [f"没找到「{term}」。你想查的是哪一项？"]
        lines.extend(f"{i}. xbg攻略 {command}" for i, command in enumerate(choices, 1))
        lines.append("5 分钟内发送「xbg攻略 选1」即可打开第一项。")
        return "\n".join(lines)

    async def _collection(self, platform_id: str, sender: str) -> frozenset[str] | None:
        """Read the latest snapshot for a message sender or button clicker.

        Args:
            platform_id: AstrBot platform instance ID.
            sender: User identifier supplied by that platform.

        Returns:
            Collected creature IDs, or None if this user has never imported.
        """
        stored = await self.get_kv_data(progress_key(platform_id, sender), None)
        return None if stored is None else frozenset(stored)

    @filter.regex(GUIDE_OR_CODE)
    async def guide(self, event: AstrMessageEvent):
        """Handle a field guide query.

        Args:
            event: Incoming chat message containing the guide prefix.

        Yields:
            An illustrated result or a short usage message.
        """
        query = PREFIX.sub("", event.get_message_str().strip(), count=1).strip()
        reader = (event.unified_msg_origin, event.get_sender_id())
        selection = re.fullmatch(r"选(?:择)?\s*([0-9]{1,3})", query)
        if selection:
            pending = self.pending_searches.get(reader)
            if pending is None or monotonic() >= pending[0]:
                self.pending_searches.pop(reader, None)
                yield event.plain_result(
                    "当前没有可选的搜索结果，请重新发送要查的名字。"
                )
                return
            index = int(selection[1])
            if not 1 <= index <= len(pending[1]):
                yield event.plain_result(f"请输入 1 到 {len(pending[1])} 的候选编号。")
                return
            query = pending[1][index - 1]
        self.pending_searches.pop(reader, None)
        if query in {"", "帮助", "菜单", "help"}:
            yield event.plain_result(
                HELP.format(
                    total=len(self.records),
                    **{
                        kind: sum(r["type"] == kind for r in self.records)
                        for kind in ("fish", "land", "shore")
                    },
                )
            )
            return
        if query in {"筛选", "生物筛选", "生物 筛选", "筛选帮助"}:
            yield event.plain_result(FILTER_HELP)
            return
        command, *arguments = query.split(maxsplit=1)
        is_code = query.removeprefix("/").startswith(("XBG1-", "XBG2-"))
        if command in {"导入进度", "同步进度", "我的进度", "收集进度"} or is_code:
            importing = is_code or command in {"导入进度", "同步进度"}
            if importing and not (is_code or arguments):
                yield event.plain_result(
                    "打开 https://xbgd.glmg.moe/，在收集进度中导出口令，把完整指令发给我。再次导入会覆盖你上次的进度。"
                )
                return
            try:
                if importing:
                    collected = decode_progress(
                        query.removeprefix("/") if is_code else arguments[0]
                    )
                    key = progress_key(event.get_platform_id(), event.get_sender_id())
                    await self.put_kv_data(key, sorted(collected))
                else:
                    collected = await self._collection(
                        event.get_platform_id(), event.get_sender_id()
                    )
            except ValueError as exc:
                yield event.plain_result(str(exc))
                return
            except Exception:
                logger.exception("Could not save or read a collection snapshot")
                yield event.plain_result("暂时无法保存或读取收集进度，请稍后重试。")
                return
            if collected is None:
                yield event.plain_result(
                    "你还没有导入进度。打开 https://xbgd.glmg.moe/，从收集进度导出口令并发给我。"
                )
                return
            counts = []
            for kind, label in (("fish", "水生"), ("land", "陆地"), ("shore", "海岸")):
                group = [r for r in self.records if r["type"] == kind]
                counts.append(
                    f"{label} {sum(r['id'] in collected for r in group)}/{len(group)}"
                )
            status = "已同步你的收集进度" if importing else "你的收集进度"
            yield event.plain_result(
                f"{status} · {len(collected)}/{len(self.records)}\n"
                + "　".join(counts)
                + "\n发送「xbg攻略 当前推荐」查看此刻可补收的生物。"
            )
            return
        if len(query) > 100:
            yield event.plain_result(
                "请输入简短的生物名、菜名、花名、友邻名或分类，例如「杏鲍菇攻略 云果」。"
            )
            return
        if query in {"上一页", "下一页", "上页", "下页"}:
            previous = self.last_lists.get(reader)
            if previous is None:
                yield event.plain_result(
                    "先发送「xbg攻略 友邻」「xbg攻略 鲜花」「xbg攻略 生物」或「xbg攻略 菜谱」，再翻页。"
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

        words = query.split(maxsplit=1)
        topic = words[0] if words else ""
        if topic == "沐雪季":
            if len(words) == 1:
                yield event.plain_result(
                    "沐雪季 · 禾夏 H84 区\n"
                    "xbg攻略 生物 沐雪季　查 48 种生物（水生 24、陆地 12、海岸 12），可加星屿名\n"
                    "xbg攻略 鲜花 沐雪季　查各岛可采的花和花色，再发花名查培育图\n"
                    "xbg攻略 菜谱 沐雪季　查暖冬沐雪套组和三位友邻的料理\n"
                    "xbg攻略 友邻 沐雪季　查鹤玉、绵朵莉和热贝尔的送礼偏好\n"
                    "xbg攻略 当前推荐 鱼 沐雪季　按你的进度找可补收的鱼"
                )
                return
            section, *extra = words[1].split()
            if (
                section in RECOMMEND_COMMANDS
                or section in CATEGORIES["全部生物"][1].split()
            ):
                query = " ".join([section, *extra, "沐雪季"])
            else:
                query = " ".join([section, "沐雪季", *extra])
            words = query.split(maxsplit=1)
            topic = section
        if topic in {"友邻", "友邻攻略", "友邻图鉴", "亲密度", "友邻亲密度", "送礼"}:
            term = words[1] if len(words) > 1 else ""
        elif any(query == n["name"] for n in self.neighbors):
            term = query
        else:
            term = None
        if term is not None:
            async for reply in self._neighbor_page(event, query, topic, term, page):
                yield reply
            return

        try:
            flower_match = find_flowers(query, self.flowers)
        except FlowerNotFound as exc:
            options = (
                self.cultivar_names
                if exc.cultivar_only
                else self.flower_names + self.cultivar_names
            )
            yield event.plain_result(
                self._search_feedback(event, exc.term, options, str(exc))
            )
            return
        except ValueError as exc:
            yield event.plain_result(str(exc))
            return
        if flower_match:
            async for reply in self._flower_page(event, query, flower_match, page):
                yield reply
            return

        tokens = query.split()
        recommend = bool(tokens and tokens[0] in RECOMMEND_COMMANDS)
        if recommend:
            tokens.pop(0)
        recipe_query = not recommend and bool(tokens and tokens[0] in RECIPE_COMMANDS)
        if recipe_query:
            tokens.pop(0)
        else:
            recipe_query = not recommend and any(
                r["name"] == query for r in self.recipes
            )
        title = "菜谱" if recipe_query else "全部生物"
        matches = self.recipes if recipe_query else self.records
        if (
            recipe_query
            and tokens
            and tokens[0] in {"沐雪季", "暖冬沐雪", "沐雪季友邻"}
        ):
            group = tokens.pop(0)
            matches = [
                r
                for r in matches
                if r.get("seasonGroup")
                and (group == "沐雪季" or r["seasonGroup"] == group)
            ]
            title += " " + group
        ingredient_query = recipe_query and tokens[:1] == ["食材"]
        if ingredient_query:
            tokens.pop(0)
            if not tokens:
                yield event.plain_result(
                    "食材后加上名称，例如「xbg攻略 菜谱 食材 小麦」。"
                )
                return
        scope = ""
        scoped_creatures = False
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
            scoped_creatures = True
            title, scope = category
            tokens.pop(0)
        if scope:
            matches = [r for r in matches if r["type"] == scope]

        conditions = []
        collected = None
        if not recipe_query:
            try:
                collected = await self._collection(
                    event.get_platform_id(), event.get_sender_id()
                )
            except Exception:
                logger.exception("Could not read collection marks for a creature card")
                if recommend:
                    yield event.plain_result(
                        "暂时无法读取你的收集进度，请稍后再查推荐。"
                    )
                    return
            if recommend and collected is None:
                yield event.plain_result(
                    "先在 https://xbgd.glmg.moe/ 导出收集口令并发给我，我会按你的未收集清单推荐。"
                )
                return
            if tokens[:1] == ["筛选"]:
                tokens.pop(0)
            matches, tokens, conditions = apply_conditions(
                matches,
                tokens,
                self.conditions,
                defaults={"season": "全年", "weather": "任意天气"}
                if recommend
                else None,
            )
            if conditions:
                title += " " + " ".join(conditions)
                if not matches and not recommend:
                    yield event.plain_result(
                        f"没有符合「{title}」的生物，可以减少一个条件再试。"
                    )
                    return
        if recommend:
            if tokens:
                yield event.plain_result(
                    "推荐支持生物类别和图鉴筛选条件，例如「xbg攻略 当前推荐 鱼 冬 雨天」。"
                )
                return
            hour = datetime.now(timezone(timedelta(hours=8))).hour
            period = "白天" if 6 <= hour < 18 else "夜晚"
            matches = [
                r
                for r in matches
                if r["id"] not in collected and r["time"] in {period, "全天"}
            ]
            if not matches:
                yield event.plain_result(
                    f"北京时间现在是{period}，在这些条件下没有可补收的生物。未指定季节或天气时，只推荐相应条件不限的生物。"
                )
                return
            matches.sort(key=lambda r: r["time"] != period)
            matches = matches[:PER_PAGE]
            title = f"{period}推荐 · {title}"
        term = " ".join(tokens)
        detail = not recommend and bool(conditions) and len(matches) == 1
        if term:
            scoped_records = matches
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
                miss = (
                    f"在{title}中没找到「{term}」。发送「xbg攻略 帮助」可以查看用法。"
                )
                if ingredient_query:
                    names = {
                        label
                        for r in scoped_records
                        for label in r.get("ingredientOptions", ())
                    }
                    names.update(
                        slot.split("×", 1)[0].strip()
                        for r in scoped_records
                        for slot in r["ingredients"]
                    )
                    candidates = [(n, f"{title} 食材 {n}") for n in sorted(names) if n]
                elif recipe_query or scoped_creatures or conditions:
                    candidates = [
                        (spelling, f"{title} {r['name']}")
                        for r in scoped_records
                        for spelling in (r["name"], *r.get("alias", "").split("、"))
                        if spelling
                    ]
                else:
                    candidates = self.catalog_names
                    miss = f"图鉴中没找到「{term}」。可以缩短名称，或发送「xbg攻略 帮助」查看分类。"
                yield event.plain_result(
                    self._search_feedback(event, term, candidates, miss)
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
        book = GuidePages(
            query or "生物",
            title,
            matches,
            pages,
            detail,
            render_recipe_card if recipe_query else render_card,
            show_progress=not recipe_query,
        )
        try:
            png = await self._render_page(book, page, collected)
        except (OSError, ValueError):
            logger.exception("Failed to render the field guide card")
            lines = [f"{title} · 第 {page}/{pages} 页"]
            for item in selected:
                if recipe_query:
                    ingredients = "、".join(item["ingredients"]) or "用量待核实"
                    lines.append(
                        f"{item['name']} · {ingredients} · {item['effect'] or '食用效果待核实'}"
                    )
                    if item.get("unlock"):
                        lines.append("获取方式 · " + item["unlock"])
                    continue
                lines.append(
                    " · ".join(
                        [
                            item["name"]
                            if collected is None
                            else f"{item['name']}（{'已收集' if item['id'] in collected else '未收集'}）",
                            item["rarity"],
                            item["region"],
                            item["habitat"],
                            "、".join(item["season"]),
                            item["time"],
                            item["weather"],
                            *item.get("islands", []),
                        ]
                    )
                )
            yield event.plain_result("\n".join(lines))
            return
        async for reply in self._send_card(event, png, None if detail else book, page):
            yield reply

    async def _render_page(
        self, book: GuidePages, page: int, collected: frozenset[str] | None = None
    ) -> bytes:
        """Prepare artwork for the visible guide page and render it.

        Args:
            book: Query shared by typed commands and QQ paging buttons.
            page: Validated one-based page.
            collected: Optional reader-specific collection snapshot.

        Returns:
            Encoded guide image.
        """
        portraits = None
        gifts = {}
        if book.renderer is render_neighbor_card:
            portraits = {}
            entries = book.entries_for(page)
            remote_gifts = {}
            if book.detail:
                for name in entries[0]["likes"]:
                    icon = self.neighbor_gifts.get(name)
                    if icon and icon.get("art"):
                        gifts[name] = ROOT / "assets" / icon["art"]
                    elif icon:
                        remote_gifts[name] = icon["source"]
            try:
                cache = StarTools.get_data_dir("astrbot_plugin_xbgd") / "neighbors"
                paths, gift_paths = await asyncio.gather(
                    asyncio.gather(
                        *(
                            neighbor_portrait(
                                item, cache, base_url=self.neighbor_asset_base_url
                            )
                            for item in entries
                        )
                    ),
                    asyncio.gather(
                        *(
                            neighbor_gift_icon(
                                url, cache, base_url=self.neighbor_asset_base_url
                            )
                            for url in remote_gifts.values()
                        )
                    ),
                )
                portraits = {
                    item["name"]: path for item, path in zip(entries, paths) if path
                }
                gifts.update(
                    (name, path) for name, path in zip(remote_gifts, gift_paths) if path
                )
            except (RuntimeError, OSError):
                logger.warning("Neighbor artwork cache unavailable")
        async with self.render_slots:
            return await asyncio.to_thread(
                book.render, page, collected, portraits=portraits, gifts=gifts
            )

    async def _neighbor_page(
        self, event: AstrMessageEvent, query: str, topic: str, term: str, page: int
    ):
        """Look up neighbors by name, home system or gift preference.

        Args:
            event: Incoming guide event.
            query: Original query without the guide prefix or page number.
            topic: Leading command or exact neighbor name.
            term: Optional name, home system or gift following the topic.
            page: Requested one-based page.

        Yields:
            A guide card, gift lookup, or actionable usage message.
        """
        tiers = (("喜爱", "likes"), ("好感", "goodwill"), ("反感", "dislikes"))
        if topic == "送礼" or term.split()[:1] == ["送礼"]:
            gift = term if topic == "送礼" else term[len("送礼") :].strip()
            if not gift:
                yield event.plain_result(
                    "在送礼后加上物品或偏好名称，例如「xbg攻略 送礼 苹果」或「xbg攻略 送礼 绿色」。"
                )
                return
            lines = []
            for label, key in tiers:
                names = [n["name"] for n in self.neighbors if gift in n[key]]
                if names:
                    lines.append(label + "　" + "、".join(names))
            if lines:
                yield event.plain_result(f"送礼偏好 · {gift}\n" + "\n".join(lines))
            else:
                names = sorted(
                    {v for n in self.neighbors for _, key in tiers for v in n[key]}
                )
                yield event.plain_result(
                    self._search_feedback(
                        event,
                        gift,
                        ((n, f"送礼 {n}") for n in names),
                        f"已收录的友邻偏好中没有「{gift}」，可以查具体友邻的完整喜好。",
                    )
                )
            return
        matches = [
            n
            for n in self.neighbors
            if not term or term in n["name"] or term in (n["origin"], n.get("event"))
        ]
        if not matches:
            yield event.plain_result(
                self._search_feedback(
                    event,
                    term,
                    self.neighbor_names,
                    f"友邻名册中没找到「{term}」。发送「xbg攻略 友邻」查看名单。",
                )
            )
            return
        detail = len(matches) == 1
        title = (
            matches[0]["name"] if detail else (f"{term}友邻" if term else "友邻名册")
        )
        pages = (len(matches) + PER_PAGE - 1) // PER_PAGE
        if not 1 <= page <= pages:
            yield event.plain_result(
                f"「{title}」共有 {pages} 页，请输入 1 到 {pages} 的页码。"
            )
            return
        book = GuidePages(query, title, matches, pages, detail, render_neighbor_card)
        try:
            card = await self._render_page(book, page)
        except (OSError, ValueError):
            logger.exception("Failed to render a neighbor guide card")
            lines = [f"{title} · 第 {page}/{pages} 页"]
            for n in book.entries_for(page):
                lines.append(
                    f"{n['name']} · {n['origin']} · {n['job']} · {n['birthday']}"
                )
                if detail:
                    lines.extend(
                        label + "　" + "、".join(n[key]) for label, key in tiers
                    )
                    lines.extend(
                        f"亲密度 {a['level']} 级 · {a['name']}　{a['effect']}"
                        for a in n["abilities"]
                    )
                    if not n["abilities"]:
                        lines.append("亲密度解锁能力待确认")
            card = "\n".join(lines)
        async for reply in self._send_card(event, card, None if detail else book, page):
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
        book = GuidePages(
            query, title, matches, pages, detail, render_flower_card, cultivar
        )
        try:
            card = await self._render_page(book, page)
        except (OSError, ValueError):
            logger.exception("Failed to render the flower guide card")
            lines = [f"{title} · 第 {page}/{pages} 页"]
            for item in entries:
                lines.append(f"{item['name']} · {item['origin']}")
                if not detail:
                    continue
                if item.get("harvestNote"):
                    lines.append(item["harvestNote"])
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
        async for reply in self._send_card(event, card, book, page):
            yield reply

    @staticmethod
    def _page_controls(book: GuidePages, page: int, token: str | None):
        """Build QQ keyboard buttons and their text-only equivalents.

        Args:
            book: Query whose pages the buttons address.
            page: Page currently displayed.
            token: Identifier for a callback-enabled card, or None for command buttons.

        Returns:
            Button objects and Markdown links for clients without custom keyboards.
        """
        buttons = []
        links = []
        for target, label in (
            (page - 1, "上一页"),
            (page, f"{page} / {book.pages}"),
            (page + 1, "下一页"),
        ):
            if not 1 <= target <= book.pages:
                continue
            command = f"杏鲍菇攻略 {book.query} {target}"
            links.append(
                f'<qqbot-cmd-input text="{quote(command, safe="")}" '
                f'show="{quote(label, safe="")}" reference="false" />'
            )
            action = {"permission": {"type": 2}, "unsupport_tips": f"请发送：{command}"}
            if token is not None:
                action.update(type=1, data=f"xbgd:page:{token}:{target}")
            else:
                action.update(type=2, data=command, enter=True)
            buttons.append(
                {
                    "id": f"page_{target}",
                    "render_data": {"label": label, "visited_label": label, "style": 1},
                    "action": action,
                }
            )
        return buttons, links

    def _remember_page(self, origin: str, sender: str, book: GuidePages, page: int):
        """Remember where this reader can continue with a typed paging command.

        Args:
            origin: AstrBot message origin, including session isolation if enabled.
            sender: ID of the reader who requested this page.
            book: The selected guide and its original query.
            page: Page displayed to the reader.
        """
        key = (origin, sender)
        self.last_lists[key] = (book.query, page, book.pages)
        self.last_lists.move_to_end(key)
        if len(self.last_lists) > 512:
            self.last_lists.popitem(last=False)

    async def _send_card(
        self,
        event: AstrMessageEvent,
        png: bytes | str,
        book: GuidePages | None,
        page: int,
    ):
        """Deliver the first card for a typed command and attach paging controls.

        Args:
            event: Incoming AstrBot message event.
            png: Rendered image or fallback text.
            book: The query result for a paginated guide.
            page: Validated page number.

        Yields:
            A regular AstrBot reply when native QQ delivery is unavailable.
        """
        if book is not None:
            self._remember_page(
                event.unified_msg_origin, event.get_sender_id(), book, page
            )
        if isinstance(png, str):
            yield event.plain_result(png)
            return
        platform = event.get_platform_name()
        if (
            book is None
            or book.pages < 2
            or platform not in {"qq_official", "qq_official_webhook"}
        ):
            yield event.chain_result([Image.fromBytes(png)])
            return
        raw = event.message_obj.raw_message
        group = getattr(raw, "group_openid", None)
        user = (
            None
            if group
            else getattr(getattr(raw, "author", None), "user_openid", None)
        )
        if not (group or user):
            yield event.chain_result([Image.fromBytes(png)])
            return
        token = None
        if self.qq_callbacks.bind(event.bot, platform):
            token = secrets.token_urlsafe(12)
            self.qq_books[token] = QQBook(
                event.bot,
                group,
                user,
                event.unified_msg_origin,
                bool(event.get_extra("_session_isolated")),
                book,
                event.get_platform_id(),
            )
            if len(self.qq_books) > 512:
                self.qq_books.popitem(last=False)
        buttons, links = self._page_controls(book, page, token)
        try:
            sent = await send_qq_page(
                event.bot.api,
                png,
                group_id=group,
                user_id=user,
                msg_id=event.message_obj.message_id,
                buttons=buttons,
                command_links=links,
            )
        except QQPageDeliveryUnknown:
            logger.warning("QQ did not confirm delivery of the initial guide page")
            event.stop_event()
            return
        if sent:
            event.stop_event()
            return
        if token is not None:
            self.qq_books.pop(token, None)
        yield event.chain_result([Image.fromBytes(png)])

    async def _on_page_click(self, client, interaction):
        """Acknowledge a QQ keyboard click and passively send a new page to its chat.

        Args:
            client: The authenticated client that received the button event.
            interaction: A botpy button notification, including both QQ event IDs.
        """
        click_id = interaction.id
        if not click_id:
            return
        dedup_key = (id(client), click_id)
        if dedup_key in self.qq_clicks:
            return
        self.qq_clicks[dedup_key] = None
        if len(self.qq_clicks) > 2048:
            self.qq_clicks.popitem(last=False)

        data = interaction.data.resolved.button_data
        match = re.fullmatch(r"xbgd:page:([A-Za-z0-9_-]{16}):([1-9][0-9]{0,3})", data)
        entry = self.qq_books.get(match[1]) if match else None
        chat_type = interaction.chat_type
        if chat_type is None:
            chat_type = {"group": 1, "c2c": 2}.get(interaction.scene)
        group = interaction.group_openid if chat_type == 1 else None
        user = interaction.user_openid if chat_type == 2 else None
        sender = interaction.group_member_openid if group else user
        code = 1
        if match and entry:
            if (
                entry.client is not client
                or (entry.group_id, entry.user_id) != (group, user)
                or not sender
            ):
                code = 4
            elif int(match[2]) <= entry.guide.pages:
                code = 0

        if code == 0:
            origin = entry.origin
            if entry.isolated and group:
                origin = f"{origin.rsplit(':', 1)[0]}:{sender}_{group}"
            if self.context is not None:
                base_origin = f"{origin.rsplit(':', 1)[0]}:{group or user}"
                config = self.context.get_config(base_origin)
                enabled = config.get("plugin_set", ["*"])
                settings = config.get("platform_settings", {})
                allowed = {
                    str(value).strip()
                    for value in settings.get("id_whitelist", ())
                    if str(value).strip()
                }
                admin_exempt = sender in config.get("admins_id", ()) and settings.get(
                    "wl_ignore_admin_on_group" if group else "wl_ignore_admin_on_friend"
                )
                if (enabled != ["*"] and "astrbot_plugin_xbgd" not in enabled) or (
                    settings.get("enable_id_white_list")
                    and allowed
                    and not admin_exempt
                    and origin not in allowed
                    and group not in allowed
                ):
                    code = 4
        try:
            await client.api.on_interaction_result(click_id, code)
            if code != 0:
                return
            token, page = match[1], int(match[2])
            if token in self.qq_books:
                self.qq_books.move_to_end(token)
            book = entry.guide
            event_id = interaction.event_id or f"INTERACTION_CREATE:{click_id}"
            buttons, links = self._page_controls(book, page, token)
            collected = None
            if book.show_progress:
                try:
                    collected = await self._collection(entry.platform_id, sender)
                except Exception:
                    logger.exception(
                        "Could not read collection marks for the clicking user"
                    )
            try:
                png = await self._render_page(book, page, collected)
            except (OSError, ValueError):
                logger.exception("Failed to render QQ callback page")
                png = f"「{book.title}」第 {page}/{book.pages} 页出图失败，请稍后重试。"
            sent = await send_qq_page(
                client.api,
                png,
                group_id=group,
                user_id=user,
                event_id=event_id,
                buttons=buttons,
                command_links=links,
            )
            if sent:
                self._remember_page(origin, sender, book, page)
            else:
                await send_qq_page(
                    client.api,
                    f"「{book.title}」第 {page}/{book.pages} 页发送失败，可再次点击翻页。",
                    group_id=group,
                    user_id=user,
                    event_id=event_id,
                )
        except QQPageDeliveryUnknown:
            logger.warning("QQ did not confirm delivery of a callback guide page")
            return
        except Exception:
            logger.exception("Failed to acknowledge or deliver a QQ guide page")
