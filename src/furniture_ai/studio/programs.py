"""What each room needs, and which sizes are sensible to look for.

The sizes below are planning envelopes, not products. They are used only when no
real product with a confirmed size fits, and are always reported as unsourced.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# The riyal has been pegged to the dollar at this rate since 1986.
SAR_PER_USD = 3.75

Relation = Literal[
    "wall", "opposite", "front", "side", "around", "beside_front", "center",
    "wing", "under", "above", "corner",
]
# Rugs lie under furniture and pictures hang above it, so neither takes up floor.
Layer = Literal["solid", "floor", "wall"]


@dataclass(frozen=True)
class Category:
    label_ar: str
    search_query: str
    # Accepted width/depth in cm; anything outside is treated as a misread size.
    width_range: tuple[float, float]
    depth_range: tuple[float, float]
    height_cm: float
    # For beds the short side of the footprint is the headboard side.
    short_side_is_width: bool = False
    # Which of the home's two shared tones the piece should match.
    finish: Literal["wood", "textile", ""] = ""
    # The usual size of pieces that hardly differ, for shops that state none. Always
    # labelled as an estimate.
    usual_size: tuple[float, float, float] | None = None
    # A plainer search when the first finds nothing with a size.
    second_query: str = ""
    # Dearer pieces are offered only when nothing under this price suits.
    sensible_usd: float = 1000


CATEGORIES: dict[str, Category] = {
    "sofa": Category(
        "كنبة",
        "living room fabric sofa",
        (110, 420),
        (65, 220),
        85,
        finish="textile",
        second_query="3 seater sofa",
        sensible_usd=2000,
    ),
    "armchair": Category(
        "كرسي مفرد",
        "accent armchair living room",
        (50, 125),
        (50, 125),
        85,
        finish="textile",
        sensible_usd=600,
    ),
    "coffee_table": Category(
        "طاولة وسط",
        "modern coffee table",
        (40, 180),
        (30, 120),
        42,
        finish="wood",
        sensible_usd=500,
    ),
    "tv_stand": Category(
        "طاولة تلفزيون",
        "modern tv stand cabinet",
        (80, 320),
        (25, 65),
        50,
        finish="wood",
        sensible_usd=700,
    ),
    "majlis_sofa": Category(
        "جلسة مجلس",
        "arabic majlis sofa",
        (120, 450),
        (55, 120),
        75,
        finish="textile",
        second_query="straight 3 seater fabric sofa",
        sensible_usd=2000,
    ),
    "bed": Category(
        "سرير",
        "upholstered bed frame",
        (90, 230),
        (185, 250),
        110,
        True,
        finish="textile",
        sensible_usd=1500,
    ),
    "nightstand": Category(
        "كومودينو", "bedroom nightstand", (30, 80), (25, 60), 52, finish="wood", sensible_usd=250
    ),
    "wardrobe": Category(
        "دولاب ملابس",
        "bedroom wardrobe closet",
        (60, 400),
        (35, 75),
        220,
        finish="wood",
        sensible_usd=1300,
    ),
    "dresser": Category(
        "تسريحة", "bedroom dresser table", (60, 200), (30, 65), 80, finish="wood", sensible_usd=700
    ),
    "dining_table": Category(
        "طاولة طعام", "dining table", (70, 320), (60, 160), 75, finish="wood", sensible_usd=1300
    ),
    "dining_chair": Category(
        "كرسي طعام",
        "dining chair",
        (38, 75),
        (38, 75),
        88,
        finish="textile",
        usual_size=(48, 55, 85),
        sensible_usd=300,
    ),
    "desk": Category(
        "مكتب", "home office desk", (70, 240), (40, 110), 75, finish="wood", sensible_usd=700
    ),
    "office_chair": Category(
        "كرسي مكتب",
        "ergonomic office chair",
        (45, 85),
        (45, 85),
        110,
        usual_size=(65, 65, 115),
        sensible_usd=500,
    ),
    "bookcase": Category(
        "مكتبة",
        "home bookcase bookshelf",
        (40, 300),
        (20, 60),
        190,
        finish="wood",
        sensible_usd=600,
    ),
    "bathroom_vanity": Category(
        "مغسلة بخزانة", "bathroom vanity cabinet", (40, 220), (30, 65), 85, sensible_usd=900
    ),
    "console_table": Category(
        "كونسول مدخل",
        "entryway console table",
        (60, 200),
        (20, 50),
        80,
        finish="wood",
        sensible_usd=500,
    ),
    "storage_cabinet": Category(
        "خزانة تخزين", "storage cabinet", (40, 300), (25, 70), 190, finish="wood", sensible_usd=600
    ),
    "sideboard": Category(
        "بوفيه",
        "sideboard buffet cabinet dining room",
        (80, 240),
        (28, 60),
        82,
        finish="wood",
        sensible_usd=900,
    ),
    "rug": Category(
        "سجادة", "area rug 200x300 cm", (120, 500), (80, 400), 1, finish="textile",
        second_query="large area rug 240x340 cm 200x290 cm", sensible_usd=600
    ),
    "side_table": Category(
        "طاولة جانبية",
        "round side table end table",
        (28, 75),
        (28, 75),
        52,
        finish="wood",
        sensible_usd=250,
    ),
    "floor_lamp": Category(
        "مصباح أرضي",
        "floor lamp living room",
        (15, 75),
        (15, 75),
        155,
        usual_size=(40, 40, 155),
        sensible_usd=250,
    ),
    "wall_art": Category(
        "لوحة جدارية", "framed wall art 100x70 cm", (40, 200), (1, 12), 70, sensible_usd=200
    ),
    "plant": Category(
        "نبتة صناعية",
        "artificial olive tree potted 150cm",
        (15, 100),
        (15, 100),
        150,
        usual_size=(50, 50, 150),
        sensible_usd=200,
    ),
}


@dataclass(frozen=True)
class Style:
    """A ready design direction: what to search for, and how the room is finished."""

    label_ar: str
    search_words: str
    wall: str
    floor: str
    textile: str
    wood: str
    metal: str
    # How the room picture is described to the image model.
    look: str
    # Colour words for listings that come with a 3D model.
    model_wood: str
    model_textile: str
    # Words for pieces where the general words would find the wrong thing.
    searches: tuple[tuple[str, str], ...] = ()


STYLES: dict[str, Style] = {
    "modern_warm": Style(
        "مودرن دافئ", "modern beige", "#efe7da", "#c9a57b", "#d9c8ae", "#a9774a", "#3a3632",
        "warm modern interior, beige and cream textiles, light oak wood, soft daylight",
        "oak effect", "beige",
    ),
    "arabic": Style(
        "عربي أصيل", "arabic traditional", "#efe2cb", "#b98a5c", "#8c2f2b", "#6b3f23", "#b08a3e",
        "elegant Arabic majlis interior, deep red and sand textiles, carved dark wood, "
        "brass details, geometric pattern rug, warm lamp light",
        "brown", "red-brown",
        (("coffee_table", "carved wood moroccan coffee table"),
         ("console_table", "carved wood console table"),
         ("tv_stand", "dark wood tv stand cabinet"),
         ("sofa", "arabic majlis sofa")),
    ),
    "japandi": Style(
        "ياباني هادئ", "japandi wood", "#f1eee7", "#d3b78f", "#e4ddd0", "#c29a68", "#2f2f2d",
        "calm Japandi interior, natural light wood, linen textiles, low furniture",
        "oak", "light beige",
    ),
    "classic": Style(
        "كلاسيك فاخر", "classic luxury", "#ece6dc", "#8f6a48", "#b9a27f", "#5b3822", "#b59248",
        "classic luxury interior, wall mouldings, velvet textiles, dark wood, gold details",
        "dark brown", "dark beige",
    ),
    "industrial": Style(
        "صناعي", "industrial wood metal", "#cfcac3", "#8a6d52", "#7c6a58", "#7b5535", "#26282a",
        "industrial loft interior, dark metal frames, rustic wood, leather, textured plaster walls",
        "black-brown", "dark grey",
    ),
    "minimal": Style(
        "بسيط أبيض", "minimalist white", "#f6f6f3", "#d8d2c7", "#dcdfdd", "#cdb492", "#8b9093",
        "bright minimalist interior, white walls, pale wood, light grey textiles",
        "white", "light grey",
    ),
}


# IKEA listings are the ones that nearly always carry a 3D file of the product itself.
_MODEL_NAMES = {
    "sofa": "3-seat sofa", "armchair": "armchair", "coffee_table": "coffee table",
    "tv_stand": "TV bench", "majlis_sofa": "3-seat sofa",
    "bed": "upholstered bed frame 160x200", "nightstand": "bedside table",
    "wardrobe": "wardrobe", "dresser": "chest of drawers", "dining_table": "dining table",
    "dining_chair": "chair", "desk": "desk", "office_chair": "office chair",
    "bookcase": "bookcase", "bathroom_vanity": "wash-stand with drawers",
    "console_table": "VITTSJÖ laptop table", "storage_cabinet": "cabinet with doors",
    "sideboard": "sideboard", "rug": "rug 200x300", "side_table": "side table",
    "floor_lamp": "floor lamp", "wall_art": "PJÄTTERYD picture",
    "plant": "FEJKA artificial potted plant 21 cm",
}


def serves(product_category: str, category: str) -> bool:
    """A long sofa also furnishes a majlis; every other piece has one use."""
    return product_category == category or (product_category, category) == ("sofa", "majlis_sofa")


def model_words(category: str, style: str = "") -> str:
    """A search aimed at listings that include the shop's own 3D model."""
    name = _MODEL_NAMES.get(category, CATEGORIES[category].search_query)
    preset = STYLES.get(style)
    if preset is None:
        return " ".join(f"IKEA {name} {style}".split())
    finish = CATEGORIES[category].finish
    color = {"wood": preset.model_wood, "textile": preset.model_textile}.get(finish, "")
    return " ".join(f"IKEA {name} {color}".split())


