"""Read a product's own size from listing attributes, or admit that it is unknown."""

from __future__ import annotations

import re
from dataclasses import dataclass

from furniture_ai.studio.programs import CATEGORIES

_NUMBER = r"\d+(?:\.\d+)?"
_UNITS = {
    "mm": 0.1, "millimeter": 0.1, "millimeters": 0.1,
    "cm": 1.0, "centimeter": 1.0, "centimeters": 1.0,
    "m": 100.0, "meter": 100.0, "meters": 100.0,
    "inch": 2.54, "inches": 2.54, "in": 2.54, '"': 2.54, "″": 2.54,
}
_UNIT = re.compile(
    r"(?<![a-z])(millimeters?|centimeters?|meters?|inch(?:es)?|mm|cm|in|m)(?![a-z])|[\"″]"
)
_SIZE_NAME = re.compile(r"\b(size|sizes|dimension|dimensions|measurements?)\b")
# The shipping carton is not the furniture, and a mattress size is not the bed frame.
_NOT_PRODUCT = re.compile(r"pack|carton|box|ship|mattress|seat|screen|drawer|tolerance|moq")
_TRIPLE = re.compile(
    rf"([lwdh]?)\s*[:=]?\s*({_NUMBER})\s*([a-z\"″]*)\s*[x*×]\s*"
    rf"([lwdh]?)\s*[:=]?\s*({_NUMBER})\s*([a-z\"″]*)\s*[x*×]\s*"
    rf"([lwdh]?)\s*[:=]?\s*({_NUMBER})\s*([a-z\"″]*)"
)


@dataclass(frozen=True)
class ParsedSize:
    width_cm: float
    depth_cm: float
    height_cm: float | None
    raw: str


def plausible(category: str, width: float, depth: float) -> bool:
    spec = CATEGORIES[category]
    return (
        spec.width_range[0] <= width <= spec.width_range[1]
        and spec.depth_range[0] <= depth <= spec.depth_range[1]
    )


def _label(prefix: str, suffix: str) -> str:
    if prefix:
        return prefix
    return suffix if suffix in {"l", "w", "d", "h"} else ""


def parse_size(text: str, category: str) -> ParsedSize | None:
    """Parse ``L*W*H`` text. Requires an explicit unit and a plausible footprint."""
    lowered = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text.lower()).replace(",", " ")
    match = _TRIPLE.search(lowered)
    if match is None:
        return None
    units = {_UNITS[found.group(0)] for found in _UNIT.finditer(lowered)}
    if len(units) != 1:
        return None
    factor = units.pop()
    groups = match.groups()
    values = [float(groups[i]) * factor for i in (1, 4, 7)]
    labels = [_label(groups[i], groups[i + 2].strip()) for i in (0, 3, 6)]

    if all(labels):
        named = dict(zip(labels, values, strict=True))
        if len(named) != 3 or "h" not in named:
            return None
        height = named.pop("h")
        sides = list(named.values())
    elif any(labels):
        return None
    else:
        sides, height = values[:2], values[2]
    small, large = sorted(sides)
    if CATEGORIES[category].short_side_is_width:
        width, depth = small, large
    else:
        width, depth = large, small
    if not plausible(category, width, depth) or not 5 <= height <= 320:
        return None
    return ParsedSize(round(width, 1), round(depth, 1), round(height, 1), text.strip()[:200])


def size_from_attributes(
    attributes: list[tuple[str, str]], category: str
) -> ParsedSize | None:
    """Return a size only when the listing states exactly one for the product itself."""
    found: list[ParsedSize] = []
    for name, value in attributes:
        lowered = name.lower()
        if not _SIZE_NAME.search(lowered) or _NOT_PRODUCT.search(lowered):
            continue
        # Several sizes in one value means the buyer still has to pick a variant.
        if len(_TRIPLE.findall(value.lower())) != 1:
            continue
        parsed = parse_size(value, category)
        if parsed is not None:
            found.append(parsed)
    footprints = {(size.width_cm, size.depth_cm) for size in found}
    return found[0] if len(footprints) == 1 else None


def names_other_part(text: str) -> bool:
    """True when nearby words tie a size to the carton or a component."""
    return _NOT_PRODUCT.search(text.lower()) is not None
