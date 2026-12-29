from __future__ import annotations

from datetime import UTC, datetime
from importlib import resources
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from furniture_ai.config import Settings, get_settings
from furniture_ai.contracts import FloorPlanAnalysis
from furniture_ai.image_io import ImageValidationError, load_validated_image
from furniture_ai.security import require_service_key
from furniture_ai.studio.contracts import (
    ProductFetchRequest,
    ProductFetchResult,
    ProductLinkCreate,
    ProductSizeUpdate,
    ProductSource,
    SizeSource,
    StudioDesignRequest,
    StudioDesignResult,
    StudioProduct,
    alibaba_product_id,
)
from furniture_ai.studio.marketplace import (
    MarketplaceClient,
    MarketplaceError,
    MarketplaceSettings,
    MarketplaceUnavailable,
    get_marketplace_settings,
    search_page_url,
)
from furniture_ai.studio.plan_reader import read_plan
from furniture_ai.studio.programs import CATEGORIES, ROOM_LABELS_AR, ROOM_PROGRAMS
from furniture_ai.studio.service import design_home
from furniture_ai.studio.sizes import plausible
from furniture_ai.studio.store import ProductStore

_WEB_FILES = {
    "": ("index.html", "text/html; charset=utf-8"),
    "app.js": ("app.js", "text/javascript; charset=utf-8"),
    "styles.css": ("styles.css", "text/css; charset=utf-8"),
}
_WEB_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' blob: https://*.alicdn.com; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}

web_router = APIRouter(include_in_schema=False)
router = APIRouter(
    prefix="/api/v2/studio", tags=["home-studio"], dependencies=[Depends(require_service_key)]
)


@web_router.get("/")
def home() -> RedirectResponse:
    return RedirectResponse("/studio/")


@web_router.get("/studio/{name:path}")
def web_file(name: str) -> Response:
    if name not in _WEB_FILES:
        raise HTTPException(status_code=404, detail="Not found")
    file_name, media_type = _WEB_FILES[name]
    content = resources.files("furniture_ai.studio").joinpath("web", file_name).read_bytes()
    return Response(content, media_type=media_type, headers=_WEB_HEADERS)


def get_product_store(settings: Annotated[Settings, Depends(get_settings)]) -> ProductStore:
    return ProductStore(settings.database_path)


Store = Annotated[ProductStore, Depends(get_product_store)]


@router.get("/options")
def options(
    marketplace: Annotated[MarketplaceSettings, Depends(get_marketplace_settings)],
) -> dict[str, object]:
    return {
        "marketplace_configured": marketplace.configured,
        "room_types": [
            {
                "id": key,
                "label": ROOM_LABELS_AR[key],
                "categories": list(dict.fromkeys(slot.category for slot in slots)),
            }
            for key, slots in ROOM_PROGRAMS.items()
        ],
        "categories": [
            {
                "id": key,
                "label": value.label_ar,
                "search_url": search_page_url(key),
                "short_side_is_width": value.short_side_is_width,
            }
            for key, value in CATEGORIES.items()
        ],
    }


@router.post("/plan", response_model=FloorPlanAnalysis)
async def plan_rooms(
    image: Annotated[UploadFile, File(...)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FloorPlanAnalysis:
    data = await image.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=413, detail="The uploaded image exceeds the configured byte limit"
        )
    try:
        loaded = await run_in_threadpool(
            load_validated_image, data, image.content_type, settings
        )
    except ImageValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await run_in_threadpool(read_plan, loaded)


@router.get("/products", response_model=list[StudioProduct])
def list_products(store: Store) -> list[StudioProduct]:
    return store.list()


@router.post("/products", response_model=StudioProduct)
def add_product(request: ProductLinkCreate, store: Store) -> StudioProduct:
    """Save an Alibaba listing the person chose, with the size they read on it."""
    return store.save(
        StudioProduct(
            id=alibaba_product_id(request.url),
            title=request.title.strip(),
            category=request.category,
            url=request.url,
            price_min_usd=request.price_usd,
            price_max_usd=request.price_usd,
            minimum_order=request.minimum_order,
            width_cm=request.width_cm,
            depth_cm=request.depth_cm,
            height_cm=request.height_cm,
            size_source=SizeSource.USER,
            source=ProductSource.USER_LINK,
            retrieved_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
    )


@router.post("/products/fetch", response_model=ProductFetchResult)
def fetch_products(
    request: ProductFetchRequest,
    store: Store,
    marketplace: Annotated[MarketplaceSettings, Depends(get_marketplace_settings)],
) -> ProductFetchResult:
    try:
        result = MarketplaceClient(marketplace).fetch(
            request.categories, style=request.style, price_max_usd=request.price_max_usd
        )
    except MarketplaceUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except MarketplaceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    kept = []
    for product in result.products:
        previous = store.get(product.id)
        # Never overwrite a size the person measured or read with "unknown".
        if previous and previous.size_source is SizeSource.USER and not product.placeable:
            product = product.model_copy(
                update={
                    "width_cm": previous.width_cm,
                    "depth_cm": previous.depth_cm,
                    "height_cm": previous.height_cm,
                    "size_source": SizeSource.USER,
                }
            )
        kept.append(store.save(product))
    return result.model_copy(update={"products": kept})


@router.post("/products/{product_id}/size", response_model=StudioProduct)
def set_size(product_id: str, request: ProductSizeUpdate, store: Store) -> StudioProduct:
    product = store.get(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Unknown product")
    if not plausible(product.category, request.width_cm, request.depth_cm):
        raise HTTPException(status_code=422, detail="The size is not plausible for this category")
    return store.save(
        product.model_copy(update={**request.model_dump(), "size_source": SizeSource.USER})
    )


@router.delete("/products/{product_id}", status_code=204)
def delete_product(product_id: str, store: Store) -> Response:
    if not store.delete(product_id):
        raise HTTPException(status_code=404, detail="Unknown product")
    return Response(status_code=204)


@router.post("/design", response_model=StudioDesignResult)
def design(request: StudioDesignRequest, store: Store) -> StudioDesignResult:
    try:
        return design_home(request, store.list())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
