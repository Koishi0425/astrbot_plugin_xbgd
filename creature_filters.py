"""Collection-condition filters for the creature catalogue."""

import re

UNRESTRICTED = {
    "region": "各星球",
    "season": "全年",
    "time": "全天",
    "weather": "任意天气",
}
ALIASES = {
    "春季": "春",
    "春天": "春",
    "夏季": "夏",
    "夏天": "夏",
    "秋季": "秋",
    "秋天": "秋",
    "冬季": "冬",
    "冬天": "冬",
    "晚上": "夜晚",
    "夜间": "夜晚",
    "下雨": "雨天",
    "下雪": "雪天",
    "禾夏": "禾夏星球",
    "塔法": "塔法星球",
    "H83": "禾夏 H83 区星屿",
    "H84": "禾夏 H84 区星屿",
    "T31": "塔法 T31 区星屿",
    "全地区": "各星球",
}
FILTER_HELP = (
    "生物筛选 · 用空格组合条件\n"
    "类别：鱼、虫、海产（也可选全部生物）\n"
    "地区：禾夏星球、塔法星球、H83、H84、T31 等\n"
    "沐雪季：发「xbg攻略 鱼 沐雪季」查活动鱼，也可加 H84 星屿名\n"
    "栖息地：河流、草地、潮汐带、近海等\n"
    "季节：春、夏、秋、冬　时段：白天、夜晚\n"
    "天气：晴天、雨天、雪天　稀有度：白色、紫色、金色\n"
    "示例：xbg攻略 海产 潮汐带 冬 夜晚\n"
    "默认包含相应条件不限的生物。只看雨天限定可发「xbg攻略 生物 限定:雨天」。"
)


def apply_conditions(records, tokens, vocabulary, defaults=None):
    """Select matching creatures and separate any remaining name keywords.

    Args:
        records: Creatures already restricted to the requested category.
        tokens: Words following the category in the user's query.
        vocabulary: Mapping of compact condition labels to catalogue fields.
        defaults: Exact matches for fields that the reader did not specify.

    Returns:
        Matching records, remaining name tokens, and the display labels.
    """
    query = re.sub(
        r"(禾夏\s*H8[34]|塔法\s*T31)\s*区星屿",
        lambda m: m[0].replace(" ", ""),
        " ".join(tokens),
        flags=re.I,
    )
    filters = {}
    names = []
    labels = []
    for token in query.split():
        value = token.replace("：", ":")
        strict = value.startswith("限定:") or value.endswith("限定")
        value = value.removeprefix("限定:").removesuffix("限定")
        normalized = ALIASES.get(value.upper(), value).replace(" ", "").upper()
        field = vocabulary.get(normalized)
        if not field:
            names.append(token)
            continue
        filters.setdefault(field, []).append((normalized, strict))
        labels.append(token)

    for field, value in (defaults or {}).items():
        filters.setdefault(field, [(value, True)])
    for field, choices in filters.items():
        selected = []
        for record in records:
            if field == "islands":
                values = record.get("islands", [])
            elif field == "event":
                values = [record.get("event", "常驻")]
            else:
                values = record[field] if field == "season" else [record[field]]
            values = {v.replace(" ", "").upper() for v in values}
            if any(
                v in values or (not strict and UNRESTRICTED.get(field) in values)
                for v, strict in choices
            ):
                selected.append(record)
        records = selected
    return records, names, labels
