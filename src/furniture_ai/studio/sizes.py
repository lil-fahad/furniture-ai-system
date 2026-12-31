"""Read a product's own size from listing attributes, or admit that it is unknown."""

from __future__ import annotations

import html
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


# --- free text, as shops write it -------------------------------------------
_WORDS = {
    "l": "l", "length": "l", "long": "l", "الطول": "l",
    "w": "w", "width": "w", "wide": "w", "العرض": "w",
    "d": "d", "depth": "d", "deep": "d", "العمق": "d",
    "h": "h", "height": "h", "high": "h", "tall": "h", "الارتفاع": "h",
}
_NAME = "|".join(sorted(_WORDS, key=len, reverse=True))
_MEASURE = r"millimeters?|centimeters?|inch(?:es)?|mm|cm|in|سم|\"|m(?![a-z])"
_PART = (
    rf"(?:({_NAME})\s*[:=]?\s*)?({_NUMBER})\s*(?:({_MEASURE})(?:(?<=\")|(?![a-wyz])))?"
    rf"\s*\(?(?:({_NAME})(?![a-wyz]))?\)?"
)
_FREE_TRIPLE = re.compile(rf"(?<![\d.a-z]){_PART}\s*x\s*{_PART}\s*x\s*{_PART}")
_NAMED_SIDE = re.compile(
    rf"^\W*(?:overall|total|product)?\s*(width|length|depth|height|العرض|الطول|العمق|الارتفاع)"
    rf"\s*[:=-]\s*({_NUMBER})\s*({_MEASURE})"
)


def _factor(unit: str) -> float:
    return 1.0 if unit == "سم" else _UNITS[unit]


# A round piece states its diameter and height: "Ø 40 x H 155 cm", "Dia 40cm x H 155cm".
_ROUND = re.compile(
    rf"(?:[øö∅]|(?<![a-z])d(?:ia(?:m(?:eter|ètre)?)?)?\.?)\s*[:=]?\s*({_NUMBER})\s*({_MEASURE})?"
    rf"[^\dx]{{0,14}}x\s*h(?:eight)?\.?\s*[:=]?\s*({_NUMBER})\s*({_MEASURE})"
)
_PAIR = re.compile(
    rf"(?<![\d.x])({_NUMBER})\s*({_MEASURE})?\s*([wlh]\b)?\s*x\s*({_NUMBER})\s*({_MEASURE})?"
    rf"(?!\s*x|[\d.])"
)
_FEET_PAIR = re.compile(
    r"(\d{1,2})\s*(?:'|ft)\s*(\d{1,2})?\s*\"?\s*x\s*(\d{1,2})\s*(?:'|ft)\s*(\d{1,2})?"
)
_ART_DEPTH_CM = 3.0


def _flat(line: str, category: str) -> list[ParsedSize]:
    """Rugs and pictures state two numbers: the sides that are seen."""
    pairs = [
        (float(a) * 30.48 + float(b or 0) * 2.54, float(c) * 30.48 + float(d or 0) * 2.54, raw)
        for a, b, c, d, raw in (
            (*match.groups(), match.group(0)) for match in _FEET_PAIR.finditer(line)
        )
    ]
    for match in _PAIR.finditer(line):
        first, unit, name, second, last = match.groups()
        if name == "h":
            first, unit, second, last = second, last or unit, first, unit or last
        # Rugs of 100 or more are always in centimetres, also when the shop leaves that out.
        assumed = "cm" if category == "rug" and min(float(first), float(second)) >= 80 else None
        measure = last or unit or assumed
        if measure:
            pairs.append((
                float(first) * _factor(unit or measure), float(second) * _factor(measure),
                match.group(0),
            ))
    found = []
    for first, second, raw in pairs:
        if category == "rug":
            size = _footprint((first, second), None, category, raw)
        elif plausible(category, first, _ART_DEPTH_CM) and 25 <= second <= 160:
            size = ParsedSize(round(first, 1), _ART_DEPTH_CM, round(second, 1), raw.strip()[:200])
        else:
            size = None
        if size:
            found.append(size)
    return found


def _rounds(line: str, category: str) -> list[ParsedSize]:
    found = []
    for match in _ROUND.finditer(line):
        across, unit, height, last = match.groups()
        size = _footprint(
            (float(across) * _factor(unit or last),) * 2,
            float(height) * _factor(last), category, match.group(0),
        )
        if size:
            found.append(size)
    return found


