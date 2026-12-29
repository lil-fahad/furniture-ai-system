"""Listings from Alibaba.com's own buyer API, with the owner's app and buyer account.

Written from the public reference at https://openapi.alibaba.com/doc/api.htm (Product
Search, Get Product Description, Get Product Key Attributes) and the guides on signing
and buyer authorization. The app must be approved by Alibaba.com, and a buyer must
authorize it once; the resulting token stays on this server.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from furniture_ai.studio.contracts import (
    ProductSource,
    SizeSource,
    StudioProduct,
    alibaba_product_id,
    alibaba_url,
)
from furniture_ai.studio.marketplace import (
    MarketplaceClient,
    MarketplaceError,
    MarketplaceUnavailable,
    _image,
    _text,
)
from furniture_ai.studio.sizes import size_from_attributes

GATEWAY = "https://openapi-api.alibaba.com/rest"
AUTHORIZE_URL = "https://openapi-auth.alibaba.com/oauth/authorize"
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_STATE_SECONDS = 15 * 60
# The documentation asks for a refresh half an hour before the token expires.
_REFRESH_BEFORE_SECONDS = 30 * 60


class AlibabaSettings(BaseSettings):
    alibaba_app_key: str = Field(default="", max_length=60)
    alibaba_app_secret: SecretStr | None = None
    # Must be exactly the callback URL registered for the app in Alibaba's console.
    alibaba_callback_url: str = ""
    alibaba_ship_to: str = Field(default="SA", pattern=r"^[A-Z]{2}$")

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    @field_validator("alibaba_callback_url")
    @classmethod
    def web_address(cls, value: str) -> str:
        value = value.strip()
        parts = urlsplit(value)
        if value and (parts.scheme not in {"http", "https"} or not parts.hostname):
            raise ValueError("ALIBABA_CALLBACK_URL must be a web address")
        return value

    @property
    def configured(self) -> bool:
        secret = self.alibaba_app_secret
        return bool(
            self.alibaba_app_key.strip()
            and secret is not None
            and secret.get_secret_value().strip()
            and self.alibaba_callback_url
        )


@lru_cache(maxsize=1)
def get_alibaba_settings() -> AlibabaSettings:
    return AlibabaSettings()


def sign(secret: str, path: str, params: dict[str, str]) -> str:
    text = path + "".join(f"{key}{params[key]}" for key in sorted(params))
    return hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest().upper()


# (api path, signed parameters) -> decoded JSON
Send = Callable[[str, dict[str, str]], dict[str, Any]]


def _send(path: str, params: dict[str, str]) -> dict[str, Any]:
    # Tokens and codes travel in the body, so they stay out of proxy logs.
    request = Request(f"{GATEWAY}{path}", data=urlencode(params).encode())
    try:
        with urlopen(request, timeout=45) as response:  # noqa: S310 - fixed https host
            body = response.read(_MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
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


def _raise_for_code(payload: dict[str, Any]) -> None:
    code = str(payload.get("code", "0"))
    if code == "0":
        return
    lowered = code.lower()
    if "token" in lowered or "session" in lowered:
        raise MarketplaceUnavailable("Alibaba authorization has ended; connect it again")
    if "permission" in lowered:
        raise MarketplaceUnavailable("Alibaba has not granted this app the buyer API permission")
    if "limit" in lowered:
        raise MarketplaceError("The marketplace request limit was reached")
    if "appkey" in lowered or "signature" in lowered:
        raise MarketplaceUnavailable("Alibaba rejected the app key or secret")
    safe = re.sub(r"[^A-Za-z0-9_.-]", "", code)[:60]
    raise MarketplaceError(f"The marketplace returned error {safe}")


class AlibabaAccount:
    """The app's credentials plus the one buyer token, kept in the app's database."""

    _lock = threading.Lock()

    def __init__(self, settings: AlibabaSettings, path: Path, *, send: Send = _send) -> None:
        self.settings = settings
        self.path = path
        self._send = send

    @contextmanager
    def _table(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS studio_alibaba "
                "(id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL)"
            )
            yield connection

    def _read(self) -> dict[str, Any]:
        with self._table() as connection:
            row = connection.execute("SELECT payload FROM studio_alibaba").fetchone()
        return json.loads(row[0]) if row else {}

    def _write(self, value: dict[str, Any]) -> None:
        with self._table() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO studio_alibaba (id, payload) VALUES (1, ?)",
                (json.dumps(value),),
            )

    @property
    def connected(self) -> bool:
        saved = self._read()
        # A token issued to another app key is useless after the key changes.
        return (
            self.settings.configured
            and saved.get("app_key") == self.settings.alibaba_app_key.strip()
            and bool(saved.get("access_token"))
            and (saved.get("expires_at", 0) > time.time() or self._refreshable(saved))
        )

    @staticmethod
    def _refreshable(saved: dict[str, Any]) -> bool:
        return bool(saved.get("refresh_token")) and saved.get("refresh_until", 0) > time.time()

    def call(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        secret = self.settings.alibaba_app_secret
        if not self.settings.configured or secret is None:
            raise MarketplaceUnavailable("The Alibaba app is not configured")
        signed = {
            **params,
            "app_key": self.settings.alibaba_app_key.strip(),
            "sign_method": "sha256",
            "timestamp": str(int(time.time() * 1000)),
        }
        signed["sign"] = sign(secret.get_secret_value().strip(), path, signed)
        payload = self._send(path, signed)
        _raise_for_code(payload)
        return payload

    def start(self) -> str:
        """Return the address where the buyer signs in to Alibaba and approves."""
        if not self.settings.configured:
            raise MarketplaceUnavailable("The Alibaba app is not configured")
        state = secrets.token_urlsafe(24)
        with self._lock:
            until = time.time() + _STATE_SECONDS
            self._write({**self._read(), "state": state, "state_until": until})
        query = {
            "response_type": "code",
            "redirect_uri": self.settings.alibaba_callback_url,
            "client_id": self.settings.alibaba_app_key.strip(),
            "state": state,
        }
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    def accepts(self, state: str) -> bool:
        """True once for the state this server issued, so nobody can plant their account."""
        with self._lock:
            saved = self._read()
            expected, until = saved.get("state"), saved.get("state_until", 0)
            if not expected or until < time.time():
                return False
            if not secrets.compare_digest(str(expected).encode(), state.encode()):
                return False
            self._write({k: v for k, v in saved.items() if not k.startswith("state")})
            return True

    def finish(self, code: str) -> None:
        self._save_token(self.call("/auth/token/create", {"code": code}))

    def _save_token(self, payload: dict[str, Any]) -> str:
        token = payload.get("access_token")
        if not isinstance(token, str) or not token:
            raise MarketplaceError("The marketplace did not return an access token")
        now = time.time()
        self._write(
            {
                "app_key": self.settings.alibaba_app_key.strip(),
                "access_token": token,
                "refresh_token": payload.get("refresh_token"),
                "expires_at": now + (_decimal(payload.get("expires_in")) or 0),
                "refresh_until": now + (_decimal(payload.get("refresh_expires_in")) or 0),
            }
        )
        return token

    def token(self) -> str:
        with self._lock:
            if not self.connected:
                raise MarketplaceUnavailable("Alibaba is not connected")
            saved = self._read()
            expires_at = saved.get("expires_at", 0)
            if expires_at - time.time() > _REFRESH_BEFORE_SECONDS or not self._refreshable(saved):
                return str(saved["access_token"])
            try:
                payload = self.call(
                    "/auth/token/refresh", {"refresh_token": str(saved["refresh_token"])}
                )
            except MarketplaceError:
                if expires_at > time.time():
                    return str(saved["access_token"])
                raise
            until = saved.get("refresh_until", 0)
            # Refreshing never extends the refresh token's own lifetime.
            payload.setdefault("refresh_expires_in", max(0, until - time.time()))
            return self._save_token(payload)

    def disconnect(self) -> None:
        with self._lock, self._table() as connection:
            connection.execute("DELETE FROM studio_alibaba")


def code_from_address(value: str) -> str:
    """Accept the whole address the browser landed on, or just the code."""
    value = value.strip()
    if "://" in value:
        value = (parse_qs(urlsplit(value).query).get("code") or [""])[0]
    if not re.fullmatch(r"[A-Za-z0-9_\-]{4,200}", value):
        raise ValueError("The address has no Alibaba authorization code")
    return value


def _decimal(value: object) -> float | None:
    """The API sends numbers either as numbers or as text."""
    if isinstance(value, bool):
        return None
    try:
        number = float(str(value).replace(",", ""))
    except ValueError:
        return None
    return number if 0 <= number < float("inf") else None


def _dicts(value: object) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _result(payload: dict[str, Any], code_key: str, data_key: str) -> dict[str, Any]:
    result = payload.get("result")
    result = result if isinstance(result, dict) else {}
    data = result.get(data_key)
    if str(result.get(code_key)) != "200" or not isinstance(data, dict):
        raise MarketplaceError("The marketplace returned no result")
    return data


def _prices(product: dict[str, Any]) -> tuple[float | None, float | None]:
    """Lowest price at any quantity, and the dearest variant's price for a small order."""
    small, every = [], []
    for sku in _dicts(product.get("skus")):
        if str(sku.get("status", "NORMAL")).upper() != "NORMAL":
            continue
        tiers = []
        for tier in _dicts(sku.get("ladder_price")):
            price = _decimal(tier.get("price"))
            if price is not None and str(tier.get("currency", "")).upper() == "USD":
                tiers.append((_decimal(tier.get("min_quantity")) or 0, price))
        if tiers:
            small.append(min(tiers)[1])
            every.extend(price for _, price in tiers)
    if not every and str(product.get("currency", "")).upper() == "USD":
        trade = product.get("wholesale_trade")
        price = _decimal(trade.get("price")) if isinstance(trade, dict) else None
        return price, price
    return (min(every), max(small)) if every else (None, None)


