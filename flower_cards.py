"""Draw flower collection and breeding guides for mobile chat."""

from io import BytesIO

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .cards import ASSETS
from .flowers import SNOW_FLOWER_REGION
from .recipe_cards import _lines

WIDTH = 760
PAPER = "#FCF9EF"
INK = "#334D3D"
MUTED = "#546750"
GREEN = "#43684B"
ROSE = "#935750"
ROUTES_PER_PAGE = 3


def flower_routes(item: dict, color: str = "") -> list[dict]:
    """Find the recipes leading to a cultivar in prerequisite order.

    Args:
        item: Species with cultivar names and breeding recipes.
        color: Exact cultivar name, or an empty string for the entire species.

    Returns:
        All necessary recipes, with shared prerequisites included once.
    """
    by_result = {}
    for recipe in item["recipes"]:
        by_result.setdefault(recipe["result"], []).append(recipe)
    visited = set()
    routes = []

    def visit(name: str) -> None:
        """Append a cultivar's routes after those of its parents.

        Args:
            name: Full cultivar name.
        """
        if name in visited:
            return
        visited.add(name)
        for recipe in by_result.get(name, []):
            visit(recipe["parent1"])
            visit(recipe["parent2"])
            routes.append(recipe)

    for name in [color] if color else by_result:
        visit(name)
    return routes


def flower_route_section(item: dict, color: str = "") -> tuple[str, list[dict]]:
    """Choose the appropriate breeding diagram for a query.

    Args:
        item: Species and its breeding recipes.
        color: Exact cultivar name, or empty for all cultivars.

    Returns:
        Section title and recipes before pagination. Base cultivars show
        their direct offspring under a distinct title.
    """
    routes = flower_routes(item, color)
    if color and not routes:
        return "可作为亲本", [
            recipe
            for recipe in item["recipes"]
            if color in (recipe["parent1"], recipe["parent2"])
        ]
    return "培育路线", routes


