"""Find rooms on a plan, and the doors and windows that leave gaps in their walls."""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image
from shapely.geometry import Polygon

from furniture_ai.contracts import FloorPlanAnalysis, Opening, OpeningKind, Point, Room
from furniture_ai.floorplan import FloorPlanAnalyzer

_GAP_FRACTIONS = (0.03, 0.05, 0.07, 0.09, 0.12, 0.15, 0.18, 0.22)
_WORK_SIZE = 1000
_MIN_ROOM_FRACTION = 0.012
# Openings outside these shares of the whole plan are drawing noise or open-plan rooms.
_OPENING_FRACTIONS = (0.035, 0.3)

Gap = tuple[OpeningKind, tuple[float, float], tuple[float, float]]


def _wall_mask(gray: np.ndarray) -> np.ndarray:
    _, dark = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    # Walls are the thickest strokes; furniture, text and dimension lines are thin.
    for thickness in (9, 7, 5, 3):
        kernel = np.ones((thickness, thickness), np.uint8)
        thick = cv2.morphologyEx(dark, cv2.MORPH_OPEN, kernel)
        ys, xs = np.nonzero(thick)
        if xs.size == 0:
            continue
        if np.ptp(xs) > 0.4 * gray.shape[1] and np.ptp(ys) > 0.4 * gray.shape[0]:
            return _without_specks(thick)
    return dark


def _without_specks(mask: np.ndarray) -> np.ndarray:
    """Drop bold text and symbols, which would otherwise be bridged to a wall."""
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    longest = 0.04 * max(mask.shape)
    keep = np.zeros(count, dtype=np.uint8)
    for label in range(1, count):
        if max(stats[label, cv2.CC_STAT_WIDTH], stats[label, cv2.CC_STAT_HEIGHT]) >= longest:
            keep[label] = 255
    return keep[labels]


def _rooms_for_gap(walls: np.ndarray, gap: int) -> list[Polygon]:
    horizontal = cv2.morphologyEx(walls, cv2.MORPH_CLOSE, np.ones((1, gap), np.uint8))
    vertical = cv2.morphologyEx(walls, cv2.MORPH_CLOSE, np.ones((gap, 1), np.uint8))
    closed = cv2.dilate(cv2.bitwise_or(horizontal, vertical), np.ones((3, 3), np.uint8))
    free = cv2.bitwise_not(closed)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(free, connectivity=4)
    height, width = walls.shape
    polygons = []
    for label in range(1, count):
        x, y, w, h, area = (int(value) for value in stats[label])
        if x <= 0 or y <= 0 or x + w >= width or y + h >= height:
            continue
        if area < _MIN_ROOM_FRACTION * width * height or min(w, h) < 0.05 * min(width, height):
            continue
        component = np.where(labels == label, 255, 0).astype(np.uint8)
        # Smooth away the notches that wall stubs and text leave in the outline.
        size = max(3, min(w, h) // 12)
        component = cv2.morphologyEx(component, cv2.MORPH_OPEN, np.ones((size, size), np.uint8))
        contours, _ = cv2.findContours(component, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            continue
        contour = max(contours, key=cv2.contourArea)
        outline = cv2.approxPolyDP(contour, 0.012 * cv2.arcLength(contour, True), True)
        if len(outline) < 3:
            continue
        polygon = Polygon([(float(p[0][0]), float(p[0][1])) for p in outline])
        if polygon.is_valid and polygon.area > 0:
            polygons.append(polygon)
    return polygons


def _merge(known: list[Polygon], wider: list[Polygon]) -> list[Polygon]:
    """Combine rooms found while bridging small gaps with those needing wider ones.

    A wider gap closes more doors but also swallows narrow rooms, so a known room
    is replaced only when the wider pass splits it into several real rooms.
    """
    result = []
    for room in known:
        parts = [item for item in wider if room.intersection(item).area > 0.8 * item.area]
        if len(parts) > 1 and sum(part.area for part in parts) > 0.75 * room.area:
            result.extend(parts)
        else:
            result.append(room)
    for item in wider:
        if all(room.intersection(item).area < 0.1 * item.area for room in result):
            result.append(item)
    return result


def _padded(gray: np.ndarray, pad: int) -> np.ndarray:
    return cv2.copyMakeBorder(gray, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)


def _runs(flags: np.ndarray) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.concatenate(([0], flags.astype(np.int8), [0]))))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True))