def search_words(category: str, style: str = "") -> str:
    """One search phrase for a piece, in a ready style or the person's own words."""
    preset = STYLES.get(style)
    if preset is None:
        return " ".join(f"{style} {CATEGORIES[category].search_query}".split())
    if category == "plant":
        return CATEGORIES[category].search_query
    return dict(preset.searches).get(category) or (
        f"{preset.search_words} {CATEGORIES[category].search_query}"
    )


@dataclass(frozen=True)
class Slot:
    key: str
    category: str
    relation: Relation
    sizes: tuple[tuple[float, float], ...]
    anchor: str | None = None
    count: int = 1
    required: bool = True
    gap: float = 0
    # Free floor needed in front of the piece to use it.
    front_clear: float = 60
    min_area_m2: float = 0
    # Pieces in one group are used together, so they may share front space.
    group: str = ""
    prefer: Literal["middle", "corner"] = "middle"
    avoid_windows: bool = False
    layer: Layer = "solid"
    # Finishing touches: placed last, and the first thing to go when money is short.
    decor: bool = False


def _rug(anchor: str, *sizes: tuple[float, float]) -> Slot:
    return Slot("rug", "rug", "under", sizes, anchor=anchor, required=False, front_clear=0,
                layer="floor", decor=True)


def _art(anchor: str, *sizes: tuple[float, float]) -> Slot:
    return Slot("wall_art", "wall_art", "above", sizes, anchor=anchor, required=False,
                front_clear=0, layer="wall", decor=True)


