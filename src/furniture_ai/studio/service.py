from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from statistics import median

from shapely.affinity import scale as scale_polygon
from shapely.affinity import translate
from shapely.geometry import LineString, Polygon, box
from shapely.geometry import Point as ShapelyPoint

from furniture_ai.constraints import validate_layout_constraints
from furniture_ai.contracts import (
    FloorPlanAnalysis,
    FurniturePlacement,
    Opening,
    OpeningKind,
    Point,
    Room,
    Unit,
)
from furniture_ai.geometry import room_polygon_from_coordinates
from furniture_ai.studio.colors import difference, shared_tone
from furniture_ai.studio.contracts import (
    ManualRoom,
    ModelSource,
    PlanInput,
    PurchaseLine,
    SizeSource,
    StudioDesignRequest,
    StudioDesignResult,
    StudioItem,
    StudioProduct,
    StudioRoomResult,
    Wall,
    WallOpening,
)
from furniture_ai.studio.marketplace import search_page_url
from furniture_ai.studio.planner import Option, RoomPlan, RoomPlanner, RoomSpace
from furniture_ai.studio.programs import (
    CATEGORIES,
    ROOM_LABELS_AR,
    ROOM_PROGRAMS,
    SAR_PER_USD,
    STYLES,
    Slot,
    serves,
)

_ROOM_GAP_CM = 60


class _Room:
    def __init__(
        self,
        room_id: str,
        name: str,
        room_type: str,
        polygon: Polygon,
        openings: Sequence[WallOpening],
        lines: Sequence[tuple[OpeningKind, LineString]] = (),
    ) -> None:
        self.id = room_id
        self.name = name.strip() or ROOM_LABELS_AR[room_type]
        self.room_type = room_type
        self.polygon = polygon
        self.openings = [(item.kind, _opening_line(polygon, item)) for item in openings]
        self.openings += lines


def _opening_line(polygon: Polygon, opening: WallOpening) -> LineString:
    min_x, min_y, max_x, max_y = polygon.bounds
    start, end = opening.offset_cm, opening.offset_cm + opening.width_cm
    horizontal = opening.wall in {Wall.TOP, Wall.BOTTOM}
    if end > (max_x - min_x if horizontal else max_y - min_y) + 1:
        raise ValueError("A door or window extends past the end of its wall")
    if horizontal:
        y = min_y if opening.wall is Wall.TOP else max_y
        return LineString([(min_x + start, y), (min_x + end, y)])
    x = min_x if opening.wall is Wall.LEFT else max_x
    return LineString([(x, min_y + start), (x, min_y + end)])


def _manual_polygon(room: ManualRoom) -> Polygon:
    outline = box(0, 0, room.width_cm, room.length_cm)
    if room.cut:
        left = 0 if room.cut.corner.endswith("left") else room.width_cm - room.cut.width_cm
        top = 0 if room.cut.corner.startswith("top") else room.length_cm - room.cut.length_cm
        missing = box(left, top, left + room.cut.width_cm, top + room.cut.length_cm)
        outline = outline.difference(missing)
    if not isinstance(outline, Polygon) or outline.is_empty:
        raise ValueError("The room shape is not usable")
    return outline


def _manual_rooms(rooms: Sequence[ManualRoom]) -> list[_Room]:
    """Lay measured rooms out in rows; their relative position is not known."""
    result = []
    x = y = row_height = 0.0
    for index, room in enumerate(rooms):
        if index and index % 3 == 0:
            x, y, row_height = 0.0, y + row_height + _ROOM_GAP_CM, 0.0
        polygon = translate(_manual_polygon(room), x, y)
        result.append(_Room(room.id, room.name, room.room_type, polygon, room.openings))
        x += room.width_cm + _ROOM_GAP_CM
        row_height = max(row_height, room.length_cm)
    return result


