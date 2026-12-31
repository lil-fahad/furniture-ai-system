"""Place furniture the way people use it: backs to walls, clear doors, usable fronts.

All geometry is in centimetres. An unrotated piece has its back at the smaller y
and faces +y; ``angle`` rotates it with the same convention as
``furniture_ai.layout.rectangle`` so the shared validator sees identical shapes.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from shapely.geometry import LineString, Polygon
from shapely.geometry import Point as ShapelyPoint
from shapely.ops import unary_union

from furniture_ai.layout import rectangle
from furniture_ai.studio.programs import Slot

PASSAGE_CM = 50.0
_STARTS_PER_WALL = 5
_MAX_LAYOUTS = 3
_MAX_DOOR_SWEEP_CM = 110.0


@dataclass(frozen=True)
class Option:
    """One size to try for a slot. ``product_id`` is None for a planning size."""

    width: float
    depth: float
    product_id: str | None = None


@dataclass(frozen=True)
class Pose:
    cx: float
    cy: float
    angle: float
    width: float
    depth: float

    @property
    def front(self) -> tuple[float, float]:
        radians = math.radians(self.angle)
        return -math.sin(radians), math.cos(radians)

    @property
    def right(self) -> tuple[float, float]:
        radians = math.radians(self.angle)
        return math.cos(radians), math.sin(radians)

    def footprint(self) -> Polygon:
        return rectangle(self.cx, self.cy, self.width, self.depth, self.angle)

    def access(self, clear: float) -> Polygon:
        fx, fy = self.front
        offset = self.depth / 2 + clear / 2
        return rectangle(
            self.cx + fx * offset, self.cy + fy * offset, self.width, clear, self.angle
        )


@dataclass(frozen=True)
class Placed:
    slot: Slot
    index: int
    option: Option
    pose: Pose
    shape: Polygon
    access: Polygon | None


@dataclass
class RoomSpace:
    polygon: Polygon
    doors: list[LineString] = field(default_factory=list)
    windows: list[LineString] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.boundary = self.polygon.buffer(0.5, join_style="mitre")
        # A door leaf sweeps roughly its own width into the room.
        self.door_zones = [
            door.buffer(
                min(max(door.length, 70), _MAX_DOOR_SWEEP_CM), cap_style="flat"
            ).intersection(self.boundary)
            for door in self.doors
        ]
        self.area_m2 = self.polygon.area / 10_000


@dataclass
class RoomPlan:
    placed: list[Placed]
    missing: list[Slot]
    blocked: list[str]
    layout: int = 0
    layout_count: int = 1


def _walls(polygon: Polygon) -> list[tuple[float, float, float, float, float, float, float]]:
    """Return (x, y, unit x, unit y, length, inward x, inward y) per wall."""
    ring = polygon.exterior
    points = list(ring.coords)
    if not ring.is_ccw:
        points.reverse()
    walls = []
    for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
        length = math.hypot(x1 - x0, y1 - y0)
        if length < 30:
            continue
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        walls.append((x0, y0, ux, uy, length, -uy, ux))
    return walls


def _angle_facing(nx: float, ny: float) -> float:
    angle = math.degrees(math.atan2(-nx, ny)) % 360
    nearest = round(angle / 90) * 90
    # Scanned walls are rarely perfectly straight; keep furniture square to them.
    if abs(angle - nearest) < 6:
        angle = nearest % 360
    return float(angle)


class RoomPlanner:
    def __init__(self, space: RoomSpace) -> None:
        self.space = space
        self.walls = _walls(space.polygon)

    # -- validity ---------------------------------------------------------
    def _fits(self, slot: Slot, pose: Pose, placed: Sequence[Placed]) -> Placed | None:
        shape = pose.footprint()
        if not self.space.boundary.covers(shape):
            return None
        if slot.layer == "wall":
            openings = [*self.space.doors, *self.space.windows]
            near = shape.buffer(6)
            taken = [other.shape for other in placed if other.slot.layer == "wall"]
            if any(near.intersects(item) for item in [*openings, *taken]):
                return None
            return Placed(slot, 0, Option(pose.width, pose.depth), pose, shape, None)
        if any(shape.intersection(zone).area > 1 for zone in self.space.door_zones):
            return None
        if slot.layer == "floor":
            return Placed(slot, 0, Option(pose.width, pose.depth), pose, shape, None)
        for other in placed:
            if other.slot.layer != "solid":
                continue
            if shape.intersection(other.shape).area > 1e-6:
                return None
            if (
                other.access is not None
                and other.slot.group != slot.group
                and shape.intersection(other.access).area > 1
            ):
                return None
        access = None
        if slot.front_clear > 0:
            access = pose.access(slot.front_clear)
            if access.intersection(self.space.boundary).area < access.area * 0.97:
                return None
            for other in placed:
                if other.slot.group != slot.group and (
                    access.intersection(other.shape).area > 1
                ):
                    return None
        return Placed(slot, 0, Option(pose.width, pose.depth), pose, shape, access)

    # -- candidate poses --------------------------------------------------
    def _wall_poses(self, slot: Slot, option: Option) -> list[tuple[float, Pose]]:
        candidates: list[tuple[float, Pose]] = []
        longest = max((wall[4] for wall in self.walls), default=1.0)
        for x0, y0, ux, uy, length, nx, ny in self.walls:
            if length + 1 < option.width:
                continue
            angle = _angle_facing(nx, ny)
            half = option.width / 2
            low, high = half + 1, length - half - 1
            if high < low:
                low = high = length / 2
            steps = max(int((high - low) // 15), 1)
            stops = sorted({low + (high - low) * i / steps for i in range(steps + 1)}
                           | {(low + high) / 2})
            for along in stops:
                for gap in (1.0, 4.0, 8.0, 14.0):
                    away = option.depth / 2 + gap
                    pose = Pose(
                        x0 + ux * along + nx * away,
                        y0 + uy * along + ny * away,
                        angle,
                        option.width,
                        option.depth,
                    )
                    if self.space.boundary.covers(pose.footprint()):
                        break
                else:
                    continue
                middle = abs(along - length / 2) / length
                score = middle if slot.prefer == "middle" else 0.5 - middle
                score += 0.35 * (1 - length / longest)
                shape = pose.footprint().buffer(12)
                for window in self.space.windows:
                    if shape.intersects(window):
                        score += 2.0 if slot.avoid_windows else 0.15
                for door in self.space.doors:
                    # Beds and sofas read better away from, and facing, the door.
                    distance = ShapelyPoint(pose.cx, pose.cy).distance(door)
                    score += 0.25 * max(0.0, 1 - distance / longest)
                candidates.append((score, pose))
        candidates.sort(key=lambda item: (item[0], item[1].cy, item[1].cx, item[1].angle))
        return candidates

    def _relative_poses(
        self, slot: Slot, option: Option, anchor: Pose, index: int
    ) -> list[Pose]:
        fx, fy = anchor.front
        rx, ry = anchor.right

        def at(forward: float, sideways: float, turn: float) -> Pose:
            return Pose(
                anchor.cx + fx * forward + rx * sideways,
                anchor.cy + fy * forward + ry * sideways,
                (anchor.angle + turn) % 360,
                option.width,
                option.depth,
            )

        if slot.relation == "front":
            facing = 180.0 if slot.category == "office_chair" else 0.0
            forward = anchor.depth / 2 + slot.gap + option.depth / 2
            return [at(forward + extra, 0, facing) for extra in (0, 5, 10)]
        if slot.relation == "side":
            sideways = anchor.width / 2 + slot.gap + option.width / 2
            back_aligned = (option.depth - anchor.depth) / 2
            return [at(back_aligned, side * sideways, 0) for side in (1, -1)]
        if slot.relation == "beside_front":
            sideways = anchor.width / 2 + slot.gap + option.depth / 2
            return [
                at(shift, side * (sideways + extra), 90.0 if side > 0 else 270.0)
                for side in (1, -1)
                for extra in (0, 20)
                for shift in (30, 15, 0)
            ]
        if slot.relation == "around":
            return self._chair_poses(slot, option, anchor, at)
        return []

    @staticmethod
    def _chair_poses(
        slot: Slot, option: Option, table: Pose, at: Callable[[float, float, float], Pose]
    ) -> list[Pose]:
        reach = table.depth / 2 + slot.gap + option.depth / 2
        per_side = max(1, min(3, int(table.width // (option.width + 14))))
        spacing = table.width / per_side
        poses = []
        for i in range(per_side):
            sideways = -table.width / 2 + spacing * (i + 0.5)
            poses.append(at(reach, sideways, 180))
            poses.append(at(-reach, sideways, 0))
        end = table.width / 2 + slot.gap + option.depth / 2
        poses.extend([at(0, end, 90), at(0, -end, 270)])
        return poses

    def _wing_poses(self, slot: Slot, option: Option, anchor: Pose) -> list[Pose]:
        """Seats along the side walls, turned towards each other, as in a majlis."""
        fx, fy = anchor.front
        rx, ry = anchor.right
        ranked = []
        for _, pose in self._wall_poses(slot, option):
            px, py = pose.front
            dx, dy = pose.cx - anchor.cx, pose.cy - anchor.cy
            sideways = dx * rx + dy * ry
            # Its front must look back across the main seat.
            if abs(px * fx + py * fy) > 0.1 or (px * rx + py * ry) * sideways > 0:
                continue
            start = dx * fx + dy * fy - pose.width / 2 - anchor.depth / 2
            window = any(pose.footprint().buffer(12).intersects(w) for w in self.space.windows)
            ranked.append((abs(start) / 100 + (0.1 if window else 0), pose))
        ranked.sort(key=lambda item: (item[0], item[1].cx, item[1].cy))
        return [pose for _, pose in ranked]

    def _under_poses(self, slot: Slot, option: Option, anchor: Placed) -> list[Pose]:
        """A rug that joins its group; one too small for the group would look lost."""
        pose = anchor.pose
        category = anchor.slot.category
        aside = (0.0,)
        if category == "dining_table":
            shifts, need = (0.0, 12.0, -12.0), (pose.width + 50, pose.depth + 50)
            aside = (0.0, 20.0, -20.0)
        elif category == "coffee_table":
            shifts, need = (0.0, 20.0, -20.0), (pose.width + 40, pose.depth + 30)
        elif category == "bed":
            middle = (pose.depth - option.depth) / 2 + 45
            shifts, need = (middle, middle - 30, middle - 60), (pose.width + 30, 0)
        else:
            start = pose.depth / 2 + option.depth / 2
            shifts, need = (start - 25, start - 45, start - 5), (pose.width * 0.6, 0)
        if option.width < need[0] or option.depth < need[1]:
            return []
        fx, fy = pose.front
        rx, ry = pose.right
        return [
            Pose(pose.cx + fx * s + rx * a, pose.cy + fy * s + ry * a, pose.angle,
                 option.width, option.depth)
            for a in aside
            for s in shifts
        ]

    def _above_poses(self, option: Option, anchor: Pose) -> list[Pose]:
        """On the wall behind the anchor, centred over it."""
        if option.width > anchor.width * 1.05:
            return []
        fx, fy = anchor.front
        rx, ry = anchor.right
        back = ShapelyPoint(
            anchor.cx - fx * anchor.depth / 2, anchor.cy - fy * anchor.depth / 2
        )
        gap = self.space.polygon.exterior.distance(back)
        if gap > 30:
            return []
        away = anchor.depth / 2 + gap - option.depth / 2
        return [
            Pose(anchor.cx - fx * away + rx * side, anchor.cy - fy * away + ry * side,
                 anchor.angle, option.width, option.depth)
            for side in (0.0, anchor.width / 6, -anchor.width / 6)
        ]

    def _corner_poses(
        self, option: Option, anchor: Pose | None, placed: Sequence[Placed]
    ) -> list[Pose]:
        """The room's corners: next to the anchor, or else the brightest one off the door."""
        corners = []
        for before, after in zip(self.walls, [*self.walls[1:], *self.walls[:1]], strict=True):
            turn = before[2] * after[3] - before[3] * after[2]
            if turn < 0.5 or math.hypot(
                before[0] + before[2] * before[4] - after[0],
                before[1] + before[3] * before[4] - after[1],
            ) > 5:
                continue
            for extra in (0.0, 15.0):
                inset = option.width / 2 + 6 + extra
                corners.append(Pose(
                    after[0] + (before[5] + after[5]) * inset,
                    after[1] + (before[6] + after[6]) * inset,
                    _angle_facing(after[5], after[6]), option.width, option.depth,
                ))

        def rank(pose: Pose) -> float:
            if anchor is not None:
                return math.hypot(pose.cx - anchor.cx, pose.cy - anchor.cy)
            point = ShapelyPoint(pose.cx, pose.cy)
            light = min((point.distance(w) for w in self.space.windows), default=0.0)
            door = min((point.distance(d) for d in self.space.doors), default=0.0)
            return light - 0.5 * door

        # One piece per corner: a lamp and a plant together only crowd it.
        taken = [item.pose for item in placed if item.slot.relation == "corner"]
        free = [
            pose for pose in corners
            if all(math.hypot(pose.cx - p.cx, pose.cy - p.cy) > 100 for p in taken)
        ]
        return sorted(free, key=rank)

    def _center_poses(self, option: Option) -> list[Pose]:
        center = self.space.polygon.centroid
        min_x, min_y, max_x, max_y = self.space.polygon.bounds
        wide = max_x - min_x >= max_y - min_y
        poses = []
        for fraction_x in (0, -0.1, 0.1, -0.2, 0.2):
            for fraction_y in (0, -0.1, 0.1, -0.2, 0.2):
                for angle in (0.0, 90.0) if wide else (90.0, 0.0):
                    poses.append(
                        Pose(
                            center.x + fraction_x * (max_x - min_x),
                            center.y + fraction_y * (max_y - min_y),
                            angle,
                            option.width,
                            option.depth,
                        )
                    )
        poses.sort(key=lambda p: math.hypot(p.cx - center.x, p.cy - center.y))
        return poses

    def _opposite_poses(self, slot: Slot, option: Option, anchor: Pose) -> list[Pose]:
        fx, fy = anchor.front
        rx, ry = anchor.right
        ranked = []
        for score, pose in self._wall_poses(slot, option):
            px, py = pose.front
            if px * fx + py * fy > -0.9:
                continue
            dx, dy = pose.cx - anchor.cx, pose.cy - anchor.cy
            forward, sideways = dx * fx + dy * fy, abs(dx * rx + dy * ry)
            if forward < 150 or sideways > max(anchor.width, option.width) / 2:
                continue
            ranked.append((sideways / 100 + score * 0.2, pose))
        ranked.sort(key=lambda item: (item[0], item[1].cy, item[1].cx))
        return [pose for _, pose in ranked]

    def _poses(
        self, slot: Slot, option: Option, placed: Sequence[Placed], index: int
    ) -> list[Pose]:
        if slot.relation == "wall":
            return [pose for _, pose in self._wall_poses(slot, option)]
        if slot.relation == "center":
            return self._center_poses(option)
        support = next((item for item in placed if item.slot.key == slot.anchor), None)
        if slot.relation == "corner":
            return self._corner_poses(option, support.pose if support else None, placed)
        if support is None:
            return []
        anchor = support.pose
        if slot.relation == "under":
            return self._under_poses(slot, option, support)
        if slot.relation == "above":
            return self._above_poses(option, anchor)
        if slot.relation == "wing":
            return self._wing_poses(slot, option, anchor)
        if slot.relation == "opposite":
            return self._opposite_poses(slot, option, anchor)
        return self._relative_poses(slot, option, anchor, index)

    # -- composition ------------------------------------------------------
    def _place_slot(
        self, slot: Slot, options: Sequence[Option], placed: list[Placed]
    ) -> list[Placed]:
        best: list[Placed] = []
        for option in options:
            found: list[Placed] = []
            for index in range(slot.count):
                for pose in self._poses(slot, option, [*placed, *found], index):
                    item = self._fits(slot, pose, [*placed, *found])
                    if item is not None:
                        found.append(Placed(slot, index, option, pose, item.shape, item.access))
                        break
                else:
                    break
            if len(found) == slot.count:
                return found
            if len(found) > len(best):
                best = found
        return best

    def _unreachable(
        self, placed: Sequence[Placed], passage: float = PASSAGE_CM
    ) -> list[str]:
        """Slots a person cannot walk to through a path of this width."""
        placed = [item for item in placed if item.slot.layer == "solid"]
        if not placed:
            return []
        obstacles = unary_union([item.shape for item in placed])
        walkable = self.space.polygon.difference(obstacles).buffer(-passage / 2)
        parts = list(getattr(walkable, "geoms", [walkable]))
        parts = [part for part in parts if not part.is_empty]
        if not parts:
            return [item.slot.key for item in placed]
        entry = None
        if self.space.doors:
            entry = min(parts, key=lambda part: part.distance(self.space.doors[0]))
        entry = entry if entry is not None else max(parts, key=lambda part: part.area)
        return [
            item.slot.key
            for item in placed
            if item.access is not None and item.access.distance(entry) > passage / 2
        ]

    def _discomfort(self, placed: Sequence[Placed]) -> float:
        """How far a layout is from what a decorator would accept. Lower is better."""
        if not placed:
            return 0.0
        poses = {item.slot.key: item.pose for item in placed if item.index == 0}
        size = math.sqrt(self.space.polygon.area)
        main = placed[0].pose
        fx, fy = main.front
        total = 0.0
        # Furniture pushed to one side leaves the other half of the room looking empty.
        weight = sum(item.shape.area for item in placed)
        cx = sum(item.pose.cx * item.shape.area for item in placed) / weight
        cy = sum(item.pose.cy * item.shape.area for item in placed) / weight
        centre = self.space.polygon.centroid
        total += 1.2 * math.hypot(cx - centre.x, cy - centre.y) / size
        # A comfortable way through, not only a possible one.
        total += 0.25 * len(self._unreachable(placed, 75))
        for door in self.space.doors:
            middle = door.interpolate(0.5, normalized=True)
            dx, dy = middle.x - main.cx, middle.y - main.cy
            far = math.hypot(dx, dy) or 1.0
            # Sitting or lying with the door behind you is uncomfortable.
            total += 0.3 * (1 - (dx * fx + dy * fy) / far) / 2
            total += 0.4 * max(0.0, 1 - far / 200)
        shape = main.footprint().buffer(15)
        if any(shape.intersects(window) for window in self.space.windows):
            total += 0.45 if placed[0].slot.category == "bed" else 0.1
        screen = poses.get("tv_stand")
        if screen is not None:
            dx, dy = screen.cx - main.cx, screen.cy - main.cy
            eyes = dx * fx + dy * fy - (screen.depth - main.depth) / 2 - main.depth / 2
            total += max(0.0, abs(eyes - 280) - 60) / 200
            total += abs(dx * main.right[0] + dy * main.right[1]) / 80
        wings = [item.pose for item in placed if item.slot.relation == "wing"]
        for wing in wings:
            along = (wing.cx - main.cx) * fx + (wing.cy - main.cy) * fy
            total += max(0.0, along - wing.width / 2 - main.depth / 2) / 150
        # The first piece should sit in the middle of its wall unless it prefers a corner.
        if placed[0].slot.prefer == "middle" and placed[0].slot.relation == "wall":
            rx, ry = main.right
            far_side = LineString([
                (main.cx - rx * 5000, main.cy - ry * 5000),
                (main.cx + rx * 5000, main.cy + ry * 5000),
            ]).intersection(self.space.polygon)
            total += 1.2 * far_side.centroid.distance(ShapelyPoint(main.cx, main.cy)) / size
        return total

    def _starts(self, first: Slot, options: Sequence[Option]) -> list[tuple[int, Placed]]:
        """A few well-spaced positions along every wall for the room's main piece."""
        starts: list[tuple[int, Placed]] = []
        for number, option in enumerate(options):
            tried: dict[float, list[Pose]] = {}
            for pose in self._poses(first, option, [], 0):
                known = tried.setdefault(pose.angle, [])
                if len(known) >= _STARTS_PER_WALL or any(
                    math.hypot(pose.cx - p.cx, pose.cy - p.cy) < 40 for p in known
                ):
                    continue
                item = self._fits(first, pose, [])
                if item is None:
                    continue
                known.append(pose)
                starts.append(
                    (number, Placed(first, 0, option, pose, item.shape, item.access))
                )
            # Real products come first; a smaller size is explored only as a
            # fallback once the preferred one has had its chance.
            if len({number for number, _ in starts}) >= 2:
                break
        return starts

    def _finish(self, placed: Sequence[Placed], decor: Sequence[Slot],
                options: dict[str, list[Option]]) -> list[Placed]:
        """Add rugs, pictures, lamps and plants where they do not close a way through."""
        result = list(placed)
        blocked = len(self._unreachable(result))
        for slot in decor:
            added = self._place_slot(slot, options.get(slot.key, []), result)
            if added and len(self._unreachable([*result, *added])) <= blocked:
                result.extend(added)
        return result

    def plan(
        self, slots: Sequence[Slot], options: dict[str, list[Option]], layout: int = 0
    ) -> RoomPlan:
        active = [slot for slot in slots if self.space.area_m2 >= slot.min_area_m2]
        core = [slot for slot in active if not slot.decor]
        if not core:
            return RoomPlan([], [], [])
        first, rest = core[0], core[1:]
        starts = self._starts(first, options.get(first.key, []))

        ranked: list[tuple[tuple[float, ...], list[Placed]]] = []
        for number, start in starts or [(0, None)]:
            placed = [start] if start else []
            for slot in rest:
                placed.extend(self._place_slot(slot, options.get(slot.key, []), placed))
            keys = {item.slot.key for item in placed}
            missing = sum(slot.required and slot.key not in keys for slot in core)
            blocked = len(self._unreachable(placed))
            ranked.append((
                (missing, blocked, -len(keys), -len(placed), number, self._discomfort(placed)),
                placed,
            ))
        ranked.sort(key=lambda entry: entry[0])

        # Alternatives must furnish the room as fully as the best one, around another wall.
        layouts: list[list[Placed]] = []
        for key, placed in ranked:
            same = any(
                known and placed and known[0].pose.angle == placed[0].pose.angle
                for known in layouts
            )
            if key[:3] <= ranked[0][0][:3] and not same and len(layouts) < _MAX_LAYOUTS:
                layouts.append(placed)
        layout %= len(layouts)
        chosen = self._finish(
            layouts[layout], [slot for slot in active if slot.decor], options
        )
        keys = {item.slot.key for item in chosen}
        return RoomPlan(
            placed=chosen,
            missing=[slot for slot in core if slot.required and slot.key not in keys],
            blocked=sorted(set(self._unreachable(chosen))),
            layout=layout,
            layout_count=len(layouts),
        )
