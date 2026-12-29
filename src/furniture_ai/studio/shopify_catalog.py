"""Live furniture from Shopify's Global Catalog, the search service it offers to agents.

No key or company is needed. Its guidelines shape this module: results are only shown to the
shopper, links stay exactly as returned, prices are kept for 10 minutes and other listing
text for a day, and nothing is collected in bulk. ``refresh`` renews saved products by id.
https://shopify.dev/docs/agents/catalog
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from furniture_ai.studio.contracts import (
    ModelSource,
    ProductFetchResult,
    ProductSource,
    SizeSource,
    StudioProduct,
)
from furniture_ai.studio.exchange import rates
from furniture_ai.studio.marketplace import (
    MarketplaceError,
    MarketplaceUnavailable,
    Ranker,
)
from furniture_ai.studio.programs import CATEGORIES, SAR_PER_USD, model_words, search_words
from furniture_ai.studio.shop_model import is_shop_model, size_from_model
from furniture_ai.studio.sizes import size_from_text, usual_size

_ENDPOINT = "https://catalog.shopify.com/api/ucp/mcp"
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_PRICE_AGE = timedelta(minutes=10)
_LISTING_AGE = timedelta(hours=24)
_KEPT_PER_CATEGORY = 8
_KEPT_MODELS = 4
_ENOUGH = 4
# A whole home needs dozens of searches, and the catalogue sometimes asks for a pause.
_PAUSES = (1.5, 4.0)
# Currencies with an official dollar peg convert exactly; others are shown as the shop states.
_PER_USD = {"USD": 1.0, "SAR": SAR_PER_USD, "AED": 3.6725, "QAR": 3.64, "BHD": 0.376, "OMR": 0.3845}
_THREE_DECIMALS = {"BHD", "KWD", "OMR", "JOD", "TND", "IQD", "LYD"}
_NO_DECIMALS = {"JPY", "KRW", "VND", "CLP", "ISK", "PYG", "UGX", "XAF", "XOF"}

# The title must name the piece itself. Below the price floor, listings for a full-size piece
# are nearly always parts, toys or shops that never deliver.
_PIECES: dict[str, tuple[str, float]] = {
    "sofa": (r"sofa|couch|loveseat|settee|sectional|majlis|كنب", 120),
    "armchair": (r"arm ?chair|accent chair|lounge chair|club chair|كرسي", 50),
    "coffee_table": (r"coffee table|cocktail table|cent(?:er|re) table|طاولة", 30),
    "tv_stand": (
        r"tv (?:\w+ ){0,2}?(?:stand|unit|cabinet|console|table|bench)|media console|تلفزيون", 50
    ),
    "majlis_sofa": (r"majlis|sofa|floor seating|floor couch|مجلس|جلس", 120),
    "bed": (r"\bbed\b|bedframe|سرير", 90),
    "nightstand": (r"night ?stand|bedside|كومود", 25),
    "wardrobe": (r"wardrobe|armoire|closet|دولاب|خزان", 80),
    "dresser": (r"dresser|vanity|chest of (?:\w+ )?drawers|تسريح", 50),
    "dining_table": (r"dining (?:\w+ )?table|table|طاولة", 80),
    "dining_chair": (r"chair|كرسي", 25),
    "desk": (r"desk|مكتب", 40),
    "office_chair": (r"chair|كرسي", 40),
    "bookcase": (r"book ?(?:case|shelf|shelves)|shelving|مكتبة", 40),
    "bathroom_vanity": (r"vanity|مغسل", 80),
    "console_table": (r"console|entry(?:way)? table|laptop table|كونسول", 40),
    "storage_cabinet": (r"cabinet|sideboard|cupboard|خزان", 50),
    "sideboard": (r"sideboard|buffet|credenza|cabinet|بوفيه", 60),
    "rug": (r"\brugs?\b|carpet|kilim|سجاد", 30),
    "side_table": (r"(?:side|end|accent|snack) table|طاولة", 20),
    "floor_lamp": (r"floor (?:\w+ )?lamp|standing lamp|أباجور|مصباح", 25),
    "wall_art": (r"art|print|painting|picture|canvas|poster|لوح", 15),
    "plant": (r"plant|tree|palm|monstera|نبت|شجر", 25),
}
# Pieces the names above would let in: work chairs at a dining table, wardrobes without doors.
_OTHER_PIECE = {
    "dining_chair": re.compile(r"\b(?:office|swivel|desk|gaming|arm ?chair)\b", re.IGNORECASE),
    "wardrobe": re.compile(r"\bwardrobe frame\b|\bopen wardrobe\b", re.IGNORECASE),
}
# Corner and set listings state the size of one part, not the floor they take.
_NOT_FURNITURE = re.compile(
    r"\b(?:[lu][ -]?shaped?|sectional|corner sofa|modular|set of [2-9]|"
    r"[2-9][ -]?piece|covers?|slipcovers?|"
    r"protector|mounts?|brackets?|replacement|legs? only|hardware|"
    r"used|refurbished|pre-?owned|second[ -]?hand|"
    r"miniature|doll|dollhouse|barbie|toys?|pet|dog|cat|bedding|sheets?|duvet|mattress topper|"
    r"swatch|sample|poster|pattern pdf|plans?|digital|3d model|print|outdoor|patio|set of screws|"
    r"legs|feet|casters?|runner|tablecloth|pillow ?cases?|cushion covers?|baby|crib)\b",
    re.IGNORECASE,
)


class ShopifyCatalogSettings(BaseSettings):
    shopify_catalog: bool = True
    # Who is asking. A published app serves its own at /studio/agent-profile.json.
    shopify_agent_profile: str = (
        "https://shopify.dev/ucp/agent-profiles/examples/2026-08-25/valid-with-capabilities.json"
    )
    shopify_ship_to: str = Field(default="SA", pattern=r"^[A-Z]{2}$")

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )


@lru_cache(maxsize=1)
def get_shopify_settings() -> ShopifyCatalogSettings:
    return ShopifyCatalogSettings()


Call = Callable[[str, dict[str, Any]], dict[str, Any]]


def agent_profile() -> dict[str, Any]:
    """This app's public description, limited to reading the catalogue."""
    version = "2026-08-25"
    spec = f"https://ucp.dev/{version}"
    schema = f"{spec}/schemas/shopping"
    searches = ["dev.ucp.shopping.catalog.lookup", "dev.ucp.shopping.catalog.search"]
    return {
        "ucp": {
            "version": version,
            "services": {
                "dev.ucp.shopping": [
                    {
                        "version": version,
                        "spec": f"{spec}/specification/overview",
                        "transport": "mcp",
                        "schema": f"{spec}/services/shopping/mcp.openrpc.json",
                    }
                ]
            },
            "capabilities": {
                **{
                    f"dev.ucp.shopping.catalog.{name}": [
                        {
                            "version": version,
                            "spec": f"{spec}/specification/catalog/{name}",
                            "schema": f"{schema}/catalog_{name}.json",
                        }
                    ]
                    for name in ("search", "lookup")
                },
                "dev.shopify.catalog.global": [
                    {
                        "version": version,
                        "spec": "https://shopify.dev/docs/agents/catalog/global-catalog",
                        "schema": f"https://shopify.dev/ucp/schemas/{version}/shopify_catalog_global.json",
                        "extends": searches,
                    }
                ],
            },
            "payment_handlers": {},
        }
    }


