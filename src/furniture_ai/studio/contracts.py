from __future__ import annotations

import re
from enum import StrEnum
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from furniture_ai.contracts import FloorPlanAnalysis, LayoutValidationReport, OpeningKind, Point
from furniture_ai.studio.programs import CATEGORIES, ROOM_PROGRAMS, Layer
from furniture_ai.studio.sizes import plausible

MAX_ROOMS = 30


class Wall(StrEnum):
    TOP = "top"
    RIGHT = "right"
    BOTTOM = "bottom"
    LEFT = "left"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _known_room_type(value: str) -> str:
    if value not in ROOM_PROGRAMS:
        raise ValueError(f"Unknown room type; expected one of: {', '.join(ROOM_PROGRAMS)}")
    return value


def _known_category(value: str) -> str:
    if value not in CATEGORIES:
        raise ValueError(f"Unknown category; expected one of: {', '.join(CATEGORIES)}")
    return value


class WallOpening(_Strict):
    """A door or window measured along a wall, from its left or top corner."""

    kind: OpeningKind = OpeningKind.DOOR
    wall: Wall
    offset_cm: float = Field(ge=0, le=5000)
    width_cm: float = Field(default=90, ge=40, le=600)


class CornerCut(_Strict):
    """A rectangle missing from one corner, for L-shaped rooms."""

    corner: Literal["top_left", "top_right", "bottom_right", "bottom_left"]
    width_cm: float = Field(gt=0, le=5000)
    length_cm: float = Field(gt=0, le=5000)


