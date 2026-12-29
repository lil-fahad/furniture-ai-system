"""Live Alibaba listings through SearchApi, a paid third-party search service.

Alibaba's terms do not allow robots to collect listings without its written
permission, so this app never crawls the site itself. ``alibaba_api`` uses Alibaba's
own API instead, for owners whose application Alibaba has approved. Without
a key this module does nothing: it never returns sample or generated products.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus, urlencode, urlsplit
from urllib.request import Request, urlopen

from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from furniture_ai.studio.contracts import (
    ProductFetchResult,
    ProductSource,
    SizeSource,
    StudioProduct,
    alibaba_product_id,
    alibaba_url,
)
from furniture_ai.studio.programs import CATEGORIES
from furniture_ai.studio.sizes import size_from_attributes

_ENDPOINT = "https://www.searchapi.io/api/v1/search"
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
# Each lookup is billed, so a category is given up after this many listings.
_DETAILS_PER_CATEGORY = 3


class MarketplaceSettings(BaseSettings):
    searchapi_api_key: SecretStr | None = None

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    @property
    def configured(self) -> bool:
        key = self.searchapi_api_key
        return key is not None and bool(key.get_secret_value().strip())


@lru_cache(maxsize=1)
def get_marketplace_settings() -> MarketplaceSettings:
    return MarketplaceSettings()


class MarketplaceUnavailable(RuntimeError):
    """The marketplace cannot be used until configuration changes."""


class MarketplaceError(RuntimeError):
    """A lookup failed; the message is safe to show."""


Transport = Callable[[dict[str, str], str], dict[str, Any]]
# Orders search rows ({"id", "title"}) best first and returns their ids.
Ranker = Callable[[str, list[dict[str, Any]]], list[str]]


def _http_get(params: dict[str, str], key: str) -> dict[str, Any]:
    request = Request(
        f"{_ENDPOINT}?{urlencode(params)}",
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    try:
        with urlopen(request, timeout=45) as response:  # noqa: S310 - fixed https host
            body = response.read(_MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        if exc.code in {401, 403}:
            raise MarketplaceUnavailable("The marketplace key was rejected") from exc
        if exc.code == 429:
            raise MarketplaceError("The marketplace request limit was reached") from exc
        raise MarketplaceError(f"The marketplace returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise MarketplaceError("The marketplace could not be reached") from exc
    if len(body) > _MAX_RESPONSE_BYTES:
        raise MarketplaceError("The marketplace response was too large")
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise MarketplaceError("The marketplace response was not valid JSON") from exc
    if not isinstance(payload, dict):
        raise MarketplaceError("The marketplace response had an unexpected shape")
    return payload


def search_page_url(
    category: str, width_cm: float | None = None, *, query: str | None = None
) -> str:
    query = query or CATEGORIES[category].search_query
    if width_cm:
        query = f"{query} {round(width_cm)}cm"
    return f"https://www.alibaba.com/trade/search?SearchText={quote_plus(query)}"


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if value >= 0 else None


def _text(value: object, limit: int) -> str | None:
    return value.strip()[:limit] or None if isinstance(value, str) else None


def _image(value: object) -> str | None:
    text = _text(value, 2000)
    if text is None:
        return None
    if text.startswith("//"):
        text = f"https:{text}"
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    return text if parts.scheme == "https" and host.endswith(".alicdn.com") else None


def _attributes(product: dict[str, Any]) -> list[tuple[str, str]]:
    pairs = []
    for key in ("key_attributes", "specifications"):
        entries = product.get(key)
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict):
                pairs.append((str(entry.get("name", "")), str(entry.get("value", ""))))
    return pairs


def product_from_detail(payload: dict[str, Any], category: str) -> StudioProduct:
    product = payload.get("product")
    if not isinstance(product, dict):
        raise MarketplaceError("The listing has no product details")
    supplier = payload.get("supplier")
    if not isinstance(supplier, dict):
        supplier = product.get("supplier")
    supplier = supplier if isinstance(supplier, dict) else {}
    images = product.get("images")
    first_image = images[0] if isinstance(images, list) and images else product.get("thumbnail")
    size = size_from_attributes(_attributes(product), category)
    moq = _number(product.get("extracted_minimum_order"))
    verified = supplier.get("is_verified")
    try:
        url = alibaba_url(str(product.get("link", "")))
        if alibaba_product_id(url) != str(product.get("product_id")):
            raise ValueError("The listing link and id disagree")
        return StudioProduct(
            id=str(product.get("product_id")),
            title=_text(product.get("title"), 400) or "",
            category=category,
            url=url,
            image_url=_image(first_image),
            price_min_usd=_number(product.get("extracted_price_min")),
            price_max_usd=_number(product.get("extracted_price_max")),
            minimum_order=int(moq) if moq and moq >= 1 else None,
            unit=_text(product.get("unit"), 60),
            supplier_name=_text(supplier.get("name"), 300),
            supplier_verified=verified if isinstance(verified, bool) else None,
            width_cm=size.width_cm if size else None,
            depth_cm=size.depth_cm if size else None,
            height_cm=size.height_cm if size else None,
            size_source=SizeSource.LISTING if size else SizeSource.UNKNOWN,
            size_text=size.raw if size else None,
            source=ProductSource.MARKETPLACE_API,
            retrieved_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
    except (ValueError, ValidationError) as exc:
        raise MarketplaceError("The listing is missing a usable link, id or title") from exc


class MarketplaceClient:
    def __init__(
        self, settings: MarketplaceSettings, *, transport: Transport = _http_get
    ) -> None:
        if not settings.configured or settings.searchapi_api_key is None:
            raise MarketplaceUnavailable("SEARCHAPI_API_KEY is not configured")
        self._key = settings.searchapi_api_key.get_secret_value().strip()
        self._transport = transport
        self.lookups = 0

    def _get(self, **params: str) -> dict[str, Any]:
        self.lookups += 1
        return self._transport(params, self._key)

    def search(
        self, category: str, query: str, *, price_max_usd: float | None = None
    ) -> list[dict[str, Any]]:
        params = {"engine": "alibaba_search", "q": query[:200], "currency": "USD", "num": "20"}
        if price_max_usd is not None:
            params["price_max"] = f"{price_max_usd:g}"
        results = self._get(**params).get("organic_results")
        rows = [
            row for row in (results if isinstance(results, list) else []) if isinstance(row, dict)
        ]
        # A home needs one or two of each piece, so low minimum orders go first.
        rows.sort(key=lambda row: _number(row.get("extracted_minimum_order")) or 1e9)
        unique = {str(row.get("product_id", "")): row for row in reversed(rows)}
        return [
            {"id": key, "title": _text(row.get("title"), 200) or ""}
            for key, row in reversed(unique.items())
            if key.isdigit()
        ]

    def detail(self, product_id: str, category: str) -> StudioProduct:
        payload = self._get(
            engine="alibaba_product", product_id=product_id, language="en", currency="USD"
        )
        return product_from_detail(payload, category)

    def fetch(
        self,
        categories: list[str],
        *,
        style: str = "",
        price_max_usd: float | None = None,
        queries: dict[str, str] | None = None,
        rank: Ranker | None = None,
    ) -> ProductFetchResult:
        """Find one listing per category, preferring one that states its size."""
        products: list[StudioProduct] = []
        without_result: list[str] = []
        for category in categories:
            unsized: StudioProduct | None = None
            chosen: StudioProduct | None = None
            try:
                query = (queries or {}).get(category) or " ".join(
                    f"{style} {CATEGORIES[category].search_query}".split()
                )
                rows = self.search(category, query, price_max_usd=price_max_usd)
            except MarketplaceError:
                if not products:
                    raise
                without_result.append(category)
                continue
            ids = [row["id"] for row in rows]
            if rank and rows:
                ids = rank(category, rows)
            for product_id in ids[:_DETAILS_PER_CATEGORY]:
                try:
                    product = self.detail(product_id, category)
                except MarketplaceError:
                    continue
                if product.placeable:
                    chosen = product
                    break
                unsized = unsized or product
            chosen = chosen or unsized
            if chosen is None:
                without_result.append(category)
            else:
                products.append(chosen)
        return ProductFetchResult(
            products=products, without_result=without_result, lookups_used=self.lookups
        )