def _plan_rooms(plan: PlanInput) -> list[_Room]:
    polygons = {
        room.id: room_polygon_from_coordinates((p.x, p.y) for p in room.polygon)
        for room in plan.rooms
    }
    reference = polygons.get(plan.scale.room_id)
    if reference is None:
        raise ValueError("The measured room is not on the plan")
    min_x, min_y, max_x, max_y = reference.bounds
    pixels = max_x - min_x if plan.scale.side == "width" else max_y - min_y
    factor = plan.scale.real_cm / pixels
    result = []
    for room in plan.rooms:
        polygon = scale_polygon(polygons[room.id], factor, factor, origin=(0, 0))
        if polygon.area < 5_000 or polygon.area > 25_000_000:
            raise ValueError("The scale gives an impossible room size; check the measurement")
        lines = []
        for item in room.lines:
            # Detected on the wall's face, so it is moved onto the outline itself.
            ends = [
                polygon.exterior.interpolate(
                    polygon.exterior.project(ShapelyPoint(p.x * factor, p.y * factor))
                )
                for p in (item.start, item.end)
            ]
            line = LineString(ends)
            if line.length >= 30:
                lines.append((item.kind, line))
        result.append(_Room(room.id, room.name, room.room_type, polygon, room.openings, lines))
    return result


def required_categories(room_types: Sequence[str]) -> list[str]:
    return list(
        dict.fromkeys(slot.category for kind in room_types for slot in ROOM_PROGRAMS[kind])
    )


def _options(
    room_id: str,
    slot: Slot,
    products: dict[str, StudioProduct],
    choices: dict[str, str],
    cheapest_first: bool,
    style: str,
    tones: dict[str, str | None],
) -> list[Option]:
    ideal = slot.sizes[0][0]
    matching = [
        product
        for product in products.values()
        if serves(product.category, slot.category) and product.placeable
    ]

    def price(product: StudioProduct) -> float:
        return product.price_max_usd if product.price_max_usd is not None else float("inf")

    prices = [price(product) for product in matching if product.price_max_usd]
    usual = median(prices) if prices else 1.0

    def rank(product: StudioProduct) -> tuple[bool, bool, float, str]:
        off_style = bool(style) and product.style != style
        # 20 cm away from the ideal length, or a plainly different colour, counts as much
        # as paying the usual price again.
        misfit = abs((product.width_cm or 0) - ideal) / 20
        tone = tones.get(CATEGORIES[product.category].finish)
        clash = difference(product.color, tone) / 25 if product.color and tone else 0.6
        guess = 0.5 if product.size_source is SizeSource.USUAL else 0
        score = (
            price(product)
            if cheapest_first
            else misfit + clash + guess + price(product) / usual
        )
        # With the shop's own 3D file the room shows the product itself, not a stand-in.
        inexact = not cheapest_first and product.model_source not in {
            ModelSource.SHOP, ModelSource.SUPPLIER_FILE
        }
        return off_style, inexact, score, product.id

    matching.sort(key=rank)
    # A choice for this exact piece wins over a choice for the whole category.
    for key in (slot.category, f"{room_id}:{slot.key}"):
        chosen = choices.get(key)
        matching.sort(key=lambda product, chosen=chosen: product.id != chosen)
    real = [Option(p.width_cm or 0, p.depth_cm or 0, p.id) for p in matching]
    return real + [Option(width, depth) for width, depth in slot.sizes]


def _tones(
    categories: Sequence[str], products: Sequence[StudioProduct], style: str
) -> dict[str, str | None]:
    """One wood colour and one fabric colour that the available products can share."""
    preset = STYLES.get(style)
    tones: dict[str, str | None] = {}
    for finish in ("wood", "textile"):
        groups = [
            [
                product.color
                for product in products
                if serves(product.category, category) and product.placeable and product.color
                and (not style or product.style == style)
            ]
            for category in dict.fromkeys(categories)
            if CATEGORIES[category].finish == finish
        ]
        tones[finish] = shared_tone(groups, getattr(preset, finish) if preset else None)
    return tones


