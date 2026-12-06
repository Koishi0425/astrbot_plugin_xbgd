"""Render the neighbor directory and gift guides for QQ."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .cards import ASSETS
from .recipe_cards import _lines

PAPER = "#FFF8EE"
INK = "#3F323A"
MUTED = "#695A60"
PLUM = "#75425F"
WIDTH = 760


def render_neighbor_card(
    entries: list[dict],
    title: str,
    page: int,
    pages: int,
    detail: bool,
    *,
    portraits: dict[str, Path] | None = None,
) -> bytes:
    """Compose one directory page or an individual neighbor's gift guide.

    Args:
        entries: The neighbor to describe or the directory entries on this page.
        title: Directory heading for the current search.
        page: One-based directory page.
        pages: Total number of directory pages.
        detail: Whether to show the first neighbor's preferences and abilities.
        portraits: Available local portrait files keyed by neighbor name.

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
        for size in (22, 24, 26, 34, 42)
    }
    first = entries[0]
    headings = [] if detail else _lines(title or "友邻手册", fonts[42], 570)
    header_height = 87 if detail else 103 + len(headings) * 51
    if detail:
        body = _detail_body(first, fonts)
        portraits_to_draw = [(first, 39, header_height + 23, 216)]
    else:
        body = Image.new("RGB", (WIDTH, 19 + len(entries) * 125), PAPER)
        draw = ImageDraw.Draw(body)
        portraits_to_draw = []
        for index, item in enumerate(entries):
            y = 16 + index * 125
            draw.rounded_rectangle(
                (23, y, 737, y + 112), 18, fill="#FFFDFA", outline="#E1D3CB", width=2
            )
            portraits_to_draw.append((item, 39, header_height + y + 10, 92))
            draw.text(
                (153, y + 36), item["name"], font=fonts[34], fill=INK, anchor="lm"
            )
            summary = " · ".join(filter(None, (item["origin"], item["job"])))
            draw.text((153, y + 80), summary, font=fonts[24], fill=MUTED, anchor="lm")
            if item["birthday"]:
                draw.text(
                    (710, y + 36),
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
    for i, heading in enumerate(headings):
        draw.text(
            (32, 103 + i * 51),
            heading,
            font=fonts[42],
            fill="#FFFCF5",
            stroke_width=1,
            anchor="lm",
        )
    if pages > 1:
        draw.text(
            (718, 100), f"{page} / {pages}", font=fonts[26], fill="#FFDFB3", anchor="rm"
        )
    draw.rectangle((0, header_height - 6, WIDTH, header_height - 1), fill="#E9B584")
    for item, x, y, side in portraits_to_draw:
        draw.rounded_rectangle((x, y, x + side, y + side), side // 4, fill="#EFE3EA")
        path = (portraits or {}).get(item["name"])
        if path:
            try:
                with Image.open(path) as source:
                    art = source.convert("RGBA")
                    bounds = art.getchannel("A").getbbox()
                    if bounds:
                        art = art.crop(bounds)
                        art.thumbnail((side - 6, side - 6), Image.Resampling.LANCZOS)
                        position = (
                            x + (side - art.width) // 2,
                            y + (side - art.height) // 2,
                        )
                        canvas.paste(art, position, art)
                        continue
            except (OSError, ValueError, Image.DecompressionBombError):
                pass
        draw.text(
            (x + side // 2, y + side // 2),
            item["name"][:1],
            font=fonts[42],
            fill=PLUM,
            anchor="mm",
        )
    hint = "xbg攻略 友邻" if detail else f"查看详情 · xbg攻略 友邻 {first['name']}"
    draw.text((34, canvas.height - 28), hint, font=fonts[22], fill=MUTED, anchor="lm")
    output = BytesIO()
    canvas.save(output, format="PNG")
    return output.getvalue()


def _detail_body(item: dict, fonts: dict) -> Image.Image:
    """Lay out variable-height gift preferences and affinity unlocks.

    Args:
        item: Neighbor profile from the local guide.
        fonts: Font instances indexed by pixel size.

    Returns:
        Card body with space reserved for the portrait.
    """
    sections = []
    for key, heading, accent, tint in (
        ("likes", "喜爱", "#954E45", "#FBEBDE"),
        ("goodwill", "好感", "#476B5B", "#EAF1E7"),
        ("dislikes", "反感", "#715675", "#EFE9F0"),
    ):
        value = "、".join(item[key]) or "资料待补"
        rows = [(line, False) for line in _lines(value, fonts[26], 641)]
        sections.append((heading, rows, accent, tint))
    abilities = []
    for skill in item["abilities"]:
        abilities.extend(
            (line, False)
            for line in _lines(
                f"亲密度 {skill['level']} 级 · {skill['name']}", fonts[26], 641
            )
        )
        if skill["effect"]:
            abilities.extend(
                (line, True) for line in _lines(skill["effect"], fonts[24], 627)
            )
    sections.append(
        ("友邻能力", abilities or [("资料待补", False)], "#665329", "#F6EED9")
    )
    y = 263
    body = Image.new(
        "RGB",
        (WIDTH, y + sum(90 + 38 * len(rows) for _, rows, _, _ in sections)),
        PAPER,
    )
    draw = ImageDraw.Draw(body)
    draw.text(
        (287, 83), item["name"], font=fonts[42], fill=INK, stroke_width=1, anchor="lm"
    )
    meta = " · ".join(filter(None, (item["origin"], item["job"])))
    draw.text((289, 145), meta, font=fonts[26], fill=MUTED, anchor="lm")
    if item["birthday"]:
        draw.text(
            (289, 190),
            f"生日 {item['birthday']}",
            font=fonts[24],
            fill=PLUM,
            anchor="lm",
        )
    for heading, rows, accent, tint in sections:
        bottom = y + 76 + 38 * len(rows)
        draw.rounded_rectangle((23, y, 737, bottom), 19, fill=tint)
        draw.rounded_rectangle((45, y + 20, 51, y + 45), 3, fill=accent)
        draw.text(
            (64, y + 32),
            heading,
            font=fonts[26],
            fill=accent,
            stroke_width=1,
            anchor="lm",
        )
        for i, (line, is_effect) in enumerate(rows):
            draw.text(
                (62 if is_effect else 47, y + 78 + 38 * i),
                line,
                font=fonts[24 if is_effect else 26],
                fill=MUTED if is_effect else INK,
                anchor="lm",
            )
        y = bottom + 14
    return body