def _dicts(value: object) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _price(value: object) -> tuple[float | None, str | None, bool]:
    """Dollars, the shop's own words, and whether the dollars are a daily conversion."""
    if not isinstance(value, dict):
        return None, None, False
    amount, currency = value.get("amount"), str(value.get("currency", ""))
    if not isinstance(amount, int) or amount <= 0 or not re.fullmatch(r"[A-Z]{3}", currency):
        return None, None, False
    digits = 3 if currency in _THREE_DECIMALS else 0 if currency in _NO_DECIMALS else 2
    real = amount / 10**digits
    rate = _PER_USD.get(currency)
    text = f"{real:,.{digits}f} {currency}"
    if rate:
        return round(real / rate, 2), text, False
    dollars = rates.dollars(real, currency)
    return dollars, text, dollars is not None


def _image(product: dict[str, Any], variant: dict[str, Any]) -> str | None:
    for media in [*_dicts(variant.get("media")), *_dicts(product.get("media"))]:
        parts = urlsplit(str(media.get("url", "")))
        if media.get("type") != "image" or parts.scheme != "https":
            continue
        if parts.netloc == "cdn.shopify.com":
            # Shopify's CDN resizes on request, which keeps phones from loading 4 MB photos.
            query = dict(parse_qsl(parts.query)) | {"width": "800"}
            return urlunsplit(parts._replace(query=urlencode(query)))
    return None


def _model(product: dict[str, Any], variant: dict[str, Any]) -> str | None:
    """The shop's own 3D file of this product, in the one format browsers read."""
    for media in [*_dicts(variant.get("media")), *_dicts(product.get("media"))]:
        if media.get("type") != "model_3d":
            continue
        for source in [*_dicts(media.get("sources")), media]:
            url = str(source.get("url", ""))
            if is_shop_model(url):
                return url
    return None