class ManualRoom(_Strict):
    id: str = Field(min_length=1, max_length=60, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(default="", max_length=80)
    room_type: str
    width_cm: float = Field(ge=80, le=5000)
    length_cm: float = Field(ge=80, le=5000)
    cut: CornerCut | None = None
    openings: list[WallOpening] = Field(default_factory=list, max_length=12)

    _type = field_validator("room_type")(_known_room_type)

    @model_validator(mode="after")
    def geometry_is_consistent(self) -> Self:
        for opening in self.openings:
            along = (
                self.width_cm if opening.wall in {Wall.TOP, Wall.BOTTOM} else self.length_cm
            )
            if opening.offset_cm + opening.width_cm > along + 0.01:
                raise ValueError("A door or window extends past the end of its wall")
        if self.cut and (
            self.cut.width_cm >= self.width_cm or self.cut.length_cm >= self.length_cm
        ):
            raise ValueError("The missing corner must be smaller than the room")
        return self


class PlanOpening(_Strict):
    """A door or window as a line on the plan picture."""

    kind: OpeningKind
    start: Point
    end: Point


class PlanRoom(_Strict):
    id: str = Field(min_length=1, max_length=60, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(default="", max_length=80)
    room_type: str
    polygon: list[Point] = Field(min_length=3, max_length=200)
    openings: list[WallOpening] = Field(default_factory=list, max_length=12)
    lines: list[PlanOpening] = Field(default_factory=list, max_length=20)

    _type = field_validator("room_type")(_known_room_type)


class PlanScale(_Strict):
    """One real measurement: the width or length of a known room."""

    room_id: str
    side: Literal["width", "length"] = "width"
    real_cm: float = Field(ge=80, le=10000)


class PlanInput(_Strict):
    rooms: list[PlanRoom] = Field(min_length=1, max_length=MAX_ROOMS)
    scale: PlanScale


def alibaba_url(value: str) -> str:
    parts = urlsplit(value.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not (host == "alibaba.com" or host.endswith(".alibaba.com")):
        raise ValueError("The link must be an https alibaba.com link")
    if parts.username or parts.password or parts.port:
        raise ValueError("The link must be a plain alibaba.com link")
    return value.strip()


def alibaba_product_id(url: str) -> str:
    match = re.search(r"/product-detail/(?:[^/?#]*_)?(\d{6,20})\.html$", urlsplit(url).path)
    if match is None:
        raise ValueError("The link must open one Alibaba product page")
    return match.group(1)


class ProductSource(StrEnum):
    MARKETPLACE_API = "marketplace_api"
    ALIBABA_API = "alibaba_api"
    SHOPIFY_CATALOG = "shopify_catalog"
    USER_LINK = "user_link"


class SizeSource(StrEnum):
    LISTING = "listing_attributes"
    USER = "user_entered"
    MODEL = "shop_model"
    # The shop states none; this is the usual size of such a piece.
    USUAL = "usual_for_type"
    UNKNOWN = "unknown"


class ModelSource(StrEnum):
    # Generated from one photo: unseen sides are the model's guess.
    PHOTO_AI = "photo_ai"
    SUPPLIER_FILE = "supplier_file"
    # Published by the shop with the listing: the product itself.
    SHOP = "shop"


# Digits are Alibaba's own ids; other catalogues carry their name in front.
PRODUCT_ID = r"^(?:\d{6,20}|shopify-[A-Za-z0-9]{6,60})$"


def shop_url(value: str) -> str:
    """An https page on a public host name, as a catalogue returned it."""
    parts = urlsplit(value.strip())
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or parts.username
        or parts.password
        or parts.port
        or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]+", host)
    ):
        raise ValueError("The link must be a plain https shop link")
    return value.strip()


class StudioProduct(_Strict):
    """A real listing, with where every important fact came from."""

    id: str = Field(pattern=PRODUCT_ID)
    title: str = Field(min_length=1, max_length=400)
    category: str
    url: str = Field(max_length=2000)
    image_url: str | None = Field(default=None, max_length=2000)
    price_min_usd: float | None = Field(default=None, ge=0)
    price_max_usd: float | None = Field(default=None, ge=0)
    # The shop's own price and currency, when it is not in dollars.
    price_text: str | None = Field(default=None, max_length=60)
    # The dollar price is a conversion at the latest daily rate.
    price_converted: bool = False
    # Read from the listing photo, to match pieces with each other.
    color: str | None = Field(default=None, pattern=r"^#[0-9a-f]{6}$")
    minimum_order: int | None = Field(default=None, ge=1)
    unit: str | None = Field(default=None, max_length=60)
    supplier_name: str | None = Field(default=None, max_length=300)
    supplier_verified: bool | None = None
    supplier_url: str | None = Field(default=None, max_length=2000)
    # The design style this product was searched for.
    style: str | None = Field(default=None, max_length=40)
    width_cm: float | None = Field(default=None, gt=0)
    depth_cm: float | None = Field(default=None, gt=0)
    height_cm: float | None = Field(default=None, gt=0)
    size_source: SizeSource = SizeSource.UNKNOWN
    size_text: str | None = Field(default=None, max_length=200)
    source: ProductSource
    retrieved_at: str
    model_source: ModelSource | None = None
    model_url: str | None = Field(default=None, max_length=2000)
    # Quarter turns that make the model's front face away from the wall.
    model_turn: int = Field(default=0, ge=0, le=3)

    _category = field_validator("category")(_known_category)

    @model_validator(mode="after")
    def links_match_the_source(self) -> Self:
        if self.source is ProductSource.SHOPIFY_CATALOG:
            shop_url(self.url)
        else:
            alibaba_url(self.url)
        if self.supplier_url:
            shop_url(self.supplier_url)
        return self

    @property
    def placeable(self) -> bool:
        return self.width_cm is not None and self.depth_cm is not None


class ProductLinkCreate(_Strict):
    url: str = Field(max_length=2000)
    title: str = Field(min_length=2, max_length=400)
    category: str
    width_cm: float = Field(gt=0, le=600)
    depth_cm: float = Field(gt=0, le=600)
    height_cm: float | None = Field(default=None, gt=0, le=400)
    price_usd: float | None = Field(default=None, ge=0, le=1_000_000)
    minimum_order: int | None = Field(default=None, ge=1, le=1_000_000)

    _category = field_validator("category")(_known_category)

    @field_validator("url")
    @classmethod
    def product_link(cls, value: str) -> str:
        url = alibaba_url(value)
        alibaba_product_id(url)
        return url

    @model_validator(mode="after")
    def size_fits_category(self) -> Self:
        if not plausible(self.category, self.width_cm, self.depth_cm):
            raise ValueError("The size is not plausible for this category; check cm and order")
        return self


class ProductSizeUpdate(_Strict):
    width_cm: float = Field(gt=0, le=600)
    depth_cm: float = Field(gt=0, le=600)
    height_cm: float | None = Field(default=None, gt=0, le=400)


class ProductFetchRequest(_Strict):
    categories: list[str] = Field(min_length=1, max_length=len(CATEGORIES))
    style: str = Field(default="", max_length=60)
    price_max_usd: float | None = Field(default=None, gt=0, le=1_000_000)
    # Started by the design button: never spends paid SearchApi requests.
    automatic: bool = False

    @field_validator("categories")
    @classmethod
    def known_unique(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(_known_category(value) for value in values))


class ProductFetchResult(_Strict):
    products: list[StudioProduct]
    without_result: list[str]
    lookups_used: int


class AssistantSearchRequest(_Strict):
    wish: str = Field(min_length=2, max_length=500)
    categories: list[str] = Field(min_length=1, max_length=len(CATEGORIES))
    price_max_usd: float | None = Field(default=None, gt=0, le=1_000_000)

    @field_validator("categories")
    @classmethod
    def known_unique(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(_known_category(value) for value in values))


class SearchLink(_Strict):
    category: str
    query: str
    url: str


class AssistantSearchResult(_Strict):
    searches: list[SearchLink]
    # False when this server may not query listings itself; the links are then the result.
    fetched: bool
    products: list[StudioProduct] = Field(default_factory=list)
    without_result: list[str] = Field(default_factory=list)


class AlibabaConnection(_Strict):
    # Where the buyer signs in to Alibaba and approves the app.
    url: str


class AlibabaConnectFinish(_Strict):
    address: str = Field(min_length=4, max_length=4000)


class ListingReadRequest(_Strict):
    url: str = Field(max_length=2000)
    text: str = Field(min_length=20, max_length=300_000)

    @field_validator("url")
    @classmethod
    def product_link(cls, value: str) -> str:
        url = alibaba_url(value)
        alibaba_product_id(url)
        return url


class ListingDraft(_Strict):
    """What the page states, for the person to confirm. Missing facts stay empty."""

    url: str
    title: str | None = None
    category: str | None = None
    price_usd: float | None = None
    price_text: str | None = None
    minimum_order: int | None = None
    width_cm: float | None = None
    depth_cm: float | None = None
    height_cm: float | None = None
    size_text: str | None = None


class Photo3DStatus(_Strict):
    state: Literal["none", "running", "done", "failed"]
    message: str | None = None


class ProductSearchResult(_Strict):
    """What the search tool answers: the query as sent, and products with their sources."""

    query: str
    category: str
    products: list[StudioProduct]


class CatalogSave(_Strict):
    product_id: str = Field(pattern=r"^shopify-[A-Za-z0-9]{6,60}$")
    category: str
    style: str = Field(default="", max_length=40)

    _category = field_validator("category")(_known_category)


class InquiryState(StrEnum):
    READY = "ready"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"
    # The shop shows no email, so the person uses its contact page.
    NO_ADDRESS = "no_address"


class Inquiry(_Strict):
    """One message to one shop."""

    supplier: str = Field(min_length=1, max_length=300)
    name: str
    page: str
    email: str | None = None
    product_ids: list[str]
    subject: str
    body: str
    state: InquiryState
    created_at: str
    sent_at: str | None = None


class InquiryItem(_Strict):
    product_id: str = Field(pattern=PRODUCT_ID)
    quantity: int = Field(default=1, ge=1, le=1000)


class InquiryRequest(_Strict):
    items: list[InquiryItem] = Field(min_length=1, max_length=100)


class InquirySwitch(_Strict):
    automatic: bool


class InquirySend(_Strict):
    supplier: str = Field(min_length=1, max_length=300)


class InquiryList(_Strict):
    mailbox_configured: bool
    automatic: bool
    daily_limit: int
    items: list[Inquiry]


class RoomPhotoStarted(_Strict):
    id: str


class StudioDesignRequest(_Strict):
    manual_rooms: list[ManualRoom] = Field(default_factory=list, max_length=MAX_ROOMS)
    plan: PlanInput | None = None
    budget_usd: float | None = Field(default=None, gt=0, le=10_000_000)
    # Products found for this style go first.
    style: str = Field(default="", max_length=40)
    # "<room id>:<slot key>" or a category name, mapped to a saved product id.
    choices: dict[str, str] = Field(default_factory=dict, max_length=400)
    # Which of a room's alternative layouts to show, by room id.
    layouts: dict[str, int] = Field(default_factory=dict, max_length=MAX_ROOMS)
    # Rugs, lamps, pictures, side tables and plants.
    decor: bool = True

    @model_validator(mode="after")
    def exactly_one_input(self) -> Self:
        if bool(self.manual_rooms) == (self.plan is not None):
            raise ValueError("Send either measured rooms or a floor plan")
        rooms = self.manual_rooms or (self.plan.rooms if self.plan else [])
        ids = [room.id for room in rooms]
        if len(set(ids)) != len(ids):
            raise ValueError("Room ids must be unique")
        return self


class StudioItem(_Strict):
    id: str
    number: int
    slot: str
    category: str
    label_ar: str
    center: Point
    width_cm: float
    depth_cm: float
    height_cm: float
    rotation_degrees: float
    layer: Layer = "solid"
    # Height of the piece's underside above the floor.
    elevation_cm: float = 0
    product: StudioProduct | None = None
    search_url: str


class StudioRoomResult(_Strict):
    id: str
    name: str
    room_type: str
    width_cm: float
    length_cm: float
    area_m2: float
    polygon: list[Point]
    openings: list[dict[str, object]]
    items: list[StudioItem]
    layout: int = 0
    layout_count: int = 1
    notes: list[str]


class PurchaseLine(_Strict):
    product: StudioProduct
    quantity: int
    subtotal_usd: float | None
    below_minimum_order: bool


class StudioDesignResult(_Strict):
    rooms: list[StudioRoomResult]
    purchase: list[PurchaseLine]
    real_items: int
    unsourced_items: int
    total_usd: float
    total_sar: float
    over_budget: bool
    # The colours the wooden and upholstered pieces were matched to.
    wood_tone: str | None = None
    textile_tone: str | None = None
    notes: list[str]
    floor_plan: FloorPlanAnalysis
    validation: LayoutValidationReport
