from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache
from importlib import resources
from io import BytesIO
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from furniture_ai.config import Settings, get_settings
from furniture_ai.contracts import FloorPlanAnalysis
from furniture_ai.image_io import ImageValidationError, load_validated_image
from furniture_ai.security import require_service_key
from furniture_ai.studio.alibaba_api import (
    AlibabaAccount,
    AlibabaClient,
    AlibabaSettings,
    code_from_address,
    get_alibaba_settings,
)
from furniture_ai.studio.contracts import (
    AlibabaConnectFinish,
    AlibabaConnection,
    AssistantSearchRequest,
    AssistantSearchResult,
    ListingDraft,
    ListingReadRequest,
    ModelSource,
    Photo3DStatus,
    ProductFetchRequest,
    ProductFetchResult,
    ProductLinkCreate,
    ProductSizeUpdate,
    ProductSource,
    SearchLink,
    SizeSource,
    StudioDesignRequest,
    StudioDesignResult,
    StudioProduct,
    alibaba_product_id,
)
from furniture_ai.studio.local_ai import (
    LocalAI,
    LocalAISettings,
    LocalAIUnavailable,
    get_local_ai_settings,
)
from furniture_ai.studio.marketplace import (
    MarketplaceClient,
    MarketplaceError,
    MarketplaceSettings,
    MarketplaceUnavailable,
    get_marketplace_settings,
    search_page_url,
)
from furniture_ai.studio.photo3d import (
    MAX_MODEL_BYTES,
    ModelFileError,
    ModelFiles,
    Photo3DJobs,
    Photo3DSettings,
    download_listing_photo,
    get_photo3d_settings,
)
from furniture_ai.studio.plan_reader import read_plan
from furniture_ai.studio.programs import CATEGORIES, ROOM_LABELS_AR, ROOM_PROGRAMS
from furniture_ai.studio.service import design_home
from furniture_ai.studio.sizes import plausible
from furniture_ai.studio.store import ProductStore

_WEB_FILES = {
    "": ("index.html", "text/html; charset=utf-8"),
    "app.js": ("app.js", "text/javascript; charset=utf-8"),
    "three.bundle.js": ("three.bundle.js", "text/javascript; charset=utf-8"),
    "viewer.js": ("viewer.js", "text/javascript; charset=utf-8"),
    "styles.css": ("styles.css", "text/css; charset=utf-8"),
}
_WEB_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self' blob:; "
        "img-src 'self' blob: data: https://*.alicdn.com; base-uri 'none'; form-action 'none'; "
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


def get_alibaba_account(
    settings: Annotated[Settings, Depends(get_settings)],
    alibaba: Annotated[AlibabaSettings, Depends(get_alibaba_settings)],
) -> AlibabaAccount:
    return AlibabaAccount(alibaba, settings.database_path)


Account = Annotated[AlibabaAccount, Depends(get_alibaba_account)]