def _key_attributes(data: dict[str, Any]) -> list[tuple[str, str]]:
    pairs = []
    for group in _dicts(data.get("attributes")):
        for attribute in _dicts(group.get("attributes")):
            values = [str(item.get("value", "")) for item in _dicts(attribute.get("values"))]
            pairs.append((str(attribute.get("name", "")), ", ".join(values)))
    return pairs


class AlibabaClient(MarketplaceClient):
    """The same category-by-category fetch, fed by Alibaba.com's own API."""

    def __init__(self, account: AlibabaAccount) -> None:
        self._account = account
        self._token = account.token()
        self.lookups = 0

    def _ask(self, path: str, name: str, request: dict[str, Any]) -> dict[str, Any]:
        self.lookups += 1
        body = json.dumps(request, separators=(",", ":"), ensure_ascii=False)
        return self._account.call(path, {name: body, "access_token": self._token})

    def search(
        self, category: str, query: str, *, price_max_usd: float | None = None
    ) -> list[dict[str, Any]]:
        payload = self._ask(
            "/eco/buyer/product/search",
            "param0",
            {
                "keyword": query[:200],
                "index": 1,
                "size": 20,
                "language": "en",
                "currency": "USD",
                "shipToCountry": self._account.settings.alibaba_ship_to,
                "searchScope": "all",
            },
        )
        rows = {}
        for row in _dicts(_result(payload, "code", "data").get("products")):
            product_id = str(row.get("product_id", ""))
            shown = re.findall(r"\d+(?:\.\d+)?", str(row.get("price", "")).replace(",", ""))
            too_dear = price_max_usd and shown and min(map(float, shown)) > price_max_usd
            if product_id.isdigit() and not too_dear:
                title = _text(row.get("title"), 200) or ""
                rows.setdefault(product_id, {"id": product_id, "title": title})
        return list(rows.values())

    def detail(self, product_id: str, category: str) -> StudioProduct:
        country = self._account.settings.alibaba_ship_to
        product = _result(
            self._ask(
                "/eco/buyer/product/description",
                "query_req",
                {
                    "product_id": int(product_id),
                    "country": country,
                    "ship_to_country": country,
                    "language": "en-US",
                    "currency": "USD",
                },
            ),
            "result_code",
            "result_data",
        )
        if product.get("status") not in (None, "PRODUCT_ONLINE"):
            raise MarketplaceError("The listing is no longer online")
        if str(product.get("product_id")) != product_id:
            raise MarketplaceError("The listing and its id disagree")
        try:
            attributes = _key_attributes(
                _result(
                    self._ask(
                        "/eco/buyer/product/keyattributes",
                        "query_req",
                        {"product_id": int(product_id), "country": country},
                    ),
                    "result_code",
                    "result_data",
                )
            )
        except (MarketplaceError, MarketplaceUnavailable):
            # The product is still real; its size is left for the person to enter.
            attributes = []
        size = size_from_attributes(attributes, category)
        low, high = _prices(product)
        moq = _decimal(product.get("min_order_quantity"))
        skus = _dicts(product.get("skus"))
        images = product.get("images")
        first_image = images[0] if isinstance(images, list) and images else None
        try:
            url = alibaba_url(str(product.get("detail_url", "")))
            if alibaba_product_id(url) != product_id:
                raise ValueError("The listing link and id disagree")
            return StudioProduct(
                id=product_id,
                title=_text(product.get("title"), 400) or "",
                category=category,
                url=url,
                image_url=_image(product.get("main_image") or first_image),
                price_min_usd=low,
                price_max_usd=high,
                minimum_order=int(moq) if moq and moq >= 1 else None,
                unit=_text(skus[0].get("unit"), 60) if skus else None,
                supplier_name=_text(product.get("supplier"), 300),
                width_cm=size.width_cm if size else None,
                depth_cm=size.depth_cm if size else None,
                height_cm=size.height_cm if size else None,
                size_source=SizeSource.LISTING if size else SizeSource.UNKNOWN,
                size_text=size.raw if size else None,
                source=ProductSource.ALIBABA_API,
                retrieved_at=datetime.now(UTC).isoformat(timespec="seconds"),
            )
        except (ValueError, ValidationError) as exc:
            raise MarketplaceError("The listing is missing a usable link, id or title") from exc
