"""Render the neighbor directory and gift guides for QQ."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .cards import ASSETS
from .recipe_cards import _lines

PAPER = "#FFF8EE"
INK = "#3F323A"
MUTED = "#695A60"
PLUM = "#75425F"
WIDTH = 760
HERO_HEIGHT = 544


def render_neighbor_card(
    entries: list[dict],
    title: str,
    page: int,
    pages: int,
    detail: bool,
    *,
    portraits: dict[str, Path] | None = None,
    gifts: dict[str, Path] | None = None,
) -> bytes:
    """Compose one directory page or an individual neighbor's gift guide.

    Args:
        entries: The neighbor to describe or the directory entries on this page.
        title: Directory heading for the current search.
        page: One-based directory page.
        pages: Total number of directory pages.
        detail: Whether to show the first neighbor's preferences and abilities.
        portraits: Available local portrait files keyed by neighbor name.
        gifts: Available local item icons keyed by the exact favorite gift name.

    Returns:
        RGB PNG bytes for the reply.

    Raises:
        ValueError: If the result page is empty.
        OSError: If the guide font cannot be read.
    """
    if not entries:
        raise ValueError("A neighbor guide needs at least one neighbor")
    fonts = {
        size: ImageFont.truetype(str(ASSETS / "font.otf"), size)
        for size in (22, 24, 26, 34, 42, 48)
    }
    first = entries[0]
    headings = [] if detail else _lines(title or "友邻手册", fonts[42], 570)
    header_height = 132 if detail else 82 + len(headings) * 51
    if detail:
        artwork = _read_art((portraits or {}).get(first["name"]))
        body = _detail_body(first, fonts, artwork, gifts or {})
    else:
        body = Image.new("RGB", (WIDTH, 16 + ((len(entries) + 1) // 2) * 314), PAPER)
        draw = ImageDraw.Draw(body)
        for index, item in enumerate(entries):
            x = 23 + index % 2 * 365
            y = 16 + index // 2 * 314
            draw.rounded_rectangle(
                (x, y, x + 348, y + 301), 21, fill="#FFFDFA", outline="#E1D3CB", width=2
            )
            artwork = _read_art((portraits or {}).get(item["name"]))
            if artwork is not None:
                art = ImageOps.contain(artwork, (320, 202), Image.Resampling.LANCZOS)
                body.paste(
                    art,
                    (x + (348 - art.width) // 2, y + 9 + (202 - art.height) // 2),
                    art,
                )
            else:
                draw.ellipse((x + 116, y + 52, x + 232, y + 168), fill="#EFE3EA")
                draw.text(
                    (x + 174, y + 110),
                    item["name"][:1],
                    font=fonts[48],
                    fill=PLUM,
                    anchor="mm",
                )
            draw.text(
                (x + 15, y + 239), item["name"], font=fonts[34], fill=INK, anchor="lm"
            )
            summary = " · ".join(filter(None, (item["origin"], item["job"])))
            draw.text(
                (x + 16, y + 278), summary, font=fonts[24], fill=MUTED, anchor="lm"
            )
            if item["birthday"]:
                draw.text(
                    (x + 332, y + 239),
                    f"生日 {item['birthday']}",
                    font=fonts[22],
                    fill=PLUM,
                    anchor="rm",
                )

    canvas = Image.new("RGB", (WIDTH, header_height + body.height + 47), PAPER)
    canvas.paste(body, (0, header_height))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, WIDTH, header_height - 1), fill=PLUM)
    # A simple house mark identifies this section of the handbook.
    draw.polygon(((34, 40), (49, 26), (64, 40)), fill="#F8CE9A")
    draw.rounded_rectangle((38, 39, 60, 55), 2, fill="#F8CE9A")
    draw.rectangle((47, 45, 52, 55), fill=PLUM)
    brand = "星布谷地图鉴手册  /  友邻" if detail else "星布谷地图鉴手册"
    draw.text((77, 43), brand, font=fonts[22], fill="#FFF2E0", anchor="lm")
    if detail:
        draw.text(
            (33, 91),
            first["name"],
            font=fonts[48],
            fill="#FFFCF5",
            stroke_width=1,
            anchor="lm",
        )
        meta = " · ".join(filter(None, (first["origin"], first["job"])))
        draw.text((726, 49), meta, font=fonts[26], fill="#FFF2E0", anchor="rm")
        if first["birthday"]:
            draw.text(
                (726, 93),
                f"生日 {first['birthday']}",
                font=fonts[24],
                fill="#FFDFB3",
                anchor="rm",
            )
    for i, heading in enumerate(headings):
        draw.text(
            (32, 89 + i * 51),
            heading,
            font=fonts[42],
            fill="#FFFCF5",
            stroke_width=1,
            anchor="lm",
        )
    if pages > 1:
        draw.text(
            (718, 89), f"{page} / {pages}", font=fonts[26], fill="#FFDFB3", anchor="rm"
        )
    draw.rectangle((0, header_height - 6, WIDTH, header_height - 1), fill="#E9B584")
    hint = "xbg攻略 友邻" if detail else f"查看详情 · xbg攻略 友邻 {first['name']}"
    draw.text((34, canvas.height - 28), hint, font=fonts[22], fill=MUTED, anchor="lm")
    output = BytesIO()
    canvas.save(output, format="PNG")
    return output.getvalue()


def _read_art(path: Path | None) -> Image.Image | None:
    """Load the illustration at its visible bounds for proportional resizing.

    Args:
        path: Cached or bundled artwork on disk, when available.

    Returns:
        A cropped RGBA image, or None for missing or unreadable artwork.
    """
    if path:
        try:
            with Image.open(path) as source:
                art = source.convert("RGBA")
                bounds = art.getchannel("A").getbbox()
                if bounds:
                    return art.crop(bounds)
        except (OSError, ValueError, Image.DecompressionBombError):
            pass
    return None


def _favorite_panel(
    names: list[str], gifts: dict[str, Path], fonts: dict
) -> Image.Image | None:
    """Pair each available favorite icon with its complete item name.

    Args:
        names: Favorite gifts in catalogue order.
        gifts: Local item icons keyed by exact gift name.
        fonts: Font instances indexed by pixel size.

    Returns:
        Illustrated panel, or None to use the compact text row when all art is missing.
    """
    icons = [_read_art(gifts.get(name)) for name in names]
    if not any(icons):
        return None
    columns = min(5, len(names))
    cell_width = 680 // columns
    labels = [_lines(name, fonts[24], cell_width - 18) for name in names]
    row_heights = [
        114 + 31 * max(len(label) for label in labels[i : i + columns])
        for i in range(0, len(names), columns)
    ]
    panel = Image.new("RGB", (714, 58 + sum(row_heights) + 10), PAPER)
    draw = ImageDraw.Draw(panel)
    draw.rounded_rectangle(
        (0, 0, panel.width - 1, panel.height - 1), 19, fill="#FBEBDE"
    )
    draw.rounded_rectangle((21, 21, 27, 43), 3, fill="#954E45")
    draw.text(
        (39, 32), "喜爱", font=fonts[26], fill="#954E45", stroke_width=1, anchor="lm"
    )
    top = 56
    for index, (icon, lines) in enumerate(zip(icons, labels)):
        row, column = divmod(index, columns)
        height = row_heights[row]
        left = 17 + column * cell_width
        center = left + cell_width // 2
        draw.rounded_rectangle(
            (left + 3, top, left + cell_width - 4, top + height - 8),
            radius=13,
            fill="#FFF9F2",
        )
        if icon is not None:
            icon = ImageOps.contain(
                icon, (cell_width - 18, 86), Image.Resampling.LANCZOS
            )
            panel.paste(
                icon,
                (center - icon.width // 2, top + 6 + (86 - icon.height) // 2),
                icon,
            )
            name_y = top + 111
        else:
            name_y = top + (height - 8 - (len(lines) - 1) * 31) // 2
        for line in lines:
            draw.text((center, name_y), line, font=fonts[24], fill=INK, anchor="mm")
            name_y += 31
        if column == columns - 1:
            top += height
    return panel


def _detail_body(
    item: dict, fonts: dict, artwork: Image.Image | None, gifts: dict[str, Path]
) -> Image.Image:
    """Lay out variable-height gift preferences and affinity unlocks.

    Args:
        item: Neighbor profile from the local guide.
        fonts: Font instances indexed by pixel size.
        artwork: Portrait cropped to its visible pixels.
        gifts: Available local icons for the favorite gift panel.

    Returns:
        Illustrated card body with gift preferences and abilities.
    """
    favorite_panel = _favorite_panel(item["likes"], gifts, fonts)
    sections = []
    for key, heading, accent, tint in (
        ("likes", "喜爱", "#954E45", "#FBEBDE"),
        ("goodwill", "好感", "#476B5B", "#EAF1E7"),
        ("dislikes", "反感", "#715675", "#EFE9F0"),
    ):
        if key == "likes" and favorite_panel is not None:
            continue
        value = "、".join(item[key]) or "资料待补"
        rows = [(line, False) for line in _lines(value, fonts[26], 516)]
        sections.append((heading, rows, accent, tint))
    abilities = []
    for skill in item["abilities"]:
        abilities.extend(
            (line, False)
            for line in _lines(
                f"亲密度 {skill['level']} 级 · {skill['name']}", fonts[26], 516
            )
        )
        if skill["effect"]:
            abilities.extend(
                (line, True) for line in _lines(skill["effect"], fonts[24], 516)
            )
    sections.append(
        ("友邻能力", abilities or [("资料待补", False)], "#665329", "#F6EED9")
    )
    y = 18 if artwork is None else HERO_HEIGHT + 32
    body = Image.new(
        "RGB",
        (
            WIDTH,
            y
            + (favorite_panel.height + 14 if favorite_panel is not None else 0)
            + sum(40 + 38 * len(rows) for _, rows, _, _ in sections),
        ),
        PAPER,
    )
    draw = ImageDraw.Draw(body)
    if artwork is not None:
        art = ImageOps.contain(
            artwork, (WIDTH - 56, HERO_HEIGHT), Image.Resampling.LANCZOS
        )
        body.paste(
            art, ((WIDTH - art.width) // 2, 16 + (HERO_HEIGHT - art.height) // 2), art
        )
    if favorite_panel is not None:
        body.paste(favorite_panel, (23, y))
        y += favorite_panel.height + 14
    for heading, rows, accent, tint in sections:
        bottom = y + 26 + 38 * len(rows)
        draw.rounded_rectangle((23, y, 737, bottom), 19, fill=tint)
        draw.rounded_rectangle((44, y + 21, 50, y + 43), 3, fill=accent)
        draw.text(
            (62, y + 32),
            heading,
            font=fonts[26],
            fill=accent,
            stroke_width=1,
            anchor="lm",
        )
        for i, (line, is_effect) in enumerate(rows):
            draw.text(
                (193, y + 32 + 38 * i),
                line,
                font=fonts[24 if is_effect else 26],
                fill=MUTED if is_effect else INK,
                anchor="lm",
            )
        y = bottom + 14
    return body