def _gaps(room: Polygon, walls: np.ndarray, dark: np.ndarray, span: float) -> list[Gap]:
    """Where the wall around a room is interrupted: windows keep thin lines, doors do not."""
    distance = cv2.distanceTransform(walls, cv2.DIST_L2, 3)
    thickness = 2 * float(np.percentile(distance[walls > 0], 95))
    # The outline was straightened, so the wall may start a little inside or outside it.
    slack = int(max(6, 0.012 * span))
    reach = np.arange(-slack, int(slack + 1.6 * thickness) + 1)
    points = list(room.exterior.coords)
    if room.exterior.is_ccw:
        points.reverse()
    height, width = walls.shape
    found: list[Gap] = []
    for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
        length = float(np.hypot(x1 - x0, y1 - y0))
        if length < _OPENING_FRACTIONS[0] * span:
            continue
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        along = np.arange(int(length) + 1)
        # Reversed to clockwise in image axes, so (-uy, ux) points out of the room.
        xs = np.rint(x0 + ux * along[:, None] - uy * reach[None, :]).astype(int)
        ys = np.rint(y0 + uy * along[:, None] + ux * reach[None, :]).astype(int)
        xs, ys = np.clip(xs, 0, width - 1), np.clip(ys, 0, height - 1)
        solid = (walls[ys, xs] > 0).any(axis=1)
        # A few stray pixels do not divide one opening into two.
        for start, end in _runs(solid):
            if end - start < 4 and start > 0 and end < len(solid):
                solid[start:end] = False
        ink = dark[ys, xs] > 0
        strokes = ((ink[:, 1:] & ~ink[:, :-1]).sum(axis=1)) + ink[:, 0]
        for start, end in _runs(~solid):
            if not _OPENING_FRACTIONS[0] <= (end - start) / span <= _OPENING_FRACTIONS[1]:
                continue
            middle = strokes[start + 3 : end - 3]
            kind = (
                OpeningKind.WINDOW
                if middle.size and (middle >= 2).mean() > 0.6
                else OpeningKind.DOOR
            )
            found.append((
                kind,
                (x0 + ux * start, y0 + uy * start),
                (x0 + ux * end, y0 + uy * end),
            ))
    return found


def extract_rooms(image: Image.Image) -> list[Polygon]:
    return [room for room, _ in extract_plan(image)]


def extract_plan(image: Image.Image) -> list[tuple[Polygon, list[Gap]]]:
    gray = np.asarray(image.convert("L"))
    scale = min(1.0, _WORK_SIZE / max(gray.shape))
    if scale < 1.0:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    pad = int(max(gray.shape) * max(_GAP_FRACTIONS)) + 5
    padded = _padded(gray, pad)
    walls = _wall_mask(padded)
    _, dark = cv2.threshold(padded, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ys, xs = np.nonzero(walls)
    if xs.size == 0:
        return []
    span = max(np.ptp(xs), np.ptp(ys))
    best: list[Polygon] = []
    for fraction in _GAP_FRACTIONS:
        best = _merge(best, _rooms_for_gap(walls, max(3, int(span * fraction))))
    height, width = gray.shape

    def original(x: float, y: float) -> tuple[float, float]:
        return (
            min(max((x - pad) / scale, 0.0), width / scale),
            min(max((y - pad) / scale, 0.0), height / scale),
        )

    result = []
    for polygon in best:
        outline = Polygon([original(x, y) for x, y in polygon.exterior.coords[:-1]])
        gaps = [
            (kind, original(*start), original(*end))
            for kind, start, end in _gaps(polygon, walls, dark, float(span))
        ]
        result.append((outline, gaps))
    result.sort(key=lambda item: (round(item[0].centroid.y / 50), item[0].centroid.x))
    return result


def read_plan(image: Image.Image) -> FloorPlanAnalysis:
    """Room outlines, doors and windows. Room types and scale are left for the person."""
    plan = extract_plan(image)
    polygons = [polygon for polygon, _ in plan]
    method = "opencv-gap-closing"
    if not polygons:
        fallback = FloorPlanAnalyzer().analyze(image)
        detected = not any("fallback room" in warning for warning in fallback.warnings)
        polygons = (
            [Polygon([(p.x, p.y) for p in room.polygon]) for room in fallback.rooms]
            if detected
            else []
        )
        method = fallback.analysis_method
    rooms = [
        Room(
            id=f"room-{index}",
            room_type="room",
            polygon=[Point(x=x, y=y) for x, y in polygon.exterior.coords[:-1]],
            area=polygon.area,
        )
        for index, polygon in enumerate(polygons[:30], start=1)
    ]
    openings = [
        Opening(
            id=f"room-{index}-{kind.value}-{number}",
            kind=kind,
            start=Point(x=start[0], y=start[1]),
            end=Point(x=end[0], y=end[1]),
        )
        for index, (_, gaps) in enumerate(plan[:30], start=1)
        for number, (kind, start, end) in enumerate(gaps[:20], start=1)
    ]
    warnings = [] if rooms else ["No enclosed rooms were found; draw them on the plan"]
    return FloorPlanAnalysis(
        source_width=image.width,
        source_height=image.height,
        rooms=rooms,
        openings=openings,
        warnings=warnings,
        analysis_method=method,
    )
