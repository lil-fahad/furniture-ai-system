"""Marketplace tests use hand-written payloads in SearchApi's documented shape."""

from __future__ import annotations

import json
import struct
import time
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from furniture_ai.api_entry import app
from furniture_ai.studio import api as studio_api
from furniture_ai.studio.contracts import SizeSource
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
from furniture_ai.studio.sizes import parse_size, size_from_attributes

API = "/api/v2/studio"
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