def _corner(category: str, size: float, anchor: str | None = None, min_area: float = 10) -> Slot:
    return Slot(category, category, "corner", ((size, size),), anchor=anchor, required=False,
                front_clear=0, group="decor", min_area_m2=min_area, decor=True)


_LIVING = (
    Slot("sofa", "sofa", "wall", ((240, 95), (210, 90), (180, 85), (150, 80)),
         front_clear=75, group="seating"),
    Slot("tv_stand", "tv_stand", "opposite", ((180, 40), (150, 40), (120, 38)),
         anchor="sofa", front_clear=50, group="tv", avoid_windows=True),
    Slot("coffee_table", "coffee_table", "front", ((110, 60), (90, 50), (60, 45)),
         anchor="sofa", gap=40, front_clear=0, group="seating"),
    Slot("armchair", "armchair", "beside_front", ((80, 80), (70, 70)), anchor="coffee_table",
         count=2, required=False, gap=45, front_clear=0, group="seating", min_area_m2=16),
    _rug("sofa", (300, 200), (240, 170), (200, 140), (160, 120)),
    Slot("side_table", "side_table", "side", ((45, 45), (35, 35)), anchor="sofa", gap=5,
         required=False, front_clear=0, group="seating", min_area_m2=14, decor=True),
    _corner("floor_lamp", 40, "sofa"),
    _art("sofa", (120, 4), (90, 4), (60, 4)),
    _corner("plant", 50, "tv_stand", 14),
)

