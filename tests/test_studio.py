from __future__ import annotations

from collections.abc import Iterator
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from shapely.geometry import Polygon, box

from furniture_ai.api_entry import app
from furniture_ai.studio.contracts import (
    ManualRoom,
    ProductSource,
    SizeSource,
    StudioDesignRequest,
    StudioProduct,
)
from furniture_ai.studio.plan_reader import extract_rooms
from furniture_ai.studio.planner import Option, RoomPlanner, RoomSpace
from furniture_ai.studio.programs import CATEGORIES, ROOM_LABELS_AR, ROOM_PROGRAMS
from furniture_ai.studio.service import design_home
from furniture_ai.studio.shopify_catalog import get_shopify_settings
from furniture_ai.studio.sizes import plausible

API = "/api/v2/studio"
DOOR = {"kind": "door", "wall": "bottom", "offset_cm": 30, "width_cm": 90}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SHOPIFY_CATALOG", "0")
    get_shopify_settings.cache_clear()
    yield TestClient(app)
    get_shopify_settings.cache_clear()


def product(product_id: str = "1600000001", **changes: object) -> StudioProduct:
    values: dict[str, object] = {
        "id": product_id,
        "title": "Test sofa",
        "category": "sofa",
        "url": f"https://www.alibaba.com/product-detail/x_{product_id}.html",
        "price_min_usd": 200,
        "price_max_usd": 300,
        "minimum_order": 1,
        "width_cm": 220,
        "depth_cm": 90,
        "size_source": SizeSource.USER,
        "source": ProductSource.USER_LINK,
        "retrieved_at": "2026-12-29T00:00:00+00:00",
    }
    return StudioProduct.model_validate({**values, **changes})


def room(**changes: object) -> ManualRoom:
    values = {
        "id": "r1", "room_type": "living_room", "width_cm": 500, "length_cm": 400,
        "openings": [DOOR],
    }
    return ManualRoom.model_validate({**values, **changes})


def design(rooms: list[ManualRoom], products: list[StudioProduct] | None = None, **extra: object):
    return design_home(StudioDesignRequest(manual_rooms=rooms, **extra), products or [])


def test_programs_are_complete_and_sizes_plausible() -> None:
    assert set(ROOM_PROGRAMS) == set(ROOM_LABELS_AR)
    for slots in ROOM_PROGRAMS.values():
        keys = {slot.key for slot in slots}
        for slot in slots:
            assert slot.anchor is None or slot.anchor in keys
            assert all(plausible(slot.category, *size) for size in slot.sizes)


@pytest.mark.parametrize(
    ("room_type", "width", "length"),
    [
        ("living_room", 500, 420), ("majlis", 600, 400), ("bedroom", 420, 400),
        ("kids_room", 350, 320), ("dining_room", 420, 360), ("kitchen", 380, 340),
        ("office", 320, 300), ("bathroom", 220, 200), ("entrance", 250, 200),
        ("storage", 220, 180),
    ],
)
def test_ordinary_rooms_are_fully_furnished_and_valid(
    room_type: str, width: float, length: float
) -> None:
    result = design([room(room_type=room_type, width_cm=width, length_cm=length)])
    placed = {item.slot for item in result.rooms[0].items}
    area = width * length / 10_000
    needed = {s.key for s in ROOM_PROGRAMS[room_type] if s.required and area >= s.min_area_m2}
    assert needed <= placed
    assert result.validation.valid
    assert result.rooms[0].notes == []


def test_furniture_keeps_the_door_swing_clear() -> None:
    result = design([room(room_type="bedroom", width_cm=360, length_cm=330)])
    swing = box(30, 330 - 90, 120, 330)
    for item in result.floor_plan.rooms[0].furniture:
        assert item.rotation_degrees % 90 == 0
        turned = item.rotation_degrees % 180 == 90
        w, d = (item.depth, item.width) if turned else (item.width, item.depth)
        shape = box(
            item.center.x - w / 2, item.center.y - d / 2,
            item.center.x + w / 2, item.center.y + d / 2,
        )
        assert shape.intersection(swing).area < 1


