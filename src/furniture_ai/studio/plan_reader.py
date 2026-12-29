"""Find rooms on a plan whose doors and windows leave gaps in the walls."""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image
from shapely.geometry import Polygon

from furniture_ai.contracts import FloorPlanAnalysis, Point, Room
from furniture_ai.floorplan import FloorPlanAnalyzer

_GAP_FRACTIONS = (0.03, 0.05, 0.07, 0.09, 0.12, 0.15, 0.18, 0.22)
_WORK_SIZE = 1000
_MIN_ROOM_FRACTION = 0.012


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


def extract_rooms(image: Image.Image) -> list[Polygon]:
    gray = np.asarray(image.convert("L"))
    scale = min(1.0, _WORK_SIZE / max(gray.shape))
    if scale < 1.0:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    pad = int(max(gray.shape) * max(_GAP_FRACTIONS)) + 5
    walls = _wall_mask(_padded(gray, pad))
    ys, xs = np.nonzero(walls)
    if xs.size == 0:
        return []
    span = max(np.ptp(xs), np.ptp(ys))
    best: list[Polygon] = []
    for fraction in _GAP_FRACTIONS:
        best = _merge(best, _rooms_for_gap(walls, max(3, int(span * fraction))))
    height, width = gray.shape
    result = []
    for polygon in best:
        points = [
            (
                min(max((x - pad) / scale, 0.0), width / scale),
                min(max((y - pad) / scale, 0.0), height / scale),
            )
            for x, y in polygon.exterior.coords[:-1]
        ]
        result.append(Polygon(points))
    result.sort(key=lambda p: (round(p.centroid.y / 50), p.centroid.x))
    return result


def read_plan(image: Image.Image) -> FloorPlanAnalysis:
    """Return room outlines only. Room types and scale are left for the person."""
    polygons = extract_rooms(image)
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
    warnings = [] if rooms else ["No enclosed rooms were found; draw them on the plan"]
    return FloorPlanAnalysis(
        source_width=image.width,
        source_height=image.height,
        rooms=rooms,
        warnings=warnings,
        analysis_method=method,
    )
