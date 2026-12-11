from collections.abc import Set
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ASSETS = Path(__file__).resolve().parent / "assets"
INK = "#254C42"
MUTED = "#49685D"
CATEGORIES = {"fish": "水生生物", "land": "陆地生物", "shore": "海岸生物"}
RARITIES = {
    "白色": ("#EEF1E9", "#515E54"),
    "紫色": ("#F1E8F5", "#734D7D"),
    "金色": ("#FAECC3", "#79551F"),
}


def _specimen(canvas: Image.Image, item: dict, box: tuple[int, int, int, int]) -> None:
    """Center the transparent game icon in the specimen area.

    Args:
        canvas: Image receiving the icon.
        item: Catalog entry with a relative art identifier.
        box: Left, top, right, and bottom canvas coordinates.
    """
    left, top, right, bottom = box
    with Image.open(ASSETS / (item["art"] + ".webp")) as source:
        art = ImageOps.contain(
            source.convert("RGBA"),
            (right - left, bottom - top),
            Image.Resampling.LANCZOS,
        )
        canvas.paste(
            art,
            ((left + right - art.width) // 2, (top + bottom - art.height) // 2),
            art,
        )


def render_card(
    entries: list[dict],
    title: str,
    page: int,
    pages: int,
    detail: bool,
    font_path: str = "",
    *,
    collected: Set[str] | None = None,
) -> bytes:
    """Draw an illustrated catalog page or the conditions for one species.

    Args:
        entries: The current page of catalog results, in display order.
        title: Category or search term suitable for repeating the query.
        page: One-based current page number.
        pages: Total number of result pages.
        detail: Whether to show all conditions for the first entry.
        font_path: Optional custom font path with Chinese characters.
        collected: IDs marked by the reader, or None before their first import.

    Returns:
        Encoded PNG image bytes.

    Raises:
        ValueError: If the page has no entries.
        OSError: If a bundled icon or the Chinese font cannot be loaded.
    """
    if not entries:
        raise ValueError("A catalog card requires at least one entry")
    face = ASSETS / "font.otf"
    if font_path and Path(font_path).expanduser().is_file():
        face = Path(font_path).expanduser()
    fonts = {
        size: ImageFont.truetype(str(face), size)
        for size in (20, 23, 26, 27, 30, 32, 45)
    }
    kind = entries[0]["type"]
    if detail:
        template_name = "detail.png" if kind == "land" else f"detail-{kind}.png"
    else:
        kinds = {item["type"] for item in entries}
        scoped = next(
            (
                key
                for key, value in CATEGORIES.items()
                if title.split(" ", 1)[0] == value
            ),
            None,
        )
        kind = scoped or (kind if len(kinds) == 1 and title != "全部生物" else "all")
        template_name = "catalog.png" if kind == "all" else f"catalog-{kind}.png"
    ink = {"land": "#344D32", "fish": "#22465D", "shore": "#254E49", "all": "#514B36"}[
        kind
    ]
    with Image.open(ASSETS / "templates" / template_name) as template:
        canvas = template.convert("RGB")
    island_lines = []
    if detail and entries[0].get("islands"):
        line = ""
        for island in entries[0]["islands"]:
            candidate = f"{line}、{island}" if line else island
            if line and fonts[26].getlength(candidate) > canvas.width - 80:
                island_lines.append(line)
                line = island
            else:
                line = candidate
        island_lines.append(line)
        canvas = ImageOps.expand(
            canvas,
            (0, 0, 0, 35 + 36 * len(island_lines)),
            fill=canvas.getpixel((0, canvas.height - 1)),
        )
    if not detail and len(entries) < 6:
        # Remove unused specimen slots, preserving the template's footer artwork.
        footer_start = 170 + 130 * len(entries)
        footer = canvas.crop((0, 950, canvas.width, canvas.height))
        canvas = canvas.crop((0, 0, canvas.width, footer_start + footer.height))
        canvas.paste(footer, (0, footer_start))
    draw = ImageDraw.Draw(canvas)

    def label(x, y, value, size=23, color=INK, *, bold=False, anchor="lm"):
        """Draw an anchored label using a reusable font.

        Args:
            x: Anchor x coordinate.
            y: Anchor y coordinate.
            value: Display text.
            size: Font size in pixels.
            color: Text color.
            bold: Whether to apply a one-pixel emphasis stroke.
            anchor: Pillow text anchor.
        """
        draw.text(
            (x, y),
            value,
            font=fonts[size],
            fill=color,
            anchor=anchor,
            stroke_width=int(bold),
            stroke_fill=color,
        )

    label(87, 50, "星布谷地图鉴手册", 20, ink)
    if detail:
        item = entries[0]
        category = " · ".join(filter(None, (item.get("event"), CATEGORIES[kind])))
        label(720, 52, category, 23, ink, anchor="rm")
        label(38, 111, item["name"], 45, ink, bold=True)
        background, foreground = RARITIES[item["rarity"]]
        draw.rounded_rectangle(
            (633, 91, 718, 131), 16, fill=background, outline=foreground
        )
        label(675, 111, item["rarity"], 23, foreground, anchor="mm")
        _specimen(canvas, item, (123, 154, 637, 451))
        label(380, 490, item["group"], 26, ink, anchor="mm")
        label(40, 686, item["region"], 26, ink, bold=True)
        label(438, 686, item["habitat"], 26, ink, bold=True)
        label(40, 792, "、".join(item["season"]), 26, ink, bold=True)
        label(278, 792, item["time"], 26, ink, bold=True)
        label(524, 792, item["weather"], 26, ink, bold=True)
        if island_lines:
            label(40, 887, "出没星屿", 23, ink, bold=True)
            for index, line in enumerate(island_lines):
                label(40, 928 + 36 * index, line, 26, ink)
    else:
        heading = title if len(title) <= 11 else title[:10] + "…"
        heading_size = 45
        if collected is not None:
            heading = title
            for heading_size in (45, 32, 27):
                if draw.textlength(heading, font=fonts[heading_size]) <= 550:
                    break
            else:
                while draw.textlength(heading + "…", font=fonts[heading_size]) > 550:
                    heading = heading[:-1]
                heading += "…"
        label(40, 108, heading, heading_size, ink, bold=True)
        label(659, 105, f"{page} / {pages}", 23, ink, anchor="mm")
        for index, item in enumerate(entries):
            y = 170 + 130 * index
            _specimen(canvas, item, (37, y + 13, 141, y + 106))
            label(167, y + 34, item["name"], 32, bold=True)
            region = item["region"] + " · " + item["habitat"]
            label(168, y + 74, region, 23, MUTED)
            conditions = "  /  ".join(
                ("、".join(item["season"]), item["time"], item["weather"])
            )
            label(168, y + 102, conditions, 20, MUTED)
            background, foreground = RARITIES[item["rarity"]]
            draw.rounded_rectangle((644, y + 14, 721, y + 54), 20, fill=background)
            label(682, y + 34, item["rarity"], 20, foreground, anchor="mm")
        if pages > 1:
            hint = "翻页：" + "　/　".join(
                command
                for show, command in (
                    (page > 1, "xbg攻略 上页"),
                    (page < pages, "xbg攻略 下页"),
                )
                if show
            )
        else:
            hint = "查详情：杏鲍菇攻略 " + entries[0]["name"]
        if draw.textlength(hint, font=fonts[23]) > 671:
            hint = "查详情：杏鲍菇攻略 " + entries[0]["name"]
        label(44, canvas.height - 44, hint, 23)

    if collected is not None:
        for index, item in enumerate(entries[:1] if detail else entries):
            y = 111 if detail else 204 + 130 * index
            marked = item["id"] in collected
            if marked:
                draw.rounded_rectangle((505, y - 18, 622, y + 18), 18, fill="#346447")
                draw.line(
                    [(517, y), (522, y + 5), (533, y - 6)],
                    fill="white",
                    width=3,
                    joint="curve",
                )
            else:
                draw.rounded_rectangle(
                    (505, y - 18, 622, y + 18), 18, fill="#F5F6ED", outline="#ABB6A7"
                )
                draw.ellipse((518, y - 7, 532, y + 7), outline="#71806C", width=2)
            label(
                542,
                y,
                "已收集" if marked else "未收集",
                23,
                "white" if marked else "#52634F",
            )

    output = BytesIO()
    canvas.save(output, format="PNG")
    return output.getvalue()
