"""Marketplace tests use hand-written payloads in SearchApi's documented shape."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from furniture_ai.api_entry import app
from furniture_ai.studio import api as studio_api
from furniture_ai.studio.contracts import SizeSource
from furniture_ai.studio.marketplace import (
    MarketplaceClient,
    MarketplaceError,
    MarketplaceSettings,
    MarketplaceUnavailable,
    get_marketplace_settings,
    product_from_detail,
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
