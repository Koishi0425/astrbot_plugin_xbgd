"""Find plausible catalogue names from misspellings, fragments and Mandarin pinyin."""

import json
import unicodedata
from collections import Counter
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).parent / "data" / "name-pronunciations.json"
_PINYIN = {
    char: syllable
    for syllable, chars in json.loads(_DATA.read_text("utf-8"))["readings"].items()
    for char in chars
}


@lru_cache(maxsize=2048)
def _spelling(name: str) -> tuple[str, str]:
    """Normalize spaces, Latin case and tone marks, retaining the Chinese spelling.

    Args:
        name: Player input or a searchable catalogue name.

    Returns:
        Search text and its unspaced pinyin, using v for umlaut-u.
    """
    decomposed = unicodedata.normalize("NFKD", name.casefold()).replace("u\u0308", "v")
    text = "".join(char for char in decomposed if char.isalnum())
    # These characters have a different primary reading in Unihan than in the game names.
    reading = (
        text.replace("薄荷", "bohe")
        .replace("靓仔", "liangzai")
        .replace("长", "chang")
        .replace("蛤蟆", "hama")
        .replace("蛤", "ge")
    )
    return text, "".join(_PINYIN.get(char, char) for char in reading)


def _distance(left: str, right: str, limit: int) -> int:
    """Count edits up to a limit, including swaps of neighboring characters.

    Args:
        left: First spelling.
        right: Second spelling.
        limit: Largest useful edit distance.

    Returns:
        Distance for matches inside the limit, otherwise limit plus one.
    """
    if abs(len(left) - len(right)) > limit:
        return limit + 1
    previous = list(range(len(right) + 1))
    earlier = previous
    for i, char in enumerate(left, 1):
        row = [i]
        for j, other in enumerate(right, 1):
            value = min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (char != other))
            if i > 1 and j > 1 and char == right[j - 2] and other == left[i - 2]:
                value = min(value, earlier[j - 2] + 1)
            row.append(value)
        if min(row) > limit:
            return limit + 1
        earlier, previous = previous, row
    return min(previous[-1], limit + 1)


def suggest_names(query: str, entries: Iterable[tuple[str, str]]) -> list[str]:
    """Rank up to five distinct guide entries for a failed name lookup.

    Args:
        query: Search term, with command and filters already removed.
        entries: Searchable names or aliases paired with caller-defined result keys.
            The caller supplies only entries allowed by the active filters.

    Returns:
        Result keys ordered by match strength, preserving input order for ties.
    """
    if len(query) > 100:
        return []
    term, sound = _spelling(query)
    if len(term) < 2:
        return []
    names = [(key, *_spelling(name)) for name, key in entries if name]
    # One shared character in a two-character name is only useful if distinctive.
    counts = (
        Counter(char for _, name, _ in names for char in set(name))
        if len(term) == 2
        else {}
    )
    ranks = {}
    for key, name, pinyin in names:
        if not name:
            continue
        if term == name:
            rank = (0, 0, 0)
        elif sound == pinyin:
            rank = (1, 0, abs(len(term) - len(name)))
        elif not term.isascii() and term in name:
            rank = (2, len(name) - len(term), name.index(term))
        else:
            rank = None
            max_edits = 2 if min(len(term), len(name)) >= 5 else 1
            if not term.isascii() and abs(len(term) - len(name)) <= max_edits:
                edits = _distance(term, name, max_edits)
                weak_pair = len(term) == len(name) == 2 and all(
                    counts[c] > 5 or c in "鱼花蟹虾虫汤茶饭色"
                    for c in set(term).intersection(name)
                )
                if edits <= max_edits and (not weak_pair or term == name[::-1]):
                    rank = (
                        3,
                        edits / max(len(term), len(name)),
                        abs(len(term) - len(name)),
                    )
            if rank is None and len(sound) >= 5 and abs(len(sound) - len(pinyin)) <= 1:
                if _distance(sound, pinyin, 1) <= 1:
                    rank = (4, 1 / len(sound), abs(len(sound) - len(pinyin)))
            if rank is None:
                continue
        if key not in ranks or rank < ranks[key]:
            ranks[key] = rank
    return sorted(ranks, key=ranks.get)[:5]
