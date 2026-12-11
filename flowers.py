"""Resolve flower guide queries against the offline catalogue."""

SNOW_FLOWER_REGION = "沐雪季·禾夏H84区"


class FlowerNotFound(ValueError):
    """An explicit flower lookup found no matching species or cultivar."""

    def __init__(self, term: str, cultivar_only: bool):
        """Keep the search scope for spelling suggestions.

        Args:
            term: Flower name entered by the reader.
            cultivar_only: Whether only named flower colors were requested.
        """
        super().__init__(
            f"鲜花图鉴中没找到「{term}」。发送「xbg攻略 鲜花」可浏览全部花种。"
        )
        self.term = term
        self.cultivar_only = cultivar_only


def find_flowers(query: str, species: list[dict]) -> tuple[list[dict], str, str] | None:
    """Find a catalogue, a species, or one named cultivar.

    Args:
        query: Guide command with the prefix and page number removed.
        species: Flower species with their cultivars and acquisition records.

    Returns:
        Matched species, the display title and an optional cultivar name.
        Returns None for commands belonging to other guide sections.

    Raises:
        ValueError: If an explicit flower query needs clarification.
    """
    words = query.split()
    explicit = bool(
        words and words[0] in {"鲜花", "鲜花图鉴", "花卉", "花卉图鉴", "花"}
    )
    if explicit:
        words.pop(0)
    cultivar_only = bool(words and words[0] == "花色")
    if cultivar_only:
        words.pop(0)
    term = "".join(words)
    if not term:
        if cultivar_only:
            raise ValueError(
                "请在「花色」后输入完整花名，例如「xbg攻略 花色 黑绒月季」。"
            )
        return (species, "鲜花图鉴", "") if explicit else None

    if (
        explicit
        and not cultivar_only
        and term.upper()
        in {
            "沐雪季",
            "沐雪季星海",
            "H84",
            "H84区",
            "禾夏H84",
            "禾夏H84区",
            SNOW_FLOWER_REGION,
        }
    ):
        matches = [
            item
            for item in species
            if any(site["region"] == SNOW_FLOWER_REGION for site in item["locations"])
        ]
        matches.sort(key=lambda item: item.get("season") != "沐雪季")
        return matches, SNOW_FLOWER_REGION, ""

    for group in ("禾夏初始花种", "塔法初始花种", "星海花"):
        if not cultivar_only and (
            term in {group, group.removesuffix("花种")}
            or (explicit and term == group[:2])
        ):
            return [item for item in species if item["origin"] == group], group, ""
    for item in species:
        if not cultivar_only and term == item["name"]:
            return [item], term, ""
        if any(term == flower["name"] for flower in item["flowers"]):
            return [item], term, term
    if not explicit and not cultivar_only:
        return None

    candidates = [
        (item, flower["name"])
        for item in species
        for flower in item["flowers"]
        if term in flower["name"]
        or any(
            term in {color + item["name"], item["name"] + color}
            for color in flower["color"].split(",")
        )
    ]
    if len(candidates) == 1:
        item, name = candidates[0]
        return [item], name, name
    if candidates:
        names = "、".join(name for _, name in candidates)
        raise ValueError(
            f"找到多个花色：{names}。请发送「xbg攻略 花色 完整花名」选一个。"
        )
    raise FlowerNotFound(term, cultivar_only)
