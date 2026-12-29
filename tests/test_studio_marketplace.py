"""Marketplace tests use hand-written payloads in SearchApi's documented shape."""

from __future__ import annotations

import json
import struct
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage, Message
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from furniture_ai.api_entry import app
from furniture_ai.studio import api as studio_api
from furniture_ai.studio import inquiries as mail
from furniture_ai.studio import shop_model
from furniture_ai.studio.alibaba_api import (
    AlibabaAccount,
    AlibabaClient,
    AlibabaSettings,
    code_from_address,
    get_alibaba_settings,
    sign,
)
from furniture_ai.studio.contracts import (
    InquiryState,
    SizeSource,
    StudioDesignRequest,
    StudioProduct,
)
from furniture_ai.studio.exchange import ExchangeRates, read_rates
from furniture_ai.studio.inquiries import (
    InquiryLog,
    InquirySettings,
    deliver,
    find_address,
    get_inquiry_settings,
    prepare,
)
from furniture_ai.studio.local_ai import (
    LocalAI,
    LocalAISettings,
    LocalAIUnavailable,
    get_local_ai_settings,
    ground_listing,
)
from furniture_ai.studio.marketplace import (
    MarketplaceClient,
    MarketplaceError,
    MarketplaceSettings,
    MarketplaceUnavailable,
    get_marketplace_settings,
    product_from_detail,
)
from furniture_ai.studio.photo3d import (
    ModelFileError,
    Photo3DSettings,
    download_listing_photo,
    get_photo3d_settings,
    validate_glb,
)
from furniture_ai.studio.programs import serves
from furniture_ai.studio.room_photo import (
    SHEET,
    SIZE,
    RoomPhotoJobs,
    RoomPhotoSettings,
    describe,
    get_room_photo_settings,
    product_sheet,
)
from furniture_ai.studio.service import design_home
from furniture_ai.studio.shopify_catalog import (
    ShopifyCatalog,
    ShopifyCatalogSettings,
    get_shopify_settings,
    refresh,
)
from furniture_ai.studio.sizes import parse_size, size_from_attributes, size_from_text
from furniture_ai.studio.store import ProductStore

API = "/api/v2/studio"
RATES = f"observation_date,DEXUSEU\n{datetime.now(UTC).date().isoformat()},1.0711\n"