def test_tv_faces_the_sofa() -> None:
    items = {item.slot: item for item in design([room()]).rooms[0].items}
    turn = abs(items["sofa"].rotation_degrees - items["tv_stand"].rotation_degrees)
    assert turn == pytest.approx(180)


def test_l_shaped_room_leaves_the_missing_corner_empty() -> None:
    cut = {"corner": "top_right", "width_cm": 200, "length_cm": 150}
    result = design([room(room_type="bedroom", width_cm=550, length_cm=450, cut=cut)])
    outline = Polygon([(p.x, p.y) for p in result.rooms[0].polygon])
    assert outline.area == pytest.approx(550 * 450 - 200 * 150)
    assert result.validation.valid
    assert result.rooms[0].items


def test_small_room_reports_what_does_not_fit() -> None:
    result = design([room(room_type="bedroom", width_cm=210, length_cm=230)])
    assert result.validation.valid
    assert any("لم تتسع" in note for note in result.rooms[0].notes)


def test_no_products_means_nothing_is_presented_as_real() -> None:
    result = design([room()])
    assert result.real_items == 0
    assert result.purchase == []
    assert result.total_usd == 0
    for item in result.rooms[0].items:
        assert item.product is None
        assert item.search_url.startswith("https://www.alibaba.com/trade/search?")


def test_real_product_is_used_at_its_own_size_with_price_and_minimum_order() -> None:
    result = design([room()], [product(minimum_order=5)])
    sofa = next(item for item in result.rooms[0].items if item.slot == "sofa")
    assert sofa.product is not None
    assert (sofa.width_cm, sofa.depth_cm) == (220, 90)
    assert result.total_usd == 300
    assert result.total_sar == 1125
    assert result.purchase[0].below_minimum_order


def test_product_without_size_is_never_placed() -> None:
    unknown = product(width_cm=None, depth_cm=None, size_source=SizeSource.UNKNOWN)
    assert design([room()], [unknown]).real_items == 0


def test_product_too_large_for_the_room_is_not_forced() -> None:
    large = product(width_cm=400, depth_cm=200)
    result = design([room(width_cm=300, length_cm=300)], [large])
    assert result.real_items == 0
    assert any("لا تناسب" in note for note in result.rooms[0].notes)


def test_choice_and_budget_change_the_selected_product() -> None:
    near = product("1600000001", width_cm=240, price_max_usd=900)
    cheap = product("1600000002", width_cm=200, price_min_usd=100, price_max_usd=100)
    assert design([room()], [near, cheap]).purchase[0].product.id == near.id
    assert design([room()], [near, cheap], budget_usd=500).purchase[0].product.id == cheap.id
    chosen = design([room()], [near, cheap], choices={"r1:sofa": cheap.id})
    assert chosen.purchase[0].product.id == cheap.id


def test_unreachable_furniture_is_reported() -> None:
    space = RoomSpace(box(0, 0, 300, 300))
    slot = next(s for s in ROOM_PROGRAMS["storage"] if s.key == "cabinet")
    plan = RoomPlanner(space).plan([slot], {"cabinet": [Option(120, 45)]})
    assert plan.blocked == []
    narrow = RoomPlanner(RoomSpace(box(0, 0, 130, 92)))
    item = narrow._place_slot(slot, [Option(120, 45)], [])
    assert item == []


