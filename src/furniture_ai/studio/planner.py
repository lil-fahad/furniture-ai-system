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
_ANCHOR_TRIALS = 14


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
            door.buffer(max(door.length, 70), cap_style="flat").intersection(self.boundary)
            for door in self.doors
        ]
        self.area_m2 = self.polygon.area / 10_000


@dataclass
class RoomPlan:
    placed: list[Placed]
    missing: list[Slot]
    blocked: list[str]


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
        if any(shape.intersection(zone).area > 1 for zone in self.space.door_zones):
            return None
        for other in placed:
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
                for shift in (0, 20)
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
        anchor = next((item.pose for item in placed if item.slot.key == slot.anchor), None)
        if anchor is None:
            return []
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

    def _unreachable(self, placed: Sequence[Placed]) -> list[str]:
        """Slots a person cannot walk to through a PASSAGE_CM wide path."""
        if not placed:
            return []
        obstacles = unary_union([item.shape for item in placed])
        walkable = self.space.polygon.difference(obstacles).buffer(-PASSAGE_CM / 2)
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
            if item.access is not None and item.access.distance(entry) > PASSAGE_CM / 2
        ]

    def plan(self, slots: Sequence[Slot], options: dict[str, list[Option]]) -> RoomPlan:
        active = [slot for slot in slots if self.space.area_m2 >= slot.min_area_m2]
        if not active:
            return RoomPlan([], [], [])
        first, rest = active[0], active[1:]
        starts: list[list[Placed]] = []
        for option in options.get(first.key, []):
            trials = 0
            for pose in self._poses(first, option, [], 0):
                item = self._fits(first, pose, [])
                if item is None:
                    continue
                starts.append([Placed(first, 0, option, pose, item.shape, item.access)])
                trials += 1
                if trials >= _ANCHOR_TRIALS:
                    break
            # Real products come first; a smaller size is explored only as a
            # fallback once the preferred one has had its chance.
            if len(starts) >= _ANCHOR_TRIALS * 2:
                break
        if not starts:
            starts = [[]]

        best: tuple[tuple[float, ...], list[Placed]] | None = None
        for order, start in enumerate(starts):
            placed = list(start)
            for slot in rest:
                placed.extend(self._place_slot(slot, options.get(slot.key, []), placed))
            keys = {item.slot.key for item in placed}
            missing_required = sum(slot.required and slot.key not in keys for slot in active)
            blocked = len(self._unreachable(placed))
            key = (missing_required, blocked, -len(keys), -len(placed), order)
            if best is None or key < best[0]:
                best = (key, placed)
        assert best is not None
        chosen = best[1]
        keys = {item.slot.key for item in chosen}
        return RoomPlan(
            placed=chosen,
            missing=[slot for slot in active if slot.required and slot.key not in keys],
            blocked=sorted(set(self._unreachable(chosen))),
        )
