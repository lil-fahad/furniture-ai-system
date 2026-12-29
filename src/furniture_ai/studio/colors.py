"""The colour of a product, read from its listing photo, and how close two colours look."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from statistics import median
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from PIL import Image, UnidentifiedImageError

from furniture_ai.studio.contracts import StudioProduct
from furniture_ai.studio.photo3d import download_listing_photo

_SIDE = 48
_MAX_PHOTO_BYTES = 4_000_000

RGB = tuple[int, int, int]


def _small(url: str) -> str:
    parts = urlsplit(url)
    if parts.netloc != "cdn.shopify.com":
        return url
    return urlunsplit(
        parts._replace(query=urlencode(dict(parse_qsl(parts.query)) | {"width": "160"}))
    )


def main_color(photo: Image.Image, category: str) -> str | None:
    """The median colour of the photo's middle, which is nearly always the product."""
    width, height = photo.size
    # A television usually fills the middle of a TV stand's photo.
    top = 0.6 if category == "tv_stand" else 0.38
    middle = photo.convert("RGB").resize(
        (_SIDE, _SIDE),
        box=(width * 0.3, height * top, width * 0.7, height * (top + 0.25)),
    )
    raw = middle.tobytes()
    # Pure white is the studio backdrop, not the product.
    pixels = [
        raw[i : i + 3] for i in range(0, len(raw), 3) if min(raw[i : i + 3]) < 244
    ]
    if len(pixels) < _SIDE * _SIDE * 0.12:
        return None
    return "#" + "".join(f"{int(median(pixel[c] for pixel in pixels)):02x}" for c in range(3))


def photo_color(url: str, category: str) -> str | None:
    try:
        data, _ = download_listing_photo(_small(url), _MAX_PHOTO_BYTES)
        with Image.open(BytesIO(data)) as photo:
            return main_color(photo, category)
    except (ValueError, OSError, UnidentifiedImageError, Image.DecompressionBombError):
        return None


def with_colors(products: Sequence[StudioProduct]) -> list[StudioProduct]:
    def one(product: StudioProduct) -> StudioProduct:
        if product.color or not product.image_url:
            return product
        return product.model_copy(
            update={"color": photo_color(product.image_url, product.category)}
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(one, products))


def _lab(color: str) -> tuple[float, float, float]:
    def linear(value: int) -> float:
        part = value / 255
        return part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4

    def bend(value: float) -> float:
        return value ** (1 / 3) if value > 0.008856 else 7.787 * value + 16 / 116

    r, g, b = (linear(int(color[i : i + 2], 16)) for i in (1, 3, 5))
    x = bend((0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047)
    y = bend(0.2126 * r + 0.7152 * g + 0.0722 * b)
    z = bend((0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883)
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


def difference(first: str, second: str) -> float:
    """CIE76: about 2 is barely visible, 25 is plainly another colour."""
    total = sum((a - b) ** 2 for a, b in zip(_lab(first), _lab(second), strict=True))
    return float(total**0.5)


def shared_tone(groups: Iterable[Sequence[str]], direction: str | None) -> str | None:
    """The colour every kind of piece can come closest to, leaning to the chosen style."""
    choices = [list(group) for group in groups if group]
    candidates = {color for group in choices for color in group}
    if not candidates:
        return direction

    def cost(color: str) -> tuple[float, str]:
        total = sum(min(difference(color, other) for other in group) for group in choices)
        lean = difference(color, direction) if direction else 0
        return total + lean * max(1, len(choices) / 2), color

    return min(candidates, key=cost)
