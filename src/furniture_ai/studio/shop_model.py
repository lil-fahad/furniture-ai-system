"""The 3D model a shop publishes with its own listing: the product itself, at true size."""

from __future__ import annotations

import json
import struct
from typing import Any
from urllib.parse import urlsplit
from urllib.request import build_opener

import numpy as np

from furniture_ai.studio.photo3d import _NoRedirect
from furniture_ai.studio.sizes import ParsedSize, plausible

_MAX_HEADER = 8_000_000
_MAX_CORNERS = 200_000
# These look the same from both ends, so their long side faces the seats.
_LONG_SIDE_FIRST = {"coffee_table", "dining_table", "rug", "console_table"}
Matrix = Any


def is_shop_model(url: str) -> bool:
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.netloc == "cdn.shopify.com"
        and parts.path.startswith("/3d/models/")
        and parts.path.lower().endswith(".glb")
    )


def read_header(url: str) -> dict[str, Any]:
    """Only the description at the start of the file; the shapes stay with the shop."""
    if not is_shop_model(url):
        raise ValueError("Not a shop model")
    try:
        with build_opener(_NoRedirect).open(url, timeout=20) as response:
            start = response.read(20)
            if len(start) < 20 or start[:4] != b"glTF" or start[16:20] != b"JSON":
                raise ValueError("Not a GLB file")
            length = struct.unpack("<I", start[12:16])[0]
            if length > _MAX_HEADER:
                raise ValueError("The model description is too large")
            header = json.loads(response.read(length))
    except OSError as exc:
        raise ValueError("The shop model could not be read") from exc
    if not isinstance(header, dict):
        raise ValueError("Not a GLB file")
    return header


def _matrix(node: dict[str, Any]) -> Matrix:
    if "matrix" in node:
        return np.array(node["matrix"], dtype=float).reshape(4, 4).T
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    turn = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])
    result = np.eye(4)
    result[:3, :3] = turn * np.array(node.get("scale", (1, 1, 1)), dtype=float)
    result[:3, 3] = node.get("translation", (0, 0, 0))
    return result


def extent_cm(header: dict[str, Any]) -> tuple[float, float, float]:
    """Width, height and depth of the whole model. glTF is in metres with y up."""
    nodes, meshes = header.get("nodes", []), header.get("meshes", [])
    accessors, scenes = header.get("accessors", []), header.get("scenes", [])
    points = []

    def walk(index: int, parent: Matrix, depth: int) -> None:
        if depth > 32:
            raise ValueError("The model is nested too deeply")
        if len(points) > _MAX_CORNERS:
            raise ValueError("The model has too many parts")
        node = nodes[index]
        here = parent @ _matrix(node)
        if "mesh" in node:
            for part in meshes[node["mesh"]]["primitives"]:
                box = accessors[part["attributes"]["POSITION"]]
                low, high = box["min"], box["max"]
                for corner in range(8):
                    at = [(high if corner >> axis & 1 else low)[axis] for axis in range(3)]
                    points.append((here @ np.array([*at, 1.0]))[:3])
        for child in node.get("children", []):
            walk(child, here, depth + 1)

    for root in scenes[header.get("scene", 0)]["nodes"]:
        walk(root, np.eye(4), 0)
    size = np.ptp(np.array(points), axis=0) * 100
    if not np.isfinite(size).all():
        raise ValueError("The model has no usable size")
    return float(size[0]), float(size[1]), float(size[2])


def size_from_model(url: str, category: str) -> tuple[ParsedSize, int] | None:
    """The product's size, and the quarter turns that put its front forwards."""
    try:
        width, height, depth = extent_cm(read_header(url))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None
    if category == "wall_art" and height < depth / 5:
        # Pictures are often modelled lying on their back; the viewer stands them up.
        height, depth = depth, height
    ways = [(width, depth, 0), (depth, width, 1)]
    if category in _LONG_SIDE_FIRST and depth > width:
        ways.reverse()
    for across, along, turn in ways:
        if plausible(category, across, along):
            return (
                ParsedSize(round(across, 1), round(along, 1), round(height, 1), ""),
                turn,
            )
    return None