def _plain(description: object) -> str:
    if not isinstance(description, dict):
        return ""
    return str(description.get("html") or description.get("plain") or "")


def product_from_catalog(
    entry: dict[str, Any], category: str, *, style: str | None = None
) -> StudioProduct:
    match = re.fullmatch(r"gid://shopify/p/([A-Za-z0-9]{6,60})", str(entry.get("id", "")))
    variant = next(iter(_dicts(entry.get("variants"))), None)
    if match is None or variant is None:
        raise MarketplaceError("The catalogue entry has no product id or variant")
    options = " ".join(
        f"{option.get('label', '')}" for option in _dicts(variant.get("options"))
    )
    title = " ".join(str(entry.get("title", "")).split())[:400]
    size = size_from_text(
        f"{title}\n{variant.get('title', '')}\n{options}",
        f"{_plain(entry.get('description'))}\n{_plain(variant.get('description'))}",
        category,
    )
    model = _model(entry, variant)
    source = SizeSource.LISTING if size else SizeSource.UNKNOWN
    if size is None:
        size = usual_size(f"{options} {title}", category)
        source = SizeSource.USUAL if size else source
    usd, price_text, converted = _price(variant.get("price"))
    seller = variant.get("seller")
    seller = seller if isinstance(seller, dict) else {}
    try:
        return StudioProduct(
            id=f"shopify-{match.group(1)}",
            title=title,
            category=category,
            url=str(variant.get("url", "")),
            image_url=_image(entry, variant),
            price_min_usd=usd,
            price_max_usd=usd,
            price_text=price_text,
            price_converted=converted,
            model_url=model,
            model_source=ModelSource.SHOP if model else None,
            supplier_name=str(seller.get("name") or "").strip()[:300] or None,
            supplier_url=str(seller.get("url") or "") or None,
            width_cm=size.width_cm if size else None,
            depth_cm=size.depth_cm if size else None,
            height_cm=size.height_cm if size else None,
            size_source=source,
            size_text=(size.raw or None) if size else None,
            source=ProductSource.SHOPIFY_CATALOG,
            style=style,
            retrieved_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
    except ValidationError as exc:
        raise MarketplaceError("The catalogue entry has no usable link or title") from exc


# Words that rule out furniture but are ordinary for these pieces.
_ORDINARY = {
    "wall_art": re.compile(r"\b(?:poster|print|digital|pattern pdf|plans?)\b", re.IGNORECASE),
    "rug": re.compile(r"\b(?:print|outdoor|patio|pet)\b", re.IGNORECASE),
    # Artificial plants are often sold as "in/outdoor".
    "plant": re.compile(r"\boutdoor\b", re.IGNORECASE),
}
_ONLY_A_FILE = re.compile(r"download|printable|\bset of\b|\bpieces?\b|\bpack\b", re.IGNORECASE)


def _measured(product: StudioProduct) -> StudioProduct:
    """Take the size from the shop's 3D file, which shows exactly what is delivered."""
    if not product.model_url:
        return product
    found = size_from_model(product.model_url, product.category)
    if found is None:
        # A model at the wrong scale is not this piece, so the simple shape stays.
        return product.model_copy(update={"model_url": None, "model_source": None})
    size, turn = found
    flat = product.category in {"rug", "wall_art"}
    return product.model_copy(update={
        "width_cm": size.width_cm, "depth_cm": size.depth_cm,
        "height_cm": size.height_cm if size.height_cm and not (flat and size.height_cm < 1) else 1,
        "size_source": SizeSource.MODEL, "size_text": None, "model_turn": turn,
    })


def _suits(product: StudioProduct, category: str, price_max_usd: float | None) -> bool:
    names, floor = _PIECES[category]
    if category == "wall_art" and _ONLY_A_FILE.search(product.title):
        return False
    ordinary = _ORDINARY.get(category)
    title = ordinary.sub(" ", product.title) if ordinary else product.title
    price = product.price_max_usd
    unsuited = _OTHER_PIECE.get(category)
    return bool(
        not (unsuited and unsuited.search(product.title))
        and re.search(names, product.title, re.IGNORECASE)
        and not _NOT_FURNITURE.search(title)
        and (price is None or price >= floor)
        and (price_max_usd is None or (price is not None and price <= price_max_usd))
    )


class ShopifyCatalog:
    def __init__(self, settings: ShopifyCatalogSettings, *, call: Call | None = None) -> None:
        if not settings.shopify_catalog:
            raise MarketplaceUnavailable("The Shopify catalogue is turned off")
        self._settings = settings
        self._call = call or self._post
        self.lookups = 0

    def _post(self, tool: str, catalog: dict[str, Any]) -> dict[str, Any]:
        profile = {"ucp-agent": {"profile": self._settings.shopify_agent_profile}}
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": {"meta": profile, "catalog": catalog}},
        }
        request = Request(
            _ENDPOINT,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            for wait in (*_PAUSES, None):
                try:
                    with urlopen(request, timeout=20) as response:  # noqa: S310 - fixed host
                        raw = response.read(_MAX_RESPONSE_BYTES + 1)
                    break
                except HTTPError as exc:
                    if exc.code != 429 or wait is None:
                        raise
                    time.sleep(wait)
            payload = json.loads(raw) if len(raw) <= _MAX_RESPONSE_BYTES else None
        except HTTPError as exc:
            if exc.code == 429:
                raise MarketplaceError("The marketplace request limit was reached") from exc
            raise MarketplaceError(f"The marketplace returned HTTP {exc.code}") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise MarketplaceError("The marketplace could not be reached") from exc
        result = payload.get("result") if isinstance(payload, dict) else None
        content = result.get("structuredContent") if isinstance(result, dict) else None
        if not isinstance(content, dict) or not isinstance(content.get("products"), list):
            raise MarketplaceError("The marketplace response had an unexpected shape")
        return content

    def _context(self) -> dict[str, str]:
        return {
            "address_country": self._settings.shopify_ship_to, "currency": "USD", "language": "en"
        }

    def search(
        self,
        query: str,
        category: str,
        *,
        price_max_usd: float | None = None,
        style: str | None = None,
        stated_new: bool = True,
    ) -> list[StudioProduct]:
        """Products that can be shipped to the buyer's country, best match first."""
        self.lookups += 1
        filters: dict[str, Any] = {
            "available": True, "ships_to": {"country": self._settings.shopify_ship_to}
        }
        if stated_new:
            filters["condition"] = ["new"]
        content = self._call(
            "search_catalog",
            {
                "query": query[:200],
                "context": self._context(),
                "filters": filters,
                "pagination": {"limit": 10},
            },
        )
        found = {}
        for entry in _dicts(content["products"]):
            try:
                product = product_from_catalog(entry, category, style=style)
            except MarketplaceError:
                continue
            if _suits(product, category, price_max_usd):
                found.setdefault(product.id, product)
        return list(found.values())

    def fetch(
        self,
        categories: list[str],
        *,
        style: str = "",
        price_max_usd: float | None = None,
        queries: dict[str, str] | None = None,
        rank: Ranker | None = None,
    ) -> ProductFetchResult:
        """A few alternatives per category, preferring those with a stated size and price."""

        def ready(product: StudioProduct) -> bool:
            return (
                product.size_source in {SizeSource.LISTING, SizeSource.MODEL}
                and product.price_max_usd is not None
                and product.price_max_usd <= CATEGORIES[product.category].sensible_usd
            )

        def one(category: str) -> list[StudioProduct]:
            query = (queries or {}).get(category) or search_words(category, style)
            def look(words: str, **options: bool) -> list[StudioProduct]:
                return self.search(
                    words, category, price_max_usd=price_max_usd, style=style[:40] or None,
                    **options,
                )

            found: list[StudioProduct] = []
            # A colour in the words can hide the only usable models, so it is tried without.
            exact = () if queries else (model_words(category, style), model_words(category))
            for words in dict.fromkeys(exact):
                # Shops with 3D files often leave the condition out.
                with_model = [p for p in look(words, stated_new=False) if p.model_url]
                with ThreadPoolExecutor(max_workers=_KEPT_MODELS) as pool:
                    found = [
                        p for p in pool.map(_measured, with_model[:_KEPT_MODELS]) if p.model_url
                    ]
                if found:
                    break
            exact_count = len(found)
            # Many shops leave the size out, so later searches ask for it, then drop the style.
            spec = CATEGORIES[category]
            plain = f"{spec.second_query or spec.search_query} dimensions width depth cm"
            for words in (query, f"{query} dimensions cm", plain):
                known = {product.id for product in found}
                found += [product for product in look(words) if product.id not in known]
                if sum(map(ready, found)) >= _ENOUGH + exact_count:
                    break
            if rank and found:
                order = rank(category, [{"id": p.id, "title": p.title} for p in found])
                found = [p for key in order for p in found if p.id == key] or found
            usable = [p for p in found if ready(p)] or [
                p for p in found if p.placeable and p.price_max_usd is not None
            ]
            if not any(ready(p) for p in usable):
                # Only dear ones or estimates: a stated size first, then the lower price.
                usable.sort(key=lambda p: (
                    p.size_source is not SizeSource.LISTING, p.price_max_usd or 0
                ))
            return usable[:_KEPT_PER_CATEGORY] or found[:1]

        products: list[StudioProduct] = []
        without_result: list[str] = []
        failure: MarketplaceError | None = None
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [(category, pool.submit(one, category)) for category in categories]
            for category, job in jobs:
                try:
                    found = job.result()
                except MarketplaceError as exc:
                    failure, found = exc, []
                products += found
                if not found:
                    without_result.append(category)
        if failure and not products:
            raise failure
        return ProductFetchResult(
            products=products, without_result=without_result, lookups_used=self.lookups
        )

    def lookup(self, products: Iterable[StudioProduct]) -> dict[str, StudioProduct]:
        """Current details for saved products, by id. Withdrawn listings are left out."""
        saved = {product.id: product for product in products}
        ids = list(saved)
        fresh = {}
        for start in range(0, len(ids), 10):
            self.lookups += 1
            batch = [
                f"gid://shopify/p/{key.removeprefix('shopify-')}"
                for key in ids[start:start + 10]
            ]
            content = self._call("lookup_catalog", {"ids": batch, "context": self._context()})
            for entry in _dicts(content["products"]):
                key = f"shopify-{str(entry.get('id', '')).rsplit('/', 1)[-1]}"
                if key not in saved:
                    continue
                try:
                    fresh[key] = product_from_catalog(
                        entry, saved[key].category, style=saved[key].style
                    )
                except MarketplaceError:
                    continue
        return fresh


    def one(self, product_id: str, category: str, style: str | None) -> StudioProduct:
        """The current listing behind one search result."""
        gid = f"gid://shopify/p/{product_id.removeprefix('shopify-')}"
        content = self._call("lookup_catalog", {"ids": [gid], "context": self._context()})
        for entry in _dicts(content["products"]):
            if entry.get("id") == gid:
                return _measured(product_from_catalog(entry, category, style=style))
        raise MarketplaceError("The marketplace no longer has this product")


def _age(product: StudioProduct) -> timedelta:
    return datetime.now(UTC) - datetime.fromisoformat(product.retrieved_at)


def _keep_own_facts(fresh: StudioProduct, saved: StudioProduct) -> StudioProduct:
    kept: dict[str, Any] = {}
    if saved.model_source is not None and not (
        saved.model_source is ModelSource.SHOP and fresh.model_url != saved.model_url
    ):
        kept = {"model_source": saved.model_source, "model_turn": saved.model_turn}
    else:
        fresh = _measured(fresh)
        if fresh.model_url is None:
            kept = {"model_turn": saved.model_turn}
    if fresh.image_url == saved.image_url:
        kept["color"] = saved.color
    if saved.size_source in {SizeSource.USER, SizeSource.MODEL} or not fresh.placeable:
        for name in ("width_cm", "depth_cm", "height_cm", "size_source", "size_text"):
            kept[name] = getattr(saved, name)
    return fresh.model_copy(update=kept)


def refresh(products: list[StudioProduct], catalog: ShopifyCatalog | None) -> list[StudioProduct]:
    """Renew catalogue products whose price is older than 10 minutes.

    What cannot be renewed keeps its link and size but loses the stale price, and after a
    day also the listing's text and photo.
    """
    stale = [
        product
        for product in products
        if product.source is ProductSource.SHOPIFY_CATALOG and _age(product) > _PRICE_AGE
    ]
    if not stale:
        return products
    try:
        fresh = catalog.lookup(stale) if catalog else {}
    except MarketplaceError:
        fresh = {}
    renewed = {}
    for product in stale:
        if product.id in fresh:
            renewed[product.id] = _keep_own_facts(fresh[product.id], product)
            continue
        blank: dict[str, Any] = {"price_min_usd": None, "price_max_usd": None, "price_text": None}
        if _age(product) > _LISTING_AGE:
            label = CATEGORIES[product.category].label_ar
            blank |= {"title": label, "image_url": None, "color": None}
            if product.model_source is ModelSource.SHOP:
                blank |= {"model_url": None, "model_source": None}
        renewed[product.id] = product.model_copy(update=blank)
    return [renewed.get(product.id, product) for product in products]