@pytest.fixture(autouse=True)
def no_live_catalogue(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SHOPIFY_CATALOG", "0")
    monkeypatch.setattr("furniture_ai.studio.colors.photo_color", lambda url, category: None)
    monkeypatch.setattr("furniture_ai.studio.shopify_catalog.rates", ExchangeRates(lambda: RATES))
    get_shopify_settings.cache_clear()
    yield
    get_shopify_settings.cache_clear()
    app.dependency_overrides.clear()


LINK = "https://www.alibaba.com/product-detail/Some-Sofa_1601261155503.html"


def detail(product_id: str = "1601261155503", **changes: Any) -> dict[str, Any]:
    product = {
        "product_id": product_id,
        "title": "Fabric sofa",
        "link": f"https://www.alibaba.com/product-detail/Some-Sofa_{product_id}.html",
        "extracted_price_min": 180.0,
        "extracted_price_max": 220.0,
        "extracted_minimum_order": 2,
        "unit": "piece",
        "images": ["https://s.alicdn.com/@sc04/kf/a.jpg"],
        "key_attributes": [{"name": "Size", "value": "220*95*85cm"}],
        "package": {"length_cm": 230.0, "width_cm": 100.0, "height_cm": 90.0},
        "supplier": {"name": "Example Co.", "is_verified": True},
    }
    return {"product": {**product, **changes}}


def configured() -> MarketplaceSettings:
    return MarketplaceSettings(searchapi_api_key="test-key", _env_file=None)


@pytest.mark.parametrize(
    ("text", "category", "expected"),
    [
        ("220*95*85cm", "sofa", (220, 95, 85)),
        ("L2200*W950*H850mm", "sofa", (220, 95, 85)),
        ("2,200 x 950 x 850 mm", "sofa", (220, 95, 85)),
        ("180W x 45D x 50H cm", "tv_stand", (180, 45, 50)),
        ("H50 x W180 x D45 cm", "tv_stand", (180, 45, 50)),
        ("86.6 x 37.4 x 33.5 inch", "sofa", (220, 95, 85.1)),
        ("210*180*110 cm", "bed", (180, 210, 110)),
        ("220*95*85", "sofa", None),
        ("220*95 cm", "sofa", None),
        ("22*9*8 cm", "sofa", None),
        ("220cm*37inch*85cm", "sofa", None),
        ("Customized", "sofa", None),
    ],
)
def test_size_parsing(
    text: str, category: str, expected: tuple[float, float, float] | None
) -> None:
    parsed = parse_size(text, category)
    actual = (parsed.width_cm, parsed.depth_cm, parsed.height_cm) if parsed else None
    assert actual == (pytest.approx(expected, abs=0.1) if expected else None)


@pytest.mark.parametrize(
    "attributes",
    [
        [("Package size", "230*100*90cm")],
        [("Mattress size", "200*180*25cm")],
        [("Size", "220*95*85cm / 180*95*85cm")],
        [("Size", "220*95*85cm"), ("Dimensions", "180*95*85cm")],
        [("Material", "220*95*85cm")],
    ],
)
def test_ambiguous_or_carton_sizes_are_unknown(attributes: list[tuple[str, str]]) -> None:
    assert size_from_attributes(attributes, "sofa") is None


def test_detail_maps_only_what_the_listing_states() -> None:
    product = product_from_detail(detail(), "sofa")
    assert (product.width_cm, product.depth_cm) == (220, 95)
    assert product.size_source is SizeSource.LISTING
    assert product.minimum_order == 2
    unsized = product_from_detail(detail(key_attributes=[]), "sofa")
    assert unsized.width_cm is None
    assert unsized.size_source is SizeSource.UNKNOWN


@pytest.mark.parametrize(
    "changes",
    [
        {"link": "https://evil.example/product-detail/x_1601261155503.html"},
        {"link": "javascript:alert(1)"},
        {"link": "https://www.alibaba.com/product-detail/x_1601261155999.html"},
        {"title": ""},
    ],
)
def test_untrustworthy_listing_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(MarketplaceError):
        product_from_detail(detail(**changes), "sofa")


def test_image_from_another_host_is_dropped() -> None:
    product = product_from_detail(detail(images=["https://tracker.example/a.jpg"]), "sofa")
    assert product.image_url is None


def test_fetch_prefers_low_minimum_order_and_a_stated_size() -> None:
    calls: list[dict[str, str]] = []

    def transport(params: dict[str, str], key: str) -> dict[str, Any]:
        assert key == "test-key"
        calls.append(params)
        if params["engine"] == "alibaba_search":
            return {"organic_results": [
                {"product_id": "1600000003", "extracted_minimum_order": 50},
                {"product_id": "1600000001", "extracted_minimum_order": 1},
                {"product_id": "1600000002", "extracted_minimum_order": 2},
            ]}
        size = [] if params["product_id"] == "1600000001" else None
        return detail(params["product_id"], **({"key_attributes": size} if size == [] else {}))

    result = MarketplaceClient(configured(), transport=transport).fetch(["sofa"], style="modern")
    assert [product.id for product in result.products] == ["1600000002"]
    assert result.lookups_used == 3
    assert calls[0]["q"].startswith("modern ")


def test_empty_search_returns_no_product() -> None:
    client = MarketplaceClient(configured(), transport=lambda params, key: {})
    result = client.fetch(["sofa"])
    assert result.products == []
    assert result.without_result == ["sofa"]


def test_without_a_key_nothing_is_returned() -> None:
    with pytest.raises(MarketplaceUnavailable):
        MarketplaceClient(MarketplaceSettings(searchapi_api_key=None, _env_file=None))


def test_api_fetch_without_key_is_503() -> None:
    app.dependency_overrides[get_marketplace_settings] = lambda: MarketplaceSettings(
        searchapi_api_key=None, _env_file=None
    )
    try:
        response = TestClient(app).post(f"{API}/products/fetch", json={"categories": ["sofa"]})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503


def test_api_product_lifecycle_and_size_is_kept_on_refetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(app)
    payload = {
        "url": LINK, "title": "Sofa", "category": "sofa", "width_cm": 210, "depth_cm": 90,
        "price_usd": 250,
    }
    saved = client.post(f"{API}/products", json=payload)
    assert saved.status_code == 200
    assert saved.json()["size_source"] == "user_entered"

    class Refetch:
        def __init__(self, _: MarketplaceSettings) -> None: ...

        def fetch(self, *_: Any, **__: Any) -> Any:
            def transport(params: dict[str, str], key: str) -> dict[str, Any]:
                if params["engine"] == "alibaba_search":
                    return {"organic_results": [{"product_id": "1601261155503"}]}
                return detail(key_attributes=[])

            return MarketplaceClient(configured(), transport=transport).fetch(["sofa"])

    monkeypatch.setattr(studio_api, "MarketplaceClient", Refetch)
    app.dependency_overrides[get_marketplace_settings] = configured
    fetched = client.post(f"{API}/products/fetch", json={"categories": ["sofa"]}).json()
    assert fetched["products"][0]["width_cm"] == 210
    assert fetched["products"][0]["price_max_usd"] == 220

    path = f"{API}/products/1601261155503"
    bad = client.post(f"{path}/size", json={"width_cm": 20, "depth_cm": 9})
    assert bad.status_code == 422
    good = client.post(f"{path}/size", json={"width_cm": 200, "depth_cm": 88})
    assert good.json()["width_cm"] == 200
    assert client.delete(path).status_code == 204
    assert client.get(f"{API}/products").json() == []
    assert client.delete(path).status_code == 404


@pytest.mark.parametrize(
    "url",
    [
        "http://www.alibaba.com/product-detail/x_1601261155503.html",
        "https://alibaba.com.evil.example/product-detail/x_1601261155503.html",
        "https://www.alibaba.com/trade/search?SearchText=sofa",
    ],
)
def test_only_alibaba_product_links_are_accepted(url: str) -> None:
    payload = {"url": url, "title": "Sofa", "category": "sofa", "width_cm": 210, "depth_cm": 90}
    assert TestClient(app).post(f"{API}/products", json=payload).status_code == 422


PAGE = """Nordic Fabric 3 Seater Sofa
1 - 9 pieces
$238.00
10 - 49 pieces
$219.00
Min. order: 2 pieces
Product size 2200*950*780mm
Single package size 225X100X82 cm
"""


def answered(**changes: str) -> dict[str, str]:
    return {
        "title": "Nordic Fabric 3 Seater Sofa",
        "price": "$238.00",
        "minimum_order": "Min. order: 2 pieces",
        "size": "2200*950*780mm",
        "category": "sofa",
        **changes,
    }


def local_ai(answer: object, seen: list[dict[str, Any]] | None = None) -> LocalAI:
    def chat(body: dict[str, Any]) -> dict[str, Any]:
        if seen is not None:
            seen.append(body)
        content = answer if isinstance(answer, str) else json.dumps(answer)
        return {"choices": [{"message": {"content": content}}]}

    return LocalAI(LocalAISettings(local_ai_model="test", _env_file=None), chat=chat)


def test_page_reading_keeps_only_what_the_page_says() -> None:
    draft = local_ai(answered()).read_listing(LINK, PAGE)
    assert (draft.price_usd, draft.minimum_order) == (238, 2)
    assert (draft.width_cm, draft.depth_cm, draft.height_cm) == (220, 95, 78)

    invented = ground_listing(
        LINK, PAGE, answered(title="Luxury Sofa", price="$1.00", size="240*95*80cm")
    )
    assert invented.title is invented.price_usd is invented.width_cm is None


def test_page_reading_uses_small_buyer_price_and_ignores_the_carton() -> None:
    draft = ground_listing(
        LINK, PAGE, answered(price="$219.00", size="225X100X82 cm", category="other")
    )
    assert draft.price_usd == 238
    assert draft.category is draft.size_text is draft.width_cm is None
    riyal = ground_listing(LINK, "Sofa SAR 892.50 per piece", answered(price="SAR 892.50"))
    assert riyal.price_usd == 238


def test_local_model_search_phrases_and_ranking_are_bounded() -> None:
    seen: list[dict[str, Any]] = []
    phrases = local_ai({"sofa": 'beige "modern" sofa', "bed": "سرير"}, seen).plan_searches(
        "كنبة بيج", ["sofa", "bed"]
    )
    assert phrases["sofa"] == "beige modern sofa"
    assert phrases["bed"].isascii() and phrases["bed"]
    assert seen[0]["response_format"]["type"] == "json_schema"
    rows = [{"id": "11", "title": "leg"}, {"id": "22", "title": "sofa"}]
    assert local_ai({"best": [1, 7, 1]}).rank("x", "sofa", rows) == ["22"]
    with pytest.raises(LocalAIUnavailable):
        local_ai("not json").rank("x", "sofa", rows)
    with pytest.raises(LocalAIUnavailable):
        LocalAI(LocalAISettings(local_ai_model="", _env_file=None))


def test_local_model_picks_which_listings_are_fetched() -> None:
    details: list[str] = []
    other, wanted = "1601261155501", "1601261155502"

    def transport(params: dict[str, str], key: str) -> dict[str, Any]:
        if params["engine"] == "alibaba_search":
            assert params["q"] == "beige sofa"
            rows = [{"product_id": other, "title": "leg"}, {"product_id": wanted}]
            return {"organic_results": rows}
        details.append(params["product_id"])
        return detail(params["product_id"])

    result = MarketplaceClient(configured(), transport=transport).fetch(
        ["sofa"], queries={"sofa": "beige sofa"}, rank=lambda category, rows: [rows[1]["id"]]
    )
    assert details == [wanted]
    assert [product.id for product in result.products] == [wanted]


def glb(document: dict[str, Any]) -> bytes:
    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    chunk = struct.pack("<I4s", len(text), b"JSON") + text
    return struct.pack("<4sII", b"glTF", 2, 12 + len(chunk)) + chunk


MESH = {"asset": {"version": "2.0"}, "meshes": [{"primitives": []}]}


@pytest.mark.parametrize(
    "data",
    [
        b"PK not a model at all, but long",
        glb(MESH)[:-4],
        glb({"asset": {}}),
        glb({**MESH, "buffers": [{"uri": "https://example.com/a.bin"}]}),
        glb({**MESH, "images": 3}),
    ],
)
def test_bad_model_files_are_rejected(data: bytes) -> None:
    with pytest.raises(ModelFileError):
        validate_glb(data)


@pytest.mark.parametrize(
    "url", ["", "http://s.alicdn.com/a.jpg", "https://alicdn.com.evil.example/a.jpg"]
)
def test_only_listing_photos_are_downloaded(url: str) -> None:
    with pytest.raises(ValueError, match="listing photo"):
        download_listing_photo(url, 1000)


def test_model_lifecycle(tmp_path: Path) -> None:
    """Supplier file, turn, generation from a photo, and removal with the product."""
    folder = tmp_path / "local3d"
    settings = Photo3DSettings(local_3d_dir=folder, _env_file=None)
    model = glb(MESH)
    app.dependency_overrides[get_photo3d_settings] = lambda: settings
    try:
        with TestClient(app) as client:
            base = f"{API}/products/1601261155503"
            saved = client.post(
                f"{API}/products",
                json={
                    "url": LINK, "title": "Test sofa", "category": "sofa",
                    "width_cm": 220, "depth_cm": 95,
                },
            )
            assert saved.status_code == 200
            assert client.get(f"{base}/model").status_code == 404
            assert client.post(f"{base}/photo3d").status_code == 503
            assert client.post(f"{base}/model", files={"file": b"x"}).status_code == 422
            sent = client.post(f"{base}/model", files={"file": model})
            assert sent.json()["model_source"] == "supplier_file"
            assert client.post(f"{base}/model/turn").json()["model_turn"] == 1
            assert client.get(f"{base}/model").content == model

            # A stand-in interpreter copies a ready model to the worker's output path.
            (folder / "TripoSR" / "tsr").mkdir(parents=True)
            (folder / "weights").mkdir()
            (folder / "weights" / "model.ckpt").touch()
            (folder / "ready.glb").write_bytes(model)
            settings.python.parent.mkdir(parents=True)
            settings.python.write_text(f'#!/bin/sh\ncp "{folder}/ready.glb" "$5"\n')
            settings.python.chmod(0o755)
            photo = BytesIO()
            Image.new("RGB", (64, 64), "white").save(photo, "PNG")
            files = {"image": ("a.png", photo.getvalue(), "image/png")}
            assert client.post(f"{base}/photo3d", files=files).status_code == 202
            deadline = time.monotonic() + 10
            while (state := client.get(f"{base}/photo3d").json()["state"]) == "running":
                assert time.monotonic() < deadline
                time.sleep(0.05)
            assert state == "done"
            product = client.get(f"{API}/products").json()[0]
            assert (product["model_source"], product["model_turn"]) == ("photo_ai", 0)

            assert client.delete(base).status_code == 204
            assert client.get(f"{base}/model").status_code == 404
    finally:
        app.dependency_overrides.pop(get_photo3d_settings)


def test_assistant_without_a_search_key_returns_links(monkeypatch: pytest.MonkeyPatch) -> None:
    ai = LocalAISettings(local_ai_model="test", _env_file=None)
    app.dependency_overrides[get_local_ai_settings] = lambda: ai
    app.dependency_overrides[get_marketplace_settings] = lambda: MarketplaceSettings(
        searchapi_api_key=None, _env_file=None
    )
    monkeypatch.setattr(
        studio_api.LocalAI, "plan_searches", lambda self, wish, keys: {"sofa": "beige sofa"}
    )
    try:
        with TestClient(app) as client:
            result = client.post(
                f"{API}/assistant/search", json={"wish": "كنبة بيج", "categories": ["sofa"]}
            ).json()
    finally:
        app.dependency_overrides.clear()
    assert result["fetched"] is False and result["products"] == []
    assert result["searches"][0]["url"].startswith("https://www.alibaba.com/")


def alibaba_settings() -> AlibabaSettings:
    return AlibabaSettings(
        alibaba_app_key="500100",
        alibaba_app_secret="helloworld",
        alibaba_callback_url="https://home.example/studio/alibaba/callback",
        _env_file=None,
    )


class FakeAlibaba:
    """Answers in the shapes of the example responses in Alibaba's API reference."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.codes: dict[str, str] = {}
        self.expires_in = "864000"

    def __call__(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        self.calls.append((path, params))
        unsigned = {key: value for key, value in params.items() if key != "sign"}
        assert params["sign"] == sign("helloworld", path, unsigned)
        if path in self.codes:
            return {"code": self.codes[path], "message": "refused"}
        return {"code": "0", **getattr(self, path.rsplit("/", 1)[1])()}

    def create(self) -> dict[str, Any]:
        return {
            "access_token": "token-1", "refresh_token": "refresh-1",
            "expires_in": self.expires_in, "refresh_expires_in": "5184000",
        }

    def refresh(self) -> dict[str, Any]:
        return {"access_token": "token-2", "refresh_token": "refresh-2", "expires_in": "864000"}

    def search(self) -> dict[str, Any]:
        rows = [
            {"product_id": "1601261155501", "title": "Dear sofa", "price": "900-950"},
            {"product_id": "1601261155503", "title": "Fabric sofa", "price": "99"},
        ]
        return {"result": {"code": "200", "data": {"products": rows}}}

    def description(self) -> dict[str, Any]:
        return {"result": {"result_code": "200", "result_data": alibaba_product()}}

    def keyattributes(self) -> dict[str, Any]:
        size = {"name": "Size", "values": [{"value": "220*95*85cm"}]}
        groups = [{"type": "Key attributes", "attributes": [size]}]
        return {"result": {"result_code": "200", "result_data": {"attributes": groups}}}


def alibaba_product(**changes: Any) -> dict[str, Any]:
    def sku(status: str, *prices: str) -> dict[str, Any]:
        ladder = [
            {"min_quantity": str(10**i), "max_quantity": "-1", "price": price, "currency": "USD"}
            for i, price in enumerate(prices)
        ]
        return {"status": status, "unit": "Piece", "ladder_price": ladder}

    return {
        "product_id": "1601261155503", "title": "Fabric sofa", "status": "PRODUCT_ONLINE",
        "detail_url": LINK, "main_image": "https://sc04.alicdn.com/kf/a.jpg", "images": [],
        "min_order_quantity": "2", "currency": "USD", "supplier": "Example Co.",
        "skus": [sku("NORMAL", "238", "199"), sku("NORMAL", "250"), sku("CLOSED", "999")],
        **changes,
    }


def alibaba_account(tmp_path: Path, **product: Any) -> tuple[AlibabaAccount, FakeAlibaba]:
    fake = FakeAlibaba()
    fake.description = lambda: {  # type: ignore[method-assign, assignment]
        "result": {"result_code": "200", "result_data": alibaba_product(**product)}
    }
    return AlibabaAccount(alibaba_settings(), tmp_path / "a.sqlite3", send=fake), fake


def test_signature_matches_alibabas_documented_example() -> None:
    params = {
        "app_key": "12345678",
        "code": "3_500102_JxZ05Ux3cnnSSUm6dCxYg6Q26",
        "sign_method": "sha256",
        "simplify": "true",
        "timestamp": "1517820392000",
    }
    expected = "0B409A354C6FB222EE2C8095002ACDB2D30566151D1A2361AEE7D2627B9BCBEA"
    assert sign("helloworld", "/auth/token/create", params) == expected


def test_official_api_gives_price_size_and_link(tmp_path: Path) -> None:
    account, fake = alibaba_account(tmp_path)
    with pytest.raises(MarketplaceUnavailable):
        AlibabaClient(account)
    account.finish("code-1")
    result = AlibabaClient(account).fetch(["sofa"], price_max_usd=300)
    (product,) = result.products
    assert product.source == "alibaba_api"
    # The closed variant is ignored, and the dearest small-order price is the estimate.
    assert (product.price_min_usd, product.price_max_usd, product.minimum_order) == (199, 250, 2)
    assert (product.width_cm, product.depth_cm, product.height_cm) == (220, 95, 85)
    request = json.loads(fake.calls[1][1]["param0"])
    assert request["shipToCountry"] == "SA" and request["currency"] == "USD"
    assert fake.calls[1][1]["access_token"] == "token-1"


def test_official_api_never_guesses(tmp_path: Path) -> None:
    account, fake = alibaba_account(tmp_path, skus=[], currency="CNY")
    fake.codes["/eco/buyer/product/keyattributes"] = "InsufficientPermission"
    account.finish("code-1")
    (product,) = AlibabaClient(account).fetch(["sofa"]).products
    assert product.price_max_usd is None and product.width_cm is None

    fake.codes = {"/eco/buyer/product/search": "InsufficientPermission"}
    with pytest.raises(MarketplaceUnavailable, match="permission"):
        AlibabaClient(account).fetch(["sofa"])
    offline, _ = alibaba_account(tmp_path, status="PRODUCT_OFFLINE")
    assert AlibabaClient(offline).fetch(["sofa"]).products == []


def test_token_is_renewed_before_it_expires(tmp_path: Path) -> None:
    account, fake = alibaba_account(tmp_path)
    fake.expires_in = "60"
    account.finish("code-1")
    assert account.token() == "token-2"
    assert account.token() == "token-2"
    assert [path for path, _ in fake.calls].count("/auth/token/refresh") == 1
    account.disconnect()
    assert not account.connected


def test_connecting_needs_the_state_this_server_issued(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAlibaba()
    monkeypatch.setitem(AlibabaAccount.__init__.__kwdefaults__, "send", fake)
    app.dependency_overrides[get_alibaba_settings] = alibaba_settings
    try:
        with TestClient(app, follow_redirects=False) as client:
            url = client.post(f"{API}/alibaba/connect").json()["url"]
            assert url.startswith("https://openapi-auth.alibaba.com/oauth/authorize?")
            assert "helloworld" not in url
            state = url.rsplit("state=", 1)[1]
            callback = "/studio/alibaba/callback"
            forged = client.get(callback, params={"code": "code-1", "state": "forged"})
            assert forged.status_code == 400 and not fake.calls
            genuine = {"code": "code-1", "state": state}
            assert client.get(callback, params=genuine).status_code == 303
            assert client.get(callback, params=genuine).status_code == 400
            options = client.get(f"{API}/options").json()
            assert options["alibaba_connected"] and options["marketplace_configured"]
            assert client.delete(f"{API}/alibaba/connect").status_code == 204
            assert not client.get(f"{API}/options").json()["alibaba_connected"]
            pasted = {"address": f"https://home.example{callback}?code=code-2&state=x"}
            assert client.post(f"{API}/alibaba/connect/finish", json=pasted).status_code == 204
            assert client.get(f"{API}/options").json()["alibaba_connected"]
    finally:
        app.dependency_overrides.clear()


def test_pasted_address_must_hold_a_code() -> None:
    assert code_from_address(" 3_500102_Jx ") == "3_500102_Jx"
    with pytest.raises(ValueError, match="authorization code"):
        code_from_address("https://home.example/studio/alibaba/callback?error=denied")


# --- Shopify catalogue: payloads follow its documented search response -----------------


def listing(key: str = "5TZnRwt5oBg2qZ", **changes: Any) -> dict[str, Any]:
    variant = {
        "id": "gid://shopify/ProductVariant/1",
        "title": "Beige",
        "url": "https://www.shop.example/products/sofa?variant=1&_gsid=abc&utm_source=shopify",
        "price": {"amount": 283400, "currency": "SAR"},
        "seller": {"name": "Shop", "url": "https://www.shop.example"},
    }
    image = {"type": "image", "url": "https://cdn.shopify.com/s/files/1/a.png?v=2"}
    entry = {
        "id": f"gid://shopify/p/{key}",
        "title": "Linen sofa",
        "description": {"plain": "<p>Size: 250 × 90 × 85 cm</p>"},
        "media": [image],
        "variants": [variant | changes.pop("variant", {})],
    }
    return entry | changes


def shop_catalog(*entries: dict[str, Any], calls: list[Any] | None = None) -> ShopifyCatalog:
    def call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if calls is not None:
            calls.append((tool, arguments))
        wanted = arguments.get("ids")
        return {"products": [e for e in entries if wanted is None or e["id"] in wanted]}

    return ShopifyCatalog(ShopifyCatalogSettings(_env_file=None, shopify_catalog=True), call=call)


@pytest.mark.parametrize(
    ("title", "description", "category", "expected"),
    [
        ("Sofa 250x90x85 cm - Beige", "", "sofa", (250, 90, 85)),
        ("Sofa", '<li>75.2" L x 30.3" W x 33.9" H</li>', "sofa", (191, 77, 86.1)),
        ("Sofa", "Size: 191 x 77 x 86 cm (75.2 x 30.3 x 33.9 inch)", "sofa", (191, 77, 86)),
        ("Bed", "Overall: 82.1 x 77.6 x 46.5 inches", "bed", (197.1, 208.5, 118.1)),
        ("Sofa", "Width: 220 cm\nDepth: 95 cm\nHeight: 80 cm", "sofa", (220, 95, 80)),
        ("كنبة", "العرض: 220 سم\nالعمق: 95 سم\nالارتفاع: 80 سم", "sofa", (220, 95, 80)),
        ("TV stand 180cm", "150x40x50 cm\n180x40x50 cm", "tv_stand", (180, 40, 50)),
        ("TV stand", "150x40x50 cm\n180x40x50 cm", "tv_stand", None),
        ("Sofa", "Carton size: 200 x 90 x 60 cm", "sofa", None),
        ("3 seater sofa", "Seat size: 180 x 66 x 45 cm", "sofa", None),
        ("Sofa", "250 x 90 x 85", "sofa", None),
        ("Beige rug\n4' x 6'", "", "rug", (182.9, 121.9, None)),
        ("Rug - 200 x 290 cm", "160 x 230 cm\n240 x 340 cm", "rug", (290, 200, None)),
        ("Rug", "160 x 230 cm\n200 x 290 cm", "rug", None),
        ("Lamp", "Ø 15.7″ x H 61″ / Dia 40cm x H 155cm", "floor_lamp", (39.9, 39.9, 154.9)),
        ("Canvas 60x90 cm", "", "wall_art", (60, 3, 90)),
        ("Canvas", '24"H x 18"', "wall_art", (45.7, 3, 61)),
    ],
)
def test_size_from_shop_text(
    title: str, description: str, category: str, expected: tuple[float, float, float] | None
) -> None:
    size = size_from_text(title, description, category)
    actual = (size.width_cm, size.depth_cm, size.height_cm) if size else None
    assert bool(actual) == bool(expected)
    for value, wanted in zip(actual or (), expected or (), strict=True):
        assert value == (None if wanted is None else pytest.approx(wanted, abs=0.1))


def test_missing_size_is_an_estimate_only_for_pieces_that_hardly_differ() -> None:
    price = {"price": {"amount": 40000, "currency": "SAR"}}
    bare = {"description": {"plain": "Comfortable"}, "variant": price}
    [chair] = shop_catalog(listing(title="Office chair", **bare)).search("x", "office_chair")
    assert (chair.width_cm, chair.size_source) == (65, SizeSource.USUAL)
    [tree] = shop_catalog(listing(title="Olive tree 180 cm", **bare)).search("x", "plant")
    assert (tree.height_cm, tree.size_source) == (180, SizeSource.USUAL)
    bare["variant"] = {"price": {"amount": 90000, "currency": "SAR"}}
    [sofa] = shop_catalog(listing(**bare)).search("x", "sofa")
    assert not sofa.placeable


def test_sensible_prices_are_offered_before_dear_ones() -> None:
    dear = listing(key="dearsofa1", variant={"price": {"amount": 900000, "currency": "USD"}})
    fair = listing(key="fairsofa1")
    result = shop_catalog(dear, fair).fetch(["sofa"])
    assert [product.id for product in result.products] == ["shopify-fairsofa1"]
    assert [p.id for p in shop_catalog(dear).fetch(["sofa"]).products] == ["shopify-dearsofa1"]


def test_catalogue_pause_request_is_respected(monkeypatch: pytest.MonkeyPatch) -> None:
    pauses: list[float] = []

    def busy(*_: Any, **__: Any) -> Any:
        raise HTTPError("https://catalog.shopify.com", 429, "slow down", Message(), None)

    monkeypatch.setattr("furniture_ai.studio.shopify_catalog.urlopen", busy)
    monkeypatch.setattr("furniture_ai.studio.shopify_catalog.time.sleep", pauses.append)
    with pytest.raises(MarketplaceError, match="limit"):
        ShopifyCatalog(
            ShopifyCatalogSettings(_env_file=None, shopify_catalog=True)
        ).search("sofa", "sofa")
    assert pauses == [1.5, 4.0]


def test_catalogue_listing_keeps_its_source_price_and_link() -> None:
    calls: list[Any] = []
    [found] = shop_catalog(listing(), calls=calls).search("beige sofa", "sofa")
    assert calls[0][1]["filters"]["ships_to"] == {"country": "SA"}
    assert found.id == "shopify-5TZnRwt5oBg2qZ"
    assert (found.price_text, found.price_max_usd) == ("2,834.00 SAR", 755.73)
    assert (found.width_cm, found.depth_cm) == (250, 90)
    assert found.url.endswith("&_gsid=abc&utm_source=shopify")
    assert found.source == "shopify_catalog"
    assert found.image_url == "https://cdn.shopify.com/s/files/1/a.png?v=2&width=800"


def test_other_currencies_are_converted_only_with_a_published_rate() -> None:
    euros = listing(variant={"price": {"amount": 71389, "currency": "EUR"}})
    [found] = shop_catalog(euros).search("sofa", "sofa")
    assert (found.price_text, found.price_max_usd) == ("713.89 EUR", 764.65)
    assert found.price_converted
    entry = listing(variant={"price": {"amount": 1599900, "currency": "INR"}})
    [found] = shop_catalog(entry).search("sofa", "sofa")
    assert (found.price_text, found.price_max_usd) == ("15,999.00 INR", None)


@pytest.mark.parametrize(
    "entry",
    [
        listing(title="Sofa slipcover"),
        listing(title="L-shape sofa"),
        listing(title="Dining chair"),
        listing(variant={"price": {"amount": 4692, "currency": "USD"}}),
        listing(variant={"url": "http://shop.example/x"}),
        listing(variant={"url": "https://127.0.0.1/x"}),
        listing(id="gid://shopify/p/../../x"),
    ],
)
def test_unsuitable_catalogue_results_are_left_out(entry: dict[str, Any]) -> None:
    assert shop_catalog(entry).search("sofa", "sofa") == []


def aged(product: StudioProduct, **age: int) -> StudioProduct:
    then = datetime.now(UTC) - timedelta(**age)
    return product.model_copy(update={"retrieved_at": then.isoformat(timespec="seconds")})


def test_old_prices_are_renewed_or_removed() -> None:
    [found] = shop_catalog(listing()).search("sofa", "sofa")
    calls: list[Any] = []
    cheaper = listing(variant={"price": {"amount": 200000, "currency": "SAR"}})
    assert refresh([found], shop_catalog(cheaper, calls=calls)) == [found]
    assert calls == []
    mine = aged(found, minutes=11).model_copy(
        update={"width_cm": 240, "size_source": SizeSource.USER, "model_turn": 2}
    )
    [renewed] = refresh([mine], shop_catalog(cheaper))
    assert renewed.price_text == "2,000.00 SAR"
    assert (renewed.width_cm, renewed.model_turn) == (240, 2)
    [gone] = refresh([aged(found, minutes=11)], shop_catalog())
    assert (gone.price_text, gone.price_max_usd, gone.title) == (None, None, "Linen sofa")
    [dayold] = refresh([aged(found, hours=25)], None)
    assert (dayold.title, dayold.image_url, dayold.width_cm) == ("كنبة", None, 250)


def test_search_tool_answers_and_saves_only_on_request() -> None:
    client = TestClient(app)
    query = {"q": "beige sofa", "category": "sofa"}
    assert client.get(f"{API}/search", params=query).status_code == 503
    app.dependency_overrides[studio_api.get_catalog] = lambda: shop_catalog(listing())
    [found] = client.get(f"{API}/search", params=query).json()["products"]
    assert found["supplier_name"] == "Shop"
    assert client.get(f"{API}/products").json() == []
    chosen = {"product_id": found["id"], "category": "sofa", "style": "japandi"}
    saved = client.post(f"{API}/products/catalog", json=chosen).json()
    assert saved["style"] == "japandi"
    room = {"id": "a", "room_type": "living_room", "width_cm": 550, "length_cm": 450}
    design = client.post(f"{API}/design", json={"manual_rooms": [room], "style": "japandi"})
    assert design.json()["purchase"][0]["product"]["id"] == found["id"]
    assert client.delete(f"{API}/products/{found['id']}").status_code == 204


def test_automatic_search_never_spends_paid_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    def paid(*_: Any) -> None:
        raise AssertionError("SearchApi must not be used")

    monkeypatch.setattr(studio_api, "MarketplaceClient", paid)
    app.dependency_overrides[get_marketplace_settings] = configured
    app.dependency_overrides[studio_api.get_catalog] = lambda: shop_catalog(listing())
    body = {"categories": ["sofa", "bed"], "style": "modern_warm", "automatic": True}
    result = TestClient(app).post(f"{API}/products/fetch", json=body).json()
    assert [p["style"] for p in result["products"]] == ["modern_warm"]
    assert result["without_result"] == ["bed"]


# --- supplier messages: no test opens a connection ------------------------------------


def mailbox(**changes: Any) -> InquirySettings:
    values = {
        "supplier_smtp_host": "smtp.test", "supplier_smtp_user": "me@home.test",
        "supplier_smtp_password": "secret", "supplier_from_name": "Buyer",
    }
    return InquirySettings(_env_file=None, **(values | changes))


def sofa(host: str = "www.shop.example", key: str = "5TZnRwt5oBg2qZ") -> StudioProduct:
    seller = {"seller": {"name": host, "url": f"https://{host}"}}
    return shop_catalog(listing(key, variant=seller)).search("sofa", "sofa")[0]


def test_each_shop_gets_one_message_with_only_known_facts(tmp_path: Path) -> None:
    log, sent = InquiryLog(tmp_path / "i.sqlite3"), []
    wanted = [(sofa(), 1), (sofa(key="AAAAAAAA"), 2)]
    [ready] = prepare(wanted, log, "Buyer", "SA", find=lambda _: "sales@shop.example")
    assert "Quantity: 2" in ready.body and "2,834.00 SAR" in ready.body
    assert "Saudi Arabia" in ready.body and "السلام عليكم" in ready.body
    record = lambda inquiry, _: sent.append(inquiry.email)  # noqa: E731
    done = deliver(ready.supplier, log, mailbox(), automatic=True, send=record)
    assert done and done.state is InquiryState.SENT
    assert deliver(ready.supplier, log, mailbox(), automatic=False, send=record) is None
    [again] = prepare(wanted, log, "Buyer", "SA", find=lambda _: "sales@shop.example")
    assert again.state is InquiryState.SENT
    assert sent == ["sales@shop.example"]


def test_switch_daily_limit_and_failure_stop_automatic_messages(tmp_path: Path) -> None:
    log = InquiryLog(tmp_path / "i.sqlite3")
    shops = [f"s{n}.example" for n in range(3)]
    for shop in shops:
        prepare([(sofa(shop), 1)], log, "", "SA", find=lambda _: "a@shop.example")
    limited = mailbox(supplier_daily_limit=1)

    def refuse(*_: Any) -> None:
        raise OSError("no server")

    log.set_automatic(False)
    assert deliver(shops[0], log, limited, automatic=True, send=refuse) is None
    log.set_automatic(True)
    failed = deliver(shops[0], log, limited, automatic=True, send=refuse)
    assert failed and failed.state is InquiryState.FAILED
    # A failure is retried only when the person asks.
    assert deliver(shops[0], log, limited, automatic=True, send=lambda *_: None) is None
    assert deliver(shops[0], log, limited, automatic=False, send=lambda *_: None)
    assert deliver(shops[1], log, limited, automatic=True, send=lambda *_: None) is None


def test_address_comes_from_the_shops_own_page_and_robots_rules() -> None:
    page = (
        '<a href="mailto:Care@shop.example">x</a> no-reply@shop.example logo@2x.png '
        "a@agency.example"
    )

    def shop(robots: str) -> Any:
        def read(url: str) -> str:
            return robots if url.endswith("robots.txt") else page

        return read

    open_rules, closed = "User-agent: *\nAllow: /", "User-agent: *\nDisallow: /"
    address = "https://www.shop.example"
    assert find_address(address, read=shop(open_rules)) == "care@shop.example"
    assert find_address(address, read=shop(closed)) is None


def test_private_hosts_are_never_read(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = [(2, 1, 6, "", ("127.0.0.1", 443))]
    monkeypatch.setattr(mail.socket, "getaddrinfo", lambda *_, **__: answer)
    assert find_address("https://shop.example") is None


def test_email_is_encrypted_and_plain(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    steps: list[Any] = []

    class Server:
        def __init__(self, *_: Any, **__: Any) -> None: ...

        def __enter__(self) -> Server:
            return self

        def __exit__(self, *_: Any) -> None: ...

        def starttls(self) -> None:
            steps.append("tls")

        def login(self, *_: Any) -> None:
            steps.append("login")

        def send_message(self, message: EmailMessage) -> None:
            steps.append(message)

    monkeypatch.setattr(mail.smtplib, "SMTP", Server)
    log = InquiryLog(tmp_path / "i.sqlite3")
    [ready] = prepare([(sofa(), 1)], log, "", "SA", find=lambda _: "a@shop.example")
    mail.send_email(ready, mailbox(supplier_smtp_port=587))
    assert steps[:2] == ["tls", "login"]
    assert steps[2]["To"] == "a@shop.example" and steps[2]["From"] == "Buyer <me@home.test>"


def test_api_sends_by_itself_only_with_a_mailbox(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr(studio_api, "prepare", lambda *a: prepare(
        *a, find=lambda _: "a@shop.example"
    ))
    monkeypatch.setattr(studio_api, "deliver", lambda *a, **k: deliver(
        *a, **k, send=lambda inquiry, _: sent.append(inquiry.supplier)
    ))
    app.dependency_overrides[studio_api.get_catalog] = lambda: shop_catalog(listing())
    client = TestClient(app)
    chosen = {"product_id": "shopify-5TZnRwt5oBg2qZ", "category": "sofa"}
    client.post(f"{API}/products/catalog", json=chosen)
    body = {"items": [{"product_id": chosen["product_id"]}]}
    app.dependency_overrides[get_inquiry_settings] = lambda: InquirySettings(_env_file=None)
    waiting = client.post(f"{API}/inquiries", json=body).json()
    assert (waiting["mailbox_configured"], waiting["items"][0]["state"]) == (False, "ready")
    send = {"supplier": waiting["items"][0]["supplier"]}
    assert client.post(f"{API}/inquiries/send", json=send).status_code == 503
    app.dependency_overrides[get_inquiry_settings] = lambda: mailbox()
    client.post(f"{API}/inquiries/automatic", json={"automatic": False})
    client.post(f"{API}/inquiries", json=body)
    assert sent == []
    client.post(f"{API}/inquiries/automatic", json={"automatic": True})
    client.post(f"{API}/inquiries", json=body)
    client.post(f"{API}/inquiries", json=body)
    assert sent == ["shop.example"]
    assert client.get(f"{API}/inquiries").json()["items"][0]["state"] == "sent"


# --- the shop's own 3D model -----------------------------------------------------------

GLB = "https://cdn.shopify.com/3d/models/o/abc/sofa.glb"


def model_header(width: float, height: float, depth: float) -> dict[str, Any]:
    """A box in metres, stored at half size under a node that doubles and turns it."""
    half = [width / 4, height / 4, depth / 4]
    box = {"min": [-value for value in half], "max": half}
    return {
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"scale": [2, 2, 2], "children": [1]}, {"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "accessors": [box],
    }


def test_model_gives_true_size_and_front(monkeypatch: pytest.MonkeyPatch) -> None:
    def measured(size: tuple[float, float, float], category: str) -> Any:
        monkeypatch.setattr(shop_model, "read_header", lambda _: model_header(*size))
        found = shop_model.size_from_model(GLB, category)
        return found and ((found[0].width_cm, found[0].depth_cm, found[0].height_cm), found[1])

    assert measured((2.28, 0.83, 0.95), "sofa") == ((228, 95, 83), 0)
    # Lying along the other axis, it is turned so its front faces the room.
    assert measured((0.95, 0.83, 2.28), "sofa") == ((228, 95, 83), 1)
    assert measured((0.55, 0.45, 0.9), "coffee_table") == ((90, 55, 45), 1)
    # Modelled in centimetres instead of metres: not usable at true size.
    assert measured((228, 83, 95), "sofa") is None


@pytest.mark.parametrize("url", [
    "http://cdn.shopify.com/3d/models/a.glb",
    "https://cdn.shopify.com.evil.example/3d/models/a.glb",
    "https://cdn.shopify.com/s/files/a.glb",
    "https://cdn.shopify.com/3d/models/a.usdz",
])
def test_models_come_only_from_the_shop_file_host(url: str) -> None:
    assert not shop_model.is_shop_model(url)
    with pytest.raises(ValueError, match="Not a shop model"):
        shop_model.read_header(url)


def test_products_with_their_own_model_are_measured_and_preferred(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shop_model, "read_header", lambda _: model_header(2.28, 0.83, 0.95))
    media = [
        {"type": "image", "url": "https://cdn.shopify.com/s/files/1/a.png?v=2"},
        {"type": "model_3d", "sources": [{"url": GLB.replace(".glb", ".usdz")}, {"url": GLB}]},
    ]
    plain, real = listing(key="plainsofa1"), listing(key="modelsofa1", media=media)
    calls: list[Any] = []
    products = shop_catalog(plain, real, calls=calls).fetch(["sofa"], style="japandi").products
    exact = next(product for product in products if product.id == "shopify-modelsofa1")
    assert (exact.model_url, exact.model_source) == (GLB, "shop")
    assert (exact.width_cm, exact.size_source) == (228, SizeSource.MODEL)
    assert calls[0][1]["query"].startswith("IKEA 3-seat sofa")

    room = {"id": "r", "room_type": "living_room", "width_cm": 560, "length_cm": 460}
    request = StudioDesignRequest.model_validate({"manual_rooms": [room], "style": "japandi"})
    result = design_home(request, products)
    chosen = next(item for item in result.rooms[0].items if item.category == "sofa")
    assert chosen.product and chosen.product.id == exact.id


def test_a_sofa_found_for_the_majlis_still_serves_the_living_room(tmp_path: Path) -> None:
    store = ProductStore(tmp_path / "p.sqlite3")
    [sofa] = shop_catalog(listing()).search("x", "sofa")
    majlis = sofa.model_copy(update={"category": "majlis_sofa"})
    studio_api._save_fetched([sofa, majlis], store)
    assert [product.category for product in store.list()] == ["sofa"]
    assert serves("sofa", "majlis_sofa") and not serves("majlis_sofa", "sofa")


def test_exchange_rates_are_recent_or_absent() -> None:
    text = (
        "observation_date,DEXUSEU,DEXUSUK,DEXUSAL,DEXCAUS,DEXINUS,DEXSZUS\n"
        "1980-01-02,,2.25,1.10,1.16,8.0,1.58\n"
        "2026-12-23,1.0700,1.28,0.65,1.43,92.8,0.86\n"
        "2026-12-24,1.0711,,,1.25,,\n"
    )
    found = read_rates(text, today=date(2026, 12, 29))
    assert (found["EUR"], found["CAD"], found["GBP"]) == (1.0711, 0.8, 1.28)
    # An old file must never price anything.
    assert read_rates(text, today=date(2027, 6, 1)) == {}
    rates = ExchangeRates(lambda: (_ for _ in ()).throw(URLError("down")))
    assert rates.dollars(10, "EUR") is None


def test_model_decoder_is_served_and_allowed() -> None:
    client = TestClient(app)
    page = client.get("/studio/draco_decoder.js")
    assert page.status_code == 200 and "Apache License" in page.text[:400]
    assert client.get("/studio/photoreal.js").status_code == 200
    policy = page.headers["content-security-policy"]
    assert "https://cdn.shopify.com/3d/" in policy and "worker-src blob:" in policy


# --- room picture ----------------------------------------------------------------------


def test_room_picture_job(tmp_path: Path) -> None:
    client = TestClient(app)
    Image.new("RGB", (832, 624), "white").save(view := BytesIO(), "PNG")
    upload = {"files": {"view": ("v.png", view.getvalue(), "image/png")}}
    form = {"room_type": "living_room", "style": "japandi"}
    absent = RoomPhotoSettings(_env_file=None, room_photo_dir=tmp_path)
    app.dependency_overrides[get_room_photo_settings] = lambda: absent
    assert client.post(f"{API}/room-photo", data=form, **upload).status_code == 503

    class Ready(RoomPhotoSettings):
        @property
        def configured(self) -> bool:
            return True

    prompts: list[str] = []

    def drawer(layout: bytes, sheet: Any, prompt: str, _: Any) -> bytes:
        prompts.append(prompt)
        with Image.open(BytesIO(layout)) as picture:
            assert picture.size == SIZE
        return b"jpeg"

    jobs = RoomPhotoJobs(drawer)
    app.dependency_overrides[get_room_photo_settings] = lambda: Ready(_env_file=None)
    app.dependency_overrides[studio_api.get_room_photo_jobs] = lambda: jobs
    key = client.post(f"{API}/room-photo", data=form, **upload).json()["id"]
    for _ in range(100):
        if client.get(f"{API}/room-photo/{key}").json()["state"] != "running":
            break
        time.sleep(0.02)
    assert client.get(f"{API}/room-photo/{key}/image").content == b"jpeg"
    assert "living room" in prompts[0] and "Japandi" in prompts[0]
    assert client.get(f"{API}/room-photo/nope/image").status_code == 404


def test_product_sheet_holds_every_photo_in_the_order_described() -> None:
    sheet = product_sheet([Image.new("RGB", (300, 200), c) for c in ("red", "blue", "green")])
    assert sheet.size == SHEET
    assert sheet.getpixel((SHEET[0] // 4, SHEET[1] // 4)) == (255, 0, 0)
    assert sheet.getpixel((SHEET[0] * 3 // 4, SHEET[1] // 4)) == (0, 0, 255)
    prompt = describe("bedroom", "", [("bed", 1), ("nightstand", 2)])
    assert "photo 1: the bed; photo 2: the nightstand (2 identical pieces" in prompt
    assert "add no windows" in prompt
    kept = describe("bedroom", "", [("wall_art", 1)], ["bed"])
    assert "accurate models of the real products: bed." in kept and "photo 1: the wall art" in kept
    assert "Image 2" not in describe("bedroom", "", [], ["bed"])