def _room_notes(
    room: _Room,
    plan: RoomPlan,
    options: dict[str, list[Option]],
    products: dict[str, StudioProduct],
) -> list[str]:
    notes = []
    if plan.missing:
        names = "، ".join(CATEGORIES[slot.category].label_ar for slot in plan.missing)
        notes.append(f"لم تتسع الغرفة لـ: {names}.")
    if plan.blocked:
        names = "، ".join(
            dict.fromkeys(
                CATEGORIES[item.slot.category].label_ar
                for item in plan.placed
                if item.slot.key in plan.blocked
            )
        )
        notes.append(f"الممر إلى ({names}) أضيق من 50 سم.")
    if not any(kind is OpeningKind.DOOR for kind, _ in room.openings):
        notes.append("لم يُحدد باب لهذه الغرفة، فقد تقع قطعة أمامه. أضف الباب ثم أعد التصميم.")
    unsourced = {item.slot.key for item in plan.placed if item.option.product_id is None}
    for slot in ROOM_PROGRAMS[room.room_type]:
        if slot.decor or slot.key not in unsourced:
            continue
        if any(option.product_id for option in options[slot.key]):
            label = CATEGORIES[slot.category].label_ar
            notes.append(f"منتجات «{label}» المحفوظة لا تناسب مقاس الغرفة.")
    return notes


def _purchase(
    used: Counter[str], products: dict[str, StudioProduct]
) -> tuple[list[PurchaseLine], float]:
    lines, total = [], 0.0
    for product_id, quantity in sorted(used.items()):
        product = products[product_id]
        price = product.price_max_usd
        subtotal = round(price * quantity, 2) if price is not None else None
        total += subtotal or 0
        lines.append(
            PurchaseLine(
                product=product,
                quantity=quantity,
                subtotal_usd=subtotal,
                below_minimum_order=bool(
                    product.minimum_order and quantity < product.minimum_order
                ),
            )
        )
    return lines, round(total, 2)


def design_home(
    request: StudioDesignRequest, saved_products: Sequence[StudioProduct]
) -> StudioDesignResult:
    rooms = (
        _plan_rooms(request.plan) if request.plan else _manual_rooms(request.manual_rooms)
    )
    result = _compose(rooms, request, saved_products, cheapest_first=False)
    if not result.over_budget:
        return result
    cheaper = _compose(rooms, request, saved_products, cheapest_first=True)
    if cheaper.total_usd < result.total_usd:
        result = cheaper
    if result.over_budget and request.decor:
        plain = _compose(
            rooms, request.model_copy(update={"decor": False}), saved_products,
            cheapest_first=True,
        )
        if plain.total_usd < result.total_usd:
            plain.notes.append("حُذف السجاد والإضاءة واللوحات والنباتات لتقترب من ميزانيتك.")
            result = plain
    return result


