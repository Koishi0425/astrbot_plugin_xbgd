"""Render the food catalogue and individual recipes onto illustrated PNG templates."""

from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from .cards import ASSETS, _specimen

PAPER = "#FCF6E8"
INK = "#503C2C"
MUTED = "#73644E"
ACCENT = "#90502F"
WIDTH = 760
UNKNOWN = "资料待补"


def _lines(value: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    """Wrap game text at character boundaries, retaining explicit line breaks.

    Args:
        value: Text to lay out.
        font: Font used to draw the lines.
        width: Available horizontal space in pixels.

    Returns:
        Lines in reading order.
    """
    lines = []
    for paragraph in value.splitlines() or [""]:
        line = ""
        for char in paragraph:
            if line and font.getlength(line + char) > width:
                lines.append(line)
                line = ""
            line += char
        lines.append(line)
    return lines


def render_recipe_card(
    entries: list[dict], title: str, page: int, pages: int, detail: bool
) -> bytes:
    """Render a recipe or a page of search results as a phone-sized card.

    Args:
        entries: One detailed entry or the recipes on the requested page.
        title: List name or search criteria.
        page: Current one-based page number.
        pages: Total number of result pages.
        detail: Whether to show the first recipe in detail.

    Returns:
        A PNG containing the selected recipe information.

    Raises:
        ValueError: If no recipe was supplied.
        OSError: If a required image or font cannot be opened.
    """
    if not entries:
        raise ValueError("A recipe card needs at least one recipe")
    fonts = {
        size: ImageFont.truetype(str(ASSETS / "font.otf"), size)
        for size in (20, 22, 24, 26, 30, 34, 40)
    }
    template_name = "recipe-detail.png" if detail else "recipe-list.png"
    with Image.open(ASSETS / "templates" / template_name) as source:
        header = source.convert("RGB")
    if detail:
        canvas = _detail(header, entries[0], fonts)
    else:
        canvas = _catalog(header, entries, title, page, pages, fonts)
    output = BytesIO()
    canvas.save(output, format="PNG")
    return output.getvalue()


def _detail(header: Image.Image, item: dict, fonts: dict) -> Image.Image:
    """Compose the recipe header and size each section to fit its contents.

    Args:
        header: Detail template with the dish illustration area.
        item: Recipe fields and game icon reference.
        fonts: Local Chinese fonts indexed by pixel size.

    Returns:
        A finished RGB image.
    """
    number = str(item.get("number") or "").strip()
    if number.isdigit():
        number = number.zfill(3)
    name_lines = _lines(item["name"], fonts[40], 390)
    intro = [
        (key, str(item[field]))
        for key, field in (
            ("难度", "difficulty"),
            ("厨具", "utensil"),
            ("风味", "flavor"),
            ("归属", "seasonGroup"),
            ("获取", "unlock"),
        )
        if item.get(field)
    ]
    meta_lines = [(key, _lines(value, fonts[24], 305)) for key, value in intro]
    title_y = 165
    meta_y = title_y + 50 * len(name_lines) + 20
    hero_bottom = max(
        header.height, meta_y + sum(len(rows) * 33 for _, rows in meta_lines) + 26
    )
    ingredients = [str(i) for i in item.get("ingredients", []) if i] or [UNKNOWN]
    groups = [
        ("所需食材", ingredients, "#FFFDF5", ACCENT),
        (
            "食用效果",
            str(item.get("effect") or UNKNOWN).split("；"),
            "#F0F0DC",
            "#526142",
        ),
    ]
    layout = []
    y = hero_bottom + 7
    for caption, items, fill, accent in groups:
        blocks = [_lines(text, fonts[30], 616) for text in items]
        height = 89 + sum(42 * len(lines) + 12 for lines in blocks)
        layout.append((y, height, caption, blocks, fill, accent))
        y += height + 14
    canvas = Image.new("RGB", (WIDTH, y + 24), PAPER)
    canvas.paste(header)
    draw = ImageDraw.Draw(canvas)
    # Extend the information panel independently of the unscaled illustration.
    if hero_bottom > header.height:
        draw.rounded_rectangle(
            (14, 99, 746, hero_bottom - 10), radius=27, fill="#F4E5C5"
        )
        canvas.paste(header.crop((25, 110, 298, 373)), (25, 110))
    _specimen(canvas, item, (66, 151, 252, 332))
    draw.text(
        (88, 49),
        "星布谷地图鉴手册  /  菜肴",
        font=fonts[24],
        fill="#FFF3D5",
        anchor="lm",
    )
    eyebrow = f"食谱   {number}" if number else "食谱"
    draw.text((322, 138), eyebrow, font=fonts[20], fill=ACCENT, anchor="lm")
    for i, line in enumerate(name_lines):
        draw.text(
            (321, title_y + i * 50),
            line,
            font=fonts[40],
            fill=INK,
            anchor="lt",
            stroke_width=1,
        )
    meta_y -= 1
    for key, rows in meta_lines:
        draw.text((323, meta_y), key, font=fonts[22], fill=MUTED, anchor="lt")
        for row in rows:
            draw.text((394, meta_y), row, font=fonts[24], fill=INK, anchor="lt")
            meta_y += 33
    for top, height, caption, blocks, fill, accent in layout:
        draw.rounded_rectangle(
            (14, top, 746, top + height),
            radius=25,
            fill=fill,
            outline="#E2D6BF",
            width=2,
        )
        draw.rounded_rectangle((39, top + 27, 45, top + 51), radius=3, fill=accent)
        draw.text(
            (58, top + 39),
            caption,
            font=fonts[26],
            fill=accent,
            anchor="lm",
            stroke_width=1,
        )
        line_y = top + 79
        for rows in blocks:
            draw.ellipse((44, line_y + 12, 52, line_y + 20), fill=accent)
            for row in rows:
                draw.text((73, line_y), row, font=fonts[30], fill=INK, anchor="lt")
                line_y += 42
            line_y += 12
    return canvas


def _catalog(
    header: Image.Image,
    entries: list[dict],
    title: str,
    page: int,
    pages: int,
    fonts: dict,
) -> Image.Image:
    """Compose a variable-height list with game thumbnails and edible effects.

    Args:
        header: List template.
        entries: Recipes on the current page.
        title: Selected criteria or generic catalogue heading.
        page: Current page.
        pages: Number of pages.
        fonts: Local Chinese fonts indexed by pixel size.

    Returns:
        A finished RGB image containing all rows.
    """
    criteria = []
    if title.strip() not in {"", "菜谱", "食谱", "菜肴", "全部菜谱", "菜谱目录"}:
        criteria = _lines(title, fonts[24], 680)
    y = header.height + len(criteria) * 33 + (16 if criteria else 0)
    layout = []
    for item in entries:
        names = _lines(item["name"], fonts[34], 548)
        effect = _lines(str(item.get("effect") or "食用效果待补"), fonts[24], 548)
        height = max(125, 26 + 43 * len(names) + 8 + 32 * len(effect) + 20)
        layout.append((y, height, item, names, effect))
        y += height + 9
    canvas = Image.new("RGB", (WIDTH, y + 58), PAPER)
    canvas.paste(header)
    draw = ImageDraw.Draw(canvas)
    draw.text((88, 49), "星布谷地图鉴手册", font=fonts[22], fill="#F3DBAA", anchor="lm")
    draw.text(
        (38, 90),
        "菜谱目录",
        font=fonts[40],
        fill="#FFF6DF",
        anchor="lm",
        stroke_width=1,
    )
    draw.text(
        (708, 91), f"{page} / {pages}", font=fonts[26], fill="#FFE2A0", anchor="rm"
    )
    for i, line in enumerate(criteria):
        draw.text(
            (37, header.height + 33 * i), line, font=fonts[24], fill=MUTED, anchor="lt"
        )
    for top, height, item, names, effects in layout:
        draw.rounded_rectangle(
            (14, top, 746, top + height),
            radius=23,
            fill="#FFFDF6",
            outline="#E3D6BC",
            width=2,
        )
        cy = top + height // 2
        draw.ellipse(
            (35, cy - 50, 140, cy + 51), fill="#F8ECCD", outline="#E0CAA0", width=2
        )
        _specimen(canvas, item, (39, cy - 48, 137, cy + 49))
        line_y = top + 23
        for line in names:
            draw.text(
                (164, line_y),
                line,
                font=fonts[34],
                fill=INK,
                anchor="lt",
                stroke_width=1,
            )
            line_y += 43
        line_y += 7
        for line in effects:
            draw.text((165, line_y), line, font=fonts[24], fill=MUTED, anchor="lt")
            line_y += 32
    if pages > 1:
        hints = [
            cmd
            for show, cmd in (
                (page > 1, "xbg攻略 上页"),
                (page < pages, "xbg攻略 下页"),
            )
            if show
        ]
        hint = "翻页：" + "  /  ".join(hints)
    else:
        hint = "发送「xbg攻略 菜谱 菜名」查看配方"
    draw.text((39, y + 22), hint, font=fonts[20], fill=MUTED, anchor="lm")
    return canvas