ROOM_PROGRAMS: dict[str, tuple[Slot, ...]] = {
    "living_room": _LIVING,
    "majlis": (
        Slot("majlis_main", "majlis_sofa", "wall", ((300, 80), (240, 80), (180, 75)),
             front_clear=70, group="seating"),
        Slot("coffee_table", "coffee_table", "front", ((110, 60), (90, 50), (60, 45)),
             anchor="majlis_main", gap=45, front_clear=0, group="seating"),
        Slot("majlis_second", "majlis_sofa", "wing", ((240, 80), (180, 75), (140, 75)),
             anchor="majlis_main", front_clear=60, group="seating"),
        Slot("majlis_third", "majlis_sofa", "wing", ((240, 80), (180, 75), (140, 75)),
             anchor="majlis_main", required=False, front_clear=60, group="seating",
             min_area_m2=18),
        Slot("console", "console_table", "wall", ((120, 35), (90, 30)),
             required=False, front_clear=60, group="console", min_area_m2=22, prefer="corner"),
        _rug("coffee_table", (300, 200), (240, 170), (200, 140), (160, 120)),
        _art("majlis_main", (120, 4), (90, 4), (60, 4)),
        _corner("floor_lamp", 40, "majlis_main"),
        _corner("plant", 50, None, 18),
    ),
    "bedroom": (
        Slot("bed", "bed", "wall", ((180, 210), (160, 210), (140, 205), (120, 205)),
             front_clear=65, group="bed"),
        Slot("nightstand", "nightstand", "side", ((50, 40), (40, 35)), anchor="bed",
             count=2, gap=4, front_clear=35, group="bed"),
        Slot("wardrobe", "wardrobe", "wall", ((240, 60), (180, 60), (120, 60), (90, 55)),
             front_clear=70, group="wardrobe", prefer="corner", avoid_windows=True),
        Slot("dresser", "dresser", "wall", ((120, 45), (90, 40)), required=False,
             front_clear=65, group="dresser", min_area_m2=15),
        _rug("bed", (300, 200), (240, 170), (200, 140)),
        _art("bed", (120, 4), (90, 4), (60, 4)),
        _corner("floor_lamp", 40, "wardrobe", 14),
        _corner("plant", 50, None, 16),
    ),
    "kids_room": (
        Slot("bed", "bed", "wall", ((120, 205), (100, 200), (90, 195)),
             front_clear=40, group="bed", prefer="corner"),
        Slot("wardrobe", "wardrobe", "wall", ((180, 60), (120, 60), (90, 55)),
             front_clear=70, group="wardrobe", prefer="corner", avoid_windows=True),
        Slot("desk", "desk", "wall", ((120, 60), (100, 55), (80, 50)),
             front_clear=75, group="desk"),
        Slot("chair", "office_chair", "front", ((55, 55), (50, 50)), anchor="desk",
             gap=5, front_clear=0, group="desk"),
        _rug("bed", (200, 140), (160, 120)),
        _art("bed", (70, 4), (50, 4)),
    ),
    "dining_room": (
        Slot("dining_table", "dining_table", "center", ((200, 95), (160, 90), (140, 80), (90, 90)),
             front_clear=0, group="dining"),
        Slot("dining_chair", "dining_chair", "around", ((48, 52), (45, 45)),
             anchor="dining_table", count=6, gap=4, front_clear=0, group="dining"),
        Slot("sideboard", "sideboard", "wall", ((160, 45), (120, 40)), required=False,
             front_clear=60, group="sideboard", min_area_m2=14),
        _rug("dining_table", (300, 200), (240, 170)),
        _art("sideboard", (100, 4), (70, 4)),
        _corner("plant", 50, None, 12),
        _corner("floor_lamp", 40, None, 16),
    ),
    "kitchen": (
        Slot("dining_table", "dining_table", "center", ((120, 75), (90, 70)),
             required=False, front_clear=0, group="dining", min_area_m2=12),
        Slot("dining_chair", "dining_chair", "around", ((45, 48), (42, 42)),
             anchor="dining_table", count=4, gap=4, required=False, front_clear=0,
             group="dining", min_area_m2=12),
        Slot("storage", "storage_cabinet", "wall", ((90, 45), (60, 40)),
             front_clear=70, group="storage", prefer="corner", avoid_windows=True),
    ),
    "office": (
        Slot("desk", "desk", "wall", ((160, 75), (140, 70), (120, 60), (100, 55)),
             front_clear=85, group="desk"),
        Slot("chair", "office_chair", "front", ((65, 65), (55, 55)), anchor="desk",
             gap=5, front_clear=0, group="desk"),
        Slot("bookcase", "bookcase", "wall", ((160, 35), (120, 35), (80, 30)),
             front_clear=60, group="bookcase", prefer="corner", avoid_windows=True),
        _art("desk", (90, 4), (60, 4)),
        _corner("plant", 50, None, 9),
        _corner("floor_lamp", 40, None, 12),
    ),
    "bathroom": (
        Slot("vanity", "bathroom_vanity", "wall", ((120, 50), (90, 48), (60, 45)),
             front_clear=60, group="vanity"),
    ),
    "entrance": (
        Slot("console", "console_table", "wall", ((120, 35), (90, 30), (70, 28)),
             front_clear=70, group="console"),
        _art("console", (70, 4), (50, 4)),
    ),
    "storage": (
        Slot("cabinet", "storage_cabinet", "wall", ((180, 50), (120, 45), (80, 40)),
             front_clear=65, group="cabinet", prefer="corner"),
    ),
}

ROOM_LABELS_AR: dict[str, str] = {
    "living_room": "غرفة معيشة",
    "majlis": "مجلس",
    "bedroom": "غرفة نوم",
    "kids_room": "غرفة أطفال",
    "dining_room": "غرفة طعام",
    "kitchen": "مطبخ",
    "office": "مكتب",
    "bathroom": "حمام",
    "entrance": "مدخل",
    "storage": "مخزن",
}