def _compose(
    rooms: Sequence[_Room],
    request: StudioDesignRequest,
    saved_products: Sequence[StudioProduct],
    *,
    cheapest_first: bool,
) -> StudioDesignResult:
    products = {product.id: product for product in saved_products}
    room_results: list[StudioRoomResult] = []
    contract_rooms: list[Room] = []
    contract_openings: list[Opening] = []
    used: Counter[str] = Counter()
    number = 0
    programs = {
        room.id: [s for s in ROOM_PROGRAMS[room.room_type] if request.decor or not s.decor]
        for room in rooms
    }
    tones = _tones(
        [slot.category for slots in programs.values() for slot in slots],
        saved_products,
        request.style,
    )

    for room in rooms:
        slots = programs[room.id]
        options = {
            slot.key: _options(
                room.id, slot, products, request.choices, cheapest_first, request.style,
                tones,
            )
            for slot in slots
        }
        doors = [line for kind, line in room.openings if kind is OpeningKind.DOOR]
        windows = [line for kind, line in room.openings if kind is OpeningKind.WINDOW]
        plan = RoomPlanner(RoomSpace(room.polygon, doors, windows)).plan(
            slots, options, request.layouts.get(room.id, 0)
        )

        items: list[StudioItem] = []
        heights: dict[str, float] = {}
        for placed in plan.placed:
            number += 1
            category = CATEGORIES[placed.slot.category]
            product = products.get(placed.option.product_id or "")
            if product:
                used[product.id] += 1
            height = (product.height_cm if product else None) or category.height_cm
            heights[placed.slot.key] = height
            # Pictures hang at eye level, or a hand above what stands below them.
            elevation = (
                max(150 - height / 2, heights.get(placed.slot.anchor or "", 0) + 15)
                if placed.slot.layer == "wall"
                else 0
            )
            items.append(
                StudioItem(
                    id=f"{room.id}-{placed.slot.key}-{placed.index + 1}",
                    number=number,
                    slot=placed.slot.key,
                    category=placed.slot.category,
                    label_ar=category.label_ar,
                    center=Point(x=placed.pose.cx, y=placed.pose.cy),
                    width_cm=placed.pose.width,
                    depth_cm=placed.pose.depth,
                    height_cm=height,
                    rotation_degrees=placed.pose.angle,
                    layer=placed.slot.layer,
                    elevation_cm=elevation,
                    product=product,
                    search_url=search_page_url(placed.slot.category, placed.pose.width),
                )
            )

        min_x, min_y, max_x, max_y = room.polygon.bounds
        polygon = [Point(x=x, y=y) for x, y in room.polygon.exterior.coords[:-1]]
        openings = [
            Opening(
                id=f"{room.id}-{kind.value}-{index}",
                kind=kind,
                start=Point(x=line.coords[0][0], y=line.coords[0][1]),
                end=Point(x=line.coords[1][0], y=line.coords[1][1]),
            )
            for index, (kind, line) in enumerate(room.openings, start=1)
        ]
        contract_openings.extend(openings)
        contract_rooms.append(
            Room(
                id=room.id,
                room_type=room.room_type,
                polygon=polygon,
                area=room.polygon.area,
                furniture=[
                    FurniturePlacement(
                        id=item.id,
                        category=item.category,
                        center=item.center,
                        width=item.width_cm,
                        depth=item.depth_cm,
                        rotation_degrees=item.rotation_degrees,
                        dimension_source="physical" if item.product else "planning-size",
                        source_product_id=item.product.id if item.product else None,
                    )
                    for item in items
                    # Overlap is an error between pieces that stand on the floor only.
                    if item.layer == "solid"
                ],
            )
        )
        room_results.append(
            StudioRoomResult(
                id=room.id,
                name=room.name,
                room_type=room.room_type,
                width_cm=round(max_x - min_x, 1),
                length_cm=round(max_y - min_y, 1),
                area_m2=round(room.polygon.area / 10_000, 2),
                polygon=polygon,
                openings=[
                    opening.model_dump(mode="json", include={"kind", "start", "end"})
                    for opening in openings
                ],
                items=items,
                layout=plan.layout,
                layout_count=plan.layout_count,
                notes=_room_notes(room, plan, options, products),
            )
        )

    all_bounds = [room.polygon.bounds for room in rooms]
    floor_plan = FloorPlanAnalysis(
        source_width=max(1, round(max(bounds[2] for bounds in all_bounds))),
        source_height=max(1, round(max(bounds[3] for bounds in all_bounds))),
        unit=Unit.CENTIMETER,
        pixels_per_cm=1,
        rooms=contract_rooms,
        openings=contract_openings,
        analysis_method="home-studio",
    )
    purchase, total = _purchase(used, products)
    unsourced = number - sum(used.values())
    notes = []
    if unsourced:
        notes.append(
            f"{unsourced} من {number} قطعة بلا منتج مرتبط؛ مقاساتها مقترحة للبحث وليست منتجات."
        )
    if any(line.below_minimum_order for line in purchase):
        notes.append("بعض الموردين يشترطون كمية أكبر مما يحتاجه بيتك. راجع قائمة الشراء.")
    if any(line.subtotal_usd is None for line in purchase):
        notes.append("بعض المنتجات بلا سعر، فالمجموع لا يشملها.")
    return StudioDesignResult(
        rooms=room_results,
        purchase=purchase,
        real_items=sum(used.values()),
        unsourced_items=unsourced,
        total_usd=total,
        total_sar=round(total * SAR_PER_USD, 2),
        over_budget=request.budget_usd is not None and total > request.budget_usd,
        wood_tone=tones["wood"],
        textile_tone=tones["textile"],
        notes=notes,
        floor_plan=floor_plan,
        validation=validate_layout_constraints(floor_plan),
    )