def flower_detail_pages(item: dict, color: str = "") -> int:
    """Count the pages for a flower detail response.

    Args:
        item: Species with all associated recipes.
        color: Exact cultivar name, or empty for a species guide.

    Returns:
        Number of pages, including the acquisition page for a flower without recipes.
    """
    _, routes = flower_route_section(item, color)
    return max(1, (len(routes) + ROUTES_PER_PAGE - 1) // ROUTES_PER_PAGE)


def _flower(canvas: Image.Image, entry: dict, x: int, y: int, size: int) -> None:
    """Center an in-game flower icon after trimming its transparent margins.

    Args:
        canvas: Destination image.
        entry: Cultivar with a bundled icon path.
        x: Horizontal center.
        y: Vertical center.
        size: Maximum icon width and height.
    """
    with Image.open(ASSETS / entry["art"]) as source:
        art = source.convert("RGBA")
        art = ImageOps.contain(
            art.crop(art.getchannel("A").getbbox()),
            (size, size),
            Image.Resampling.LANCZOS,
        )
    canvas.paste(art, (x - art.width // 2, y - art.height // 2), art)


def _detail_body(item: dict, color: str, page: int, fonts: dict) -> Image.Image:
    """Compose the plant's acquisition information and a page of breeding diagrams.

    Args:
        item: Species with cultivars, breeding recipes and mapped islands.
        color: Target cultivar name, or empty for a species overview.
        page: One-based diagram page.
        fonts: Local Chinese fonts indexed by size.

    Returns:
        The content below the illustrated heading.
    """
    by_name = {flower["name"]: flower for flower in item["flowers"]}
    heading, routes = flower_route_section(item, color)
    is_base = heading == "可作为亲本"
    origin = item["origin"]
    acquisition = (
        "通过星海探索获得基础花株或花种"
        if origin == "星海花"
        else f"在{origin.removesuffix('初始花种')}野外采集基础花色"
    )
    if item.get("season"):
        acquisition = f"在{item['locations'][0]['region']}探索星屿，采集基础花株"
    acquisition += "，再按下图培育。" if color and not is_base else "。"
    if item.get("harvestNote"):
        acquisition += item["harvestNote"]

    by_region = {}
    for site in item["locations"]:
        island = site["island"]
        if site["color"]:
            wild_color = site["color"] + item["name"]
            if is_base and color != wild_color:
                continue
            island += f"（{wild_color}）"
        by_region.setdefault(site["region"], []).append(island)
    # Wrap at island boundaries, keeping the qualified island name together.
    location_rows = []
    for region, islands in by_region.items():
        line = ""
        lines = []
        for island in islands:
            joined = line + "、" + island if line else island
            if line and fonts[24].getlength(joined) > 488:
                lines.append(line)
                line = island
            else:
                line = joined
        lines.append(line)
        location_rows.append((region, lines))

    targets = {row["result"] for row in item["recipes"]}
    bases = [name for name in by_name if name not in targets]
    if color:
        needed = {row[key] for row in routes for key in ("parent1", "parent2")}
        bases = [name for name in bases if name in needed] if not is_base else []
    guide = _lines(acquisition, fonts[26], WIDTH - 100)
    base_lines = _lines("、".join(bases), fonts[24], 505) if bases else []
    acq_height = 86 + 36 * len(guide) + 35 * len(base_lines)
    if by_region:
        acq_height += 54 + sum(34 * len(lines) + 12 for _, lines in location_rows)
    section_top = 22 + acq_height + 28
    offset = (page - 1) * ROUTES_PER_PAGE
    visible_routes = routes[offset : offset + ROUTES_PER_PAGE]
    body_height = section_top + (64 + 142 * len(visible_routes) if routes else 0)
    body = Image.new("RGB", (WIDTH, body_height), PAPER)
    draw = ImageDraw.Draw(body)
    draw.rounded_rectangle((22, 21, 738, 21 + acq_height), 22, fill="#F1F1DF")
    draw.text(
        (45, 58), "获取方式", font=fonts[32], fill=INK, anchor="lm", stroke_width=1
    )
    y = 105
    for text in guide:
        draw.text((46, y), text, font=fonts[26], fill=INK, anchor="lm")
        y += 36
    for i, text in enumerate(base_lines):
        if i == 0:
            draw.text((46, y), "基础花色", font=fonts[22], fill=GREEN, anchor="lm")
        draw.text((191, y), text, font=fonts[24], fill=INK, anchor="lm")
        y += 35
    if by_region:
        draw.line((46, y + 2, 712, y + 2), fill="#CCD2B6", width=2)
        draw.text((46, y + 28), "花种采集地点", font=fonts[23], fill=GREEN, anchor="lm")
        y += 60
        for region, lines in location_rows:
            draw.text(
                (46, y), region.split("·")[-1], font=fonts[22], fill=GREEN, anchor="lm"
            )
            for text in lines:
                draw.text((191, y), text, font=fonts[24], fill=INK, anchor="lm")
                y += 34
            y += 12

    if visible_routes:
        draw.text(
            (37, section_top + 22),
            heading,
            font=fonts[32],
            fill=INK,
            anchor="lm",
            stroke_width=1,
        )
        draw.text(
            (722, section_top + 24),
            f"亲本  →  子代    {offset + 1}–{offset + len(visible_routes)} / {len(routes)}",
            font=fonts[21],
            fill=MUTED,
            anchor="rm",
        )
    for i, row in enumerate(visible_routes):
        y = section_top + 57 + i * 142
        same = row["parent1"] == row["parent2"]
        draw.rounded_rectangle(
            (22, y, 738, y + 132), 20, fill="#FFFDF5", outline="#DEDCCB", width=2
        )
        draw.rounded_rectangle((519, y + 7, 731, y + 125), 16, fill="#F3E8D7")
        draw.rounded_rectangle(
            (34, y + 12, 98, y + 45), 14, fill="#E5ECDF" if same else "#F6E3DB"
        )
        draw.text(
            (66, y + 28),
            "自交" if same else "杂交",
            font=fonts[21],
            fill=GREEN if same else ROSE,
            anchor="mm",
        )
        draw.line((267, y + 58, 287, y + 58), fill="#80876C", width=3)
        draw.line((277, y + 48, 277, y + 68), fill="#80876C", width=3)
        draw.line((464, y + 58, 495, y + 58), fill=GREEN, width=3)
        draw.polygon([(496, y + 58), (485, y + 51), (485, y + 65)], fill=GREEN)
        for key, x in (("parent1", 157), ("parent2", 380), ("result", 625)):
            name = row[key]
            _flower(body, by_name[name], x, y + 48, 68)
            draw.text((x, y + 103), name, font=fonts[23], fill=INK, anchor="mm")
    return body


def render_flower_card(
    entries: list[dict],
    title: str,
    page: int,
    pages: int,
    detail: bool,
    color: str = "",
) -> bytes:
    """Render a flower catalog, species guide or cultivar guide as a PNG.

    Args:
        entries: One species for details or up to six species for a list.
        title: The heading for the current catalog search.
        page: One-based page number.
        pages: Total number of pages.
        detail: Whether to render acquisition and breeding information.
        color: Exact cultivar name for a targeted detail guide.

    Returns:
        PNG bytes suitable for uploading as a QQ image reply.

    Raises:
        ValueError: If entries are empty or the requested cultivar does not exist.
        OSError: If an asset cannot be opened.
    """
    if not entries:
        raise ValueError("A flower guide needs at least one species")
    fonts = {
        size: ImageFont.truetype(str(ASSETS / "font.otf"), size)
        for size in (20, 21, 22, 23, 24, 26, 30, 32, 36, 42)
    }
    item = entries[0]
    hero = item["flowers"][0]
    if detail:
        if color:
            hero = next(
                (entry for entry in item["flowers"] if entry["name"] == color), None
            )
            if hero is None:
                raise ValueError("Unknown cultivar for the selected species")
        heading = color or item["name"]
        origin = f"{item['season']}限定" if item.get("season") else item["origin"]
        subtitle = (
            f"{origin}  ·  {hero['color'].replace(',', '、')}  ·  {hero['grade']} 级"
            if color
            else f"{origin}  ·  {len(item['flowers'])} 种花色"
        )
        body = _detail_body(item, color, page, fonts)
    else:
        heading = title or "鲜花图鉴"
        subtitle = "发送「xbg攻略 花名」查看培育图"
        body = Image.new("RGB", (WIDTH, 26 + len(entries) * 111), PAPER)
        draw = ImageDraw.Draw(body)
        for i, species in enumerate(entries):
            y = 18 + i * 111
            draw.rounded_rectangle(
                (22, y, 738, y + 101), 18, fill="#F3F1E1" if i % 2 == 0 else "#F6EBDF"
            )
            cultivars = species["flowers"]
            _flower(body, cultivars[0], 81, y + 50, 76)
            draw.text(
                (145, y + 32),
                species["name"],
                font=fonts[32],
                fill=INK,
                anchor="lm",
                stroke_width=1,
            )
            origin = (
                f"{species['season']}限定"
                if species.get("season")
                else species["origin"]
            )
            caption = f"{origin}  ·  {len(cultivars)} 种花色"
            if title == SNOW_FLOWER_REGION:
                island_count = sum(
                    site["region"] == title for site in species["locations"]
                )
                caption = f"{origin}  ·  {island_count} 座采集岛"
            draw.text(
                (145, y + 72),
                caption,
                font=fonts[22],
                fill=MUTED,
                anchor="lm",
            )
            for x, flower in zip((525, 608, 691), cultivars[-3:]):
                draw.ellipse((x - 32, y + 18, x + 32, y + 82), fill="#FFFBEF")
                _flower(body, flower, x, y + 50, 47)
    with Image.open(ASSETS / "templates" / "flower-header.png") as template:
        header = template.convert("RGB")
    _flower(header, hero, 648, 81, 103)
    head = ImageDraw.Draw(header)
    head.text((73, 41), "星布谷地图鉴手册", font=fonts[22], fill=GREEN, anchor="lm")
    heading_font = next(
        (fonts[s] for s in (42, 36, 32, 26, 22) if fonts[s].getlength(heading) <= 474),
        fonts[20],
    )
    head.text(
        (32, 88), heading, font=heading_font, fill=INK, anchor="lm", stroke_width=1
    )
    head.text((34, 133), subtitle, font=fonts[23], fill=MUTED, anchor="lm")
    height = header.height + body.height
    canvas = Image.new("RGB", (WIDTH, height + 69), PAPER)
    canvas.paste(header, (0, 0))
    canvas.paste(body, (0, header.height))
    footer = ImageDraw.Draw(canvas)
    footer.line((31, height, 729, height), fill="#D8D6C5", width=2)
    if pages > 1:
        hint = "xbg攻略 下页" if page < pages else "xbg攻略 上页"
    elif detail:
        hint = "xbg攻略 鲜花"
    else:
        hint = "查详情 · xbg攻略 " + item["name"]
    footer.text((34, height + 32), hint, font=fonts[22], fill=GREEN, anchor="lm")
    footer.text(
        (722, height + 32), f"{page} / {pages}", font=fonts[22], fill=GREEN, anchor="rm"
    )
    output = BytesIO()
    canvas.save(output, format="PNG")
    return output.getvalue()