def floor_plan_png() -> bytes:
    image = Image.new("RGB", (1200, 900), "white")
    draw = ImageDraw.Draw(image)
    for line in (
        (93, 100, 1107, 100), (93, 800, 1107, 800), (100, 100, 100, 800), (1100, 100, 1100, 800),
        (600, 100, 600, 360), (600, 450, 600, 800), (600, 450, 1100, 450),
        (100, 520, 300, 520), (390, 520, 600, 520),
    ):
        draw.line(line, fill="black", width=14)
    # Entrance, an inner door, and a window drawn as two thin lines.
    for gap in ((420, 790, 510, 810), (760, 440, 850, 460), (250, 90, 430, 110)):
        draw.rectangle(gap, fill="white")
    draw.line((250, 97, 430, 97), fill="black", width=2)
    draw.line((250, 103, 430, 103), fill="black", width=2)
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def test_plan_with_open_doors_and_windows_yields_every_room() -> None:
    rooms = extract_rooms(Image.open(BytesIO(floor_plan_png())))
    assert len(rooms) == 4
    expected = sorted([500 * 420, 500 * 350, 500 * 280, 500 * 350])
    for found, real in zip(sorted(r.area for r in rooms), expected, strict=True):
        assert found == pytest.approx(real, rel=0.12)


def test_blank_image_asks_for_drawing_instead_of_inventing_a_room(client: TestClient) -> None:
    output = BytesIO()
    Image.new("RGB", (400, 300), "white").save(output, "PNG")
    files = {"image": ("p.png", output.getvalue(), "image/png")}
    response = client.post(f"{API}/plan", files=files)
    assert response.status_code == 200
    assert response.json()["rooms"] == []


def test_plan_to_design_uses_the_real_measurement(client: TestClient) -> None:
    response = client.post(f"{API}/plan", files={"image": ("p.png", floor_plan_png(), "image/png")})
    rooms = [
        {"id": r["id"], "room_type": "bedroom", "polygon": r["polygon"]}
        for r in response.json()["rooms"]
    ]
    body = {"plan": {"rooms": rooms, "scale": {"room_id": rooms[0]["id"], "real_cm": 500}}}
    result = client.post(f"{API}/design", json=body)
    assert result.status_code == 200
    payload = result.json()
    assert payload["rooms"][0]["width_cm"] == pytest.approx(500)
    assert payload["validation"]["valid"]
    assert any("باب" in note for note in payload["rooms"][0]["notes"])


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"manual_rooms": [{"id": "a", "room_type": "cave", "width_cm": 300, "length_cm": 300}]},
        {"manual_rooms": [{"id": "a", "room_type": "office", "width_cm": 300, "length_cm": 300,
                           "openings": [{"wall": "top", "offset_cm": 250, "width_cm": 90}]}]},
        {"plan": {"rooms": [{"id": "a", "room_type": "office", "polygon": [
            {"x": 0, "y": 0}, {"x": 9, "y": 9}, {"x": 0, "y": 9}, {"x": 9, "y": 0}]}],
            "scale": {"room_id": "a", "real_cm": 400}}},
        {"plan": {"rooms": [{"id": "a", "room_type": "office", "polygon": [
            {"x": 0, "y": 0}, {"x": 9, "y": 0}, {"x": 9, "y": 9}]}],
            "scale": {"room_id": "b", "real_cm": 400}}},
    ],
)
def test_invalid_design_input_is_rejected(client: TestClient, body: dict[str, object]) -> None:
    assert client.post(f"{API}/design", json=body).status_code == 422


def test_web_app_is_served_with_a_strict_policy(client: TestClient) -> None:
    page = client.get("/")
    assert page.status_code == 200
    assert 'dir="rtl"' in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert client.get("/studio/app.js").status_code == 200
    assert client.get("/studio/../api.py").status_code == 404
    assert client.get("/studio/index.html").status_code == 404


def test_studio_api_requires_the_service_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from furniture_ai.config import get_settings

    monkeypatch.setenv("SERVICE_API_KEY", "a-long-service-key-for-tests")
    get_settings.cache_clear()
    assert client.get(f"{API}/options").status_code == 401
    headers = {"X-API-Key": "a-long-service-key-for-tests"}
    payload = client.get(f"{API}/options", headers=headers).json()
    assert len(payload["categories"]) == len(CATEGORIES)