def usual_size(title: str, category: str) -> ParsedSize | None:
    """The usual size for pieces that hardly differ, with the height when the title has it."""
    usual = CATEGORIES[category].usual_size
    if usual is None:
        return None
    width, depth, height = usual
    if category == "plant":
        stated = re.search(rf"({_NUMBER})\s*({_MEASURE})", title.lower())
        tall = float(stated.group(1)) * _factor(stated.group(2)) if stated else height
        if not 60 <= tall <= 230:
            tall = height
        width = depth = round(tall / 3, 1)
        height = tall
    return ParsedSize(width, depth, round(height, 1), "")


def _footprint(
    sides: tuple[float, float], height: float | None, category: str, raw: str
) -> ParsedSize | None:
    small, large = sorted(sides)
    narrow_first = CATEGORIES[category].short_side_is_width
    width, depth = (small, large) if narrow_first else (large, small)
    if not plausible(category, width, depth) or (height is not None and not 5 <= height <= 320):
        return None
    return ParsedSize(
        round(width, 1), round(depth, 1), round(height, 1) if height else None, raw.strip()[:200]
    )


def _triples(line: str, category: str) -> list[ParsedSize]:
    found = []
    for match in _FREE_TRIPLE.finditer(line):
        # "3 seater" describes the sofa; "seat" describes a part of it.
        before = line[max(0, match.start() - 40):match.start()]
        if names_other_part(re.sub(r"seaters?", "", before)):
            continue
        groups = match.groups()
        units = [groups[i] for i in (2, 6, 10)]
        if units[2] is None:
            continue
        values = [
            float(groups[i]) * _factor(unit or units[2])
            for i, unit in zip((1, 5, 9), units, strict=True)
        ]
        names = [_WORDS.get(groups[i] or groups[i + 3] or "") for i in (0, 4, 8)]
        if any(names) and (names.count("h") != 1 or len(set(names)) != 3):
            continue
        height = values.pop(names.index("h") if "h" in names else 2)
        size = _footprint((values[0], values[1]), height, category, match.group(0))
        if size:
            found.append(size)
    return found


def _sizes(line: str, category: str) -> list[ParsedSize]:
    if category in {"rug", "wall_art"}:
        return _flat(line, category)
    return _triples(line, category) or _rounds(line, category)


def size_from_text(title: str, description: str, category: str) -> ParsedSize | None:
    """The one size a shop page states. Several different sizes means the buyer must pick."""

    def lines(text: str) -> list[str]:
        text = html.unescape(re.sub(r"<[^>]+>", "\n", text)).lower()
        text = re.sub(r"[″”“]|\'\'", '"', text)
        text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", re.sub(r"[×*]", "x", text))
        return [" ".join(line.split()) for line in re.split(r"[\n;•|]", text) if line.strip()]

    in_title = [size for line in lines(title) for size in _sizes(line, category)]
    body = lines(description)
    everywhere = in_title or [size for line in body for size in _sizes(line, category)]
    if not everywhere and category not in {"rug", "wall_art"}:
        sides: dict[str, set[float]] = {}
        for line in body:
            match = _NAMED_SIDE.match(line)
            if match:
                name = _WORDS[match.group(1)]
                sides.setdefault(name, set()).add(
                    float(match.group(2)) * _factor(match.group(3))
                )
        if any(len(values) > 1 for values in sides.values()):
            return None
        single = {name: values.pop() for name, values in sides.items()}
        height = single.pop("h", None)
        if len(single) != 2:
            return None
        first, second = single.values()
        raw = f"{first:g} x {second:g} cm"
        return _footprint((first, second), height, category, raw)

    def same(a: ParsedSize, b: ParsedSize) -> bool:
        # The same size repeated in inches and centimetres differs by rounding.
        near = 3 if category not in {"rug", "wall_art"} else 9
        return (
            abs(a.width_cm - b.width_cm) <= near
            and abs(a.depth_cm - b.depth_cm) <= near
            and (category != "wall_art" or abs((a.height_cm or 0) - (b.height_cm or 0)) <= near)
        )

    if not everywhere:
        return None
    if all(same(everywhere[0], other) for other in everywhere):
        return everywhere[0]
    # The variant on sale often names its own length, such as "180cm".
    stated = {
        round(float(number) * _factor(unit))
        for line in lines(title)
        for number, unit in re.findall(rf"({_NUMBER})\s*({_MEASURE})", line)
    }
    named = [size for size in everywhere if any(abs(size.width_cm - s) <= 2 for s in stated)]
    if named and all(same(named[0], other) for other in named):
        return named[0]
    return None