# Alibaba sends the browser here, so there is no service key; the one-time state guards it.
@web_router.get("/studio/alibaba/callback")
def alibaba_callback(account: Account, code: str = "", state: str = "") -> Response:
    problem = "انسخ رابط هذه الصفحة كاملاً من شريط العنوان، ثم الصقه في خانة ربط Alibaba في التطبيق."
    if code and state and account.accepts(state):
        try:
            account.finish(code_from_address(code))
            return RedirectResponse("/studio/", status_code=303)
        except (ValueError, MarketplaceUnavailable, MarketplaceError):
            problem = "رفضت Alibaba إكمال الربط. ارجع إلى التطبيق وابدأ الربط من جديد."
    return Response(
        problem,
        status_code=400,
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@web_router.get("/studio/{name:path}")
def web_file(name: str) -> Response:
    if name not in _WEB_FILES:
        raise HTTPException(status_code=404, detail="Not found")
    file_name, media_type = _WEB_FILES[name]
    content = resources.files("furniture_ai.studio").joinpath("web", file_name).read_bytes()
    return Response(content, media_type=media_type, headers=_WEB_HEADERS)


def get_product_store(settings: Annotated[Settings, Depends(get_settings)]) -> ProductStore:
    return ProductStore(settings.database_path)


def get_model_files(settings: Annotated[Settings, Depends(get_settings)]) -> ModelFiles:
    return ModelFiles(settings.database_path.parent / "product-models")


@lru_cache(maxsize=1)
def get_photo3d_jobs() -> Photo3DJobs:
    return Photo3DJobs()


Store = Annotated[ProductStore, Depends(get_product_store)]
Files = Annotated[ModelFiles, Depends(get_model_files)]
Jobs = Annotated[Photo3DJobs, Depends(get_photo3d_jobs)]
Marketplace = Annotated[MarketplaceSettings, Depends(get_marketplace_settings)]
LocalModel = Annotated[LocalAISettings, Depends(get_local_ai_settings)]
Photo3D = Annotated[Photo3DSettings, Depends(get_photo3d_settings)]


@router.get("/options")
def options(
    marketplace: Marketplace, local_model: LocalModel, photo3d: Photo3D, account: Account
) -> dict[str, object]:
    connected = account.connected
    return {
        "alibaba_app_configured": account.settings.configured,
        "alibaba_connected": connected,
        "local_ai_configured": local_model.configured,
        "photo3d_configured": photo3d.configured,
        "marketplace_configured": connected or marketplace.configured,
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
                "height_cm": value.height_cm,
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
    product_id = alibaba_product_id(request.url)
    previous = store.get(product_id)
    return store.save(
        StudioProduct(
            id=product_id,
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
            model_source=previous.model_source if previous else None,
            model_turn=previous.model_turn if previous else 0,
        )
    )


def _save_fetched(products: list[StudioProduct], store: ProductStore) -> list[StudioProduct]:
    kept = []
    for product in products:
        previous = store.get(product.id)
        if previous:
            product = product.model_copy(
                update={"model_source": previous.model_source, "model_turn": previous.model_turn}
            )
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
    return kept


def _catalog(account: AlibabaAccount, marketplace: MarketplaceSettings) -> MarketplaceClient:
    """Alibaba's own API when connected, otherwise SearchApi."""
    return AlibabaClient(account) if account.connected else MarketplaceClient(marketplace)


@router.post("/alibaba/connect", response_model=AlibabaConnection)
def connect_alibaba(account: Account) -> AlibabaConnection:
    try:
        return AlibabaConnection(url=account.start())
    except MarketplaceUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/alibaba/connect/finish", status_code=204)
def finish_alibaba(request: AlibabaConnectFinish, account: Account) -> Response:
    """For servers Alibaba cannot send the browser back to: the person pastes the address."""
    try:
        account.finish(code_from_address(request.address))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except MarketplaceUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except MarketplaceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return Response(status_code=204)


@router.delete("/alibaba/connect", status_code=204)
def disconnect_alibaba(account: Account) -> Response:
    account.disconnect()
    return Response(status_code=204)


@router.post("/products/fetch", response_model=ProductFetchResult)
def fetch_products(
    request: ProductFetchRequest, store: Store, marketplace: Marketplace, account: Account
) -> ProductFetchResult:
    try:
        result = _catalog(account, marketplace).fetch(
            request.categories, style=request.style, price_max_usd=request.price_max_usd
        )
    except MarketplaceUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except MarketplaceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return result.model_copy(update={"products": _save_fetched(result.products, store)})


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
def delete_product(product_id: str, store: Store, files: Files) -> Response:
    if not store.delete(product_id):
        raise HTTPException(status_code=404, detail="Unknown product")
    files.delete(product_id)
    return Response(status_code=204)


@router.post("/assistant/search", response_model=AssistantSearchResult)
def assistant_search(
    request: AssistantSearchRequest,
    store: Store,
    marketplace: Marketplace,
    local_model: LocalModel,
    account: Account,
) -> AssistantSearchResult:
    """The local model writes the searches and, where allowed, picks the listings."""

    def pick(category: str, rows: list[dict[str, str]]) -> list[str]:
        try:
            return ai.rank(request.wish, category, rows)
        except LocalAIUnavailable:
            # The search is already paid for, so keep the marketplace's own order.
            return [row["id"] for row in rows]

    try:
        ai = LocalAI(local_model)
        queries = ai.plan_searches(request.wish, request.categories)
        searches = [
            SearchLink(category=key, query=query, url=search_page_url(key, query=query))
            for key, query in queries.items()
        ]
        if not (account.connected or marketplace.configured):
            return AssistantSearchResult(searches=searches, fetched=False)
        result = _catalog(account, marketplace).fetch(
            request.categories,
            queries=queries,
            price_max_usd=request.price_max_usd,
            rank=pick,
        )
    except LocalAIUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except MarketplaceUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except MarketplaceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return AssistantSearchResult(
        searches=searches,
        fetched=True,
        products=_save_fetched(result.products, store),
        without_result=result.without_result,
    )


@router.post("/assistant/read", response_model=ListingDraft)
def assistant_read(request: ListingReadRequest, local_model: LocalModel) -> ListingDraft:
    """Read the page text the person copied. Nothing is saved until they confirm it."""
    try:
        return LocalAI(local_model).read_listing(request.url, request.text)
    except LocalAIUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _known_product(product_id: str, store: ProductStore) -> StudioProduct:
    product = store.get(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Unknown product")
    return product


@router.get("/products/{product_id}/model")
def product_model(product_id: str, store: Store, files: Files) -> FileResponse:
    _known_product(product_id, store)
    path = files.path(product_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="This product has no 3D file")
    return FileResponse(path, media_type="model/gltf-binary")


@router.post("/products/{product_id}/model", response_model=StudioProduct)
async def upload_model(
    product_id: str, file: Annotated[UploadFile, File(...)], store: Store, files: Files
) -> StudioProduct:
    """Attach the supplier's own GLB."""
    product = _known_product(product_id, store)
    data = await file.read(MAX_MODEL_BYTES + 1)
    try:
        await run_in_threadpool(files.save, product_id, data)
    except ModelFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return store.save(
        product.model_copy(update={"model_source": ModelSource.SUPPLIER_FILE, "model_turn": 0})
    )


@router.post("/products/{product_id}/model/turn", response_model=StudioProduct)
def turn_model(product_id: str, store: Store) -> StudioProduct:
    """Turn the model a quarter: a photo or file does not say which side is the front."""
    product = _known_product(product_id, store)
    return store.save(product.model_copy(update={"model_turn": (product.model_turn + 1) % 4}))


@router.get("/products/{product_id}/photo3d", response_model=Photo3DStatus)
def photo3d_status(product_id: str, jobs: Jobs) -> Photo3DStatus:
    return jobs.status(product_id)


@router.post("/products/{product_id}/photo3d", response_model=Photo3DStatus, status_code=202)
async def start_photo3d(
    product_id: str,
    settings: Annotated[Settings, Depends(get_settings)],
    photo3d: Photo3D,
    store: Store,
    files: Files,
    jobs: Jobs,
    image: Annotated[UploadFile | None, File()] = None,
) -> Photo3DStatus:
    """Generate a 3D shape on this machine from an uploaded or listing photo."""
    if not photo3d.configured:
        raise HTTPException(status_code=503, detail="Photo to 3D is not installed")
    product = _known_product(product_id, store)
    try:
        if image is not None:
            data = await image.read(settings.max_upload_bytes + 1)
            media_type = image.content_type
        else:
            data, media_type = await run_in_threadpool(
                download_listing_photo, product.image_url or "", settings.max_upload_bytes
            )
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(
                status_code=413, detail="The uploaded image exceeds the configured byte limit"
            )
        photo = await run_in_threadpool(load_validated_image, data, media_type, settings)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    photo.thumbnail((1600, 1600))
    output = BytesIO()
    photo.save(output, "PNG")

    def attach(model: bytes) -> None:
        current = store.get(product_id)
        if current is not None:
            files.save(product_id, model)
            store.save(
                current.model_copy(update={"model_source": ModelSource.PHOTO_AI, "model_turn": 0})
            )

    jobs.start(product_id, output.getvalue(), photo3d, attach)
    return jobs.status(product_id)


@router.post("/design", response_model=StudioDesignResult)
def design(request: StudioDesignRequest, store: Store) -> StudioDesignResult:
    try:
        return design_home(request, store.list())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
