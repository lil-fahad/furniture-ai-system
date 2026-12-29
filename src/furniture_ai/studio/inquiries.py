"""Ask shops about chosen products by email, through the address each shop publishes.

Messages go out from the owner's own mailbox. A shop is written to once: later products from
the same shop wait for the person to send them. Without a mailbox the message is only
prepared, and the person sends it from their phone.
"""

from __future__ import annotations

import ipaddress
import re
import smtplib
import socket
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from functools import lru_cache
from html import unescape
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from furniture_ai.studio.contracts import Inquiry, InquiryState, StudioProduct, shop_url

_AGENT = "FurnitureStudio/1.0"
_PAGE_BYTES = 2 * 1024 * 1024
_CONTACT_PAGES = ("/policies/contact-information", "/pages/contact", "/pages/contact-us")
_EMAIL = re.compile(r"[a-z0-9][a-z0-9._%+-]{0,63}@(?:[a-z0-9-]+\.)+[a-z]{2,24}", re.IGNORECASE)
_NOT_A_SHOP_ADDRESS = re.compile(
    r"no-?reply|@(?:example|sentry|shopify|domain|email|yourdomain|wixpress)\.|\.(?:png|jpe?g|webp|svg|gif)$",
    re.IGNORECASE,
)
_COUNTRIES = {
    "SA": ("Saudi Arabia", "السعودية"), "AE": ("the United Arab Emirates", "الإمارات"),
    "KW": ("Kuwait", "الكويت"), "QA": ("Qatar", "قطر"), "BH": ("Bahrain", "البحرين"),
    "OM": ("Oman", "عُمان"),
}


class InquirySettings(BaseSettings):
    supplier_smtp_host: str = ""
    supplier_smtp_port: int = Field(default=465, ge=1, le=65535)
    supplier_smtp_user: str = ""
    supplier_smtp_password: SecretStr | None = None
    supplier_from_email: str = ""
    supplier_from_name: str = Field(default="", max_length=80, pattern=r"^[^\r\n]*$")
    supplier_daily_limit: int = Field(default=10, ge=1, le=50)

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    @property
    def sender(self) -> str:
        return (self.supplier_from_email or self.supplier_smtp_user).strip()

    @property
    def configured(self) -> bool:
        password = self.supplier_smtp_password
        return bool(
            self.supplier_smtp_host.strip()
            and _EMAIL.fullmatch(self.sender)
            and password
            and password.get_secret_value()
        )


@lru_cache(maxsize=1)
def get_inquiry_settings() -> InquirySettings:
    return InquirySettings()


def supplier_key(product: StudioProduct) -> str:
    """The shop's host name, or the seller's name where only the marketplace is known."""
    if product.supplier_url:
        return (urlsplit(product.supplier_url).hostname or "").lower().removeprefix("www.")
    return " ".join((product.supplier_name or f"product {product.id}").lower().split())


def write_message(
    products: list[tuple[StudioProduct, int]], name: str, country: str
) -> tuple[str, str]:
    """Plain facts and questions only; nothing is claimed about the buyer."""
    english, arabic = _COUNTRIES.get(country, (country, country))
    lines = []
    for product, quantity in products:
        size = f", {product.width_cm:g} x {product.depth_cm:g} cm" if product.width_cm else ""
        price = product.price_text or (
            f"{product.price_max_usd:,.2f} USD" if product.price_max_usd is not None else ""
        )
        lines.append(
            f"- {product.title}{size}\n  Quantity: {quantity}"
            + (f"\n  Listed price: {price}" if price else "")
            + f"\n  {product.url}"
        )
    body = (
        f"Hello,\n\nI am furnishing a home in {english} and I am interested in:\n\n"
        + "\n".join(lines)
        + "\n\nCould you please tell me:\n"
        "1. The current price and the minimum order quantity\n"
        "2. The exact width, depth and height in centimetres\n"
        f"3. Whether you deliver to {english}, the shipping cost and the delivery time\n"
        "4. Available colours and materials, and the warranty\n"
        "5. Whether you have a 3D model file (GLB) of the product\n"
    )
    if any((product.price_text or "").endswith("SAR") for product, _ in products):
        body += (
            f"\nالسلام عليكم، أؤثث منزلاً في {arabic} وأرغب في المنتجات المذكورة أعلاه. "
            "أرجو إفادتي بالسعر الحالي وأقل كمية، والعرض والعمق والارتفاع بالسنتيمتر، "
            "وتكلفة التوصيل ومدته، والألوان والضمان، وهل يتوفر ملف ثلاثي الأبعاد (GLB).\n"
        )
    body += f"\nThank you,\n{name}\n" if name else "\nThank you\n"
    subject = f"Question about {products[0][0].title[:80]}"
    if len(products) > 1:
        subject += f" and {len(products) - 1} more"
    return " ".join(subject.split()), body


# --- the shop's published address ---------------------------------------------


def _public_host(host: str) -> bool:
    try:
        found = {entry[4][0] for entry in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
        return bool(found) and all(ipaddress.ip_address(ip).is_global for ip in found)
    except (OSError, ValueError):
        return False


class _SameShop(HTTPRedirectHandler):
    def __init__(self, host: str) -> None:
        self._host = host.removeprefix("www.")

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        parts = urlsplit(newurl)
        host = (parts.hostname or "").removeprefix("www.")
        if parts.scheme != "https" or parts.port or host != self._host:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_page(url: str) -> str:
    host = urlsplit(url).hostname or ""
    if not _public_host(host):
        raise URLError("not a public host")
    request = Request(url, headers={"User-Agent": _AGENT, "Accept": "text/html, text/plain"})
    with build_opener(_SameShop(host)).open(request, timeout=10) as response:
        return response.read(_PAGE_BYTES).decode("utf-8", "replace")


def find_address(shop: str, *, read: Callable[[str], str] = _read_page) -> str | None:
    """The email a shop gives customers on its contact page, if its robots rules allow reading."""
    root = f"https://{urlsplit(shop_url(shop)).hostname}/"
    rules = RobotFileParser()
    try:
        rules.parse(read(urljoin(root, "robots.txt")).splitlines())
    except HTTPError as exc:
        if exc.code in {401, 403} or exc.code >= 500:
            return None
        rules.parse([])
    except (URLError, OSError, ValueError):
        return None
    host = (urlsplit(root).hostname or "").removeprefix("www.")
    for path in _CONTACT_PAGES:
        page = urljoin(root, path)
        if not rules.can_fetch(_AGENT, page):
            continue
        try:
            text = unquote(unescape(read(page)))
        except (URLError, OSError, ValueError):
            continue
        found = [e.lower() for e in _EMAIL.findall(text) if not _NOT_A_SHOP_ADDRESS.search(e)]
        if found:
            own = [address for address in found if address.endswith(f"@{host}")]
            return (own or found)[0]
    return None


# --- sending and the record of it ---------------------------------------------


def send_email(inquiry: Inquiry, settings: InquirySettings) -> None:
    if not inquiry.email or settings.supplier_smtp_password is None:
        raise ValueError("The message has no address or mailbox")
    message = EmailMessage()
    message["From"] = formataddr((settings.supplier_from_name, settings.sender))
    message["To"] = inquiry.email
    message["Subject"] = inquiry.subject
    message["Message-ID"] = make_msgid(domain=settings.sender.rsplit("@", 1)[-1])
    message.set_content(inquiry.body)
    host, port = settings.supplier_smtp_host.strip(), settings.supplier_smtp_port
    if port == 465:
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=30)
    else:
        server = smtplib.SMTP(host, port, timeout=30)
    with server:
        if port != 465:
            # Fails rather than sending the password in the clear.
            server.starttls()
        user = settings.supplier_smtp_user or settings.sender
        server.login(user, settings.supplier_smtp_password.get_secret_value())
        server.send_message(message)


class InquiryLog:
    """One row per shop, in the app's own database."""

    _lock = threading.Lock()

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS studio_inquiries "
                "(supplier TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS studio_switches (name TEXT PRIMARY KEY, value INTEGER)"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    @property
    def automatic(self) -> bool:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT value FROM studio_switches WHERE name = 'send_inquiries'"
            ).fetchone()
        return row is None or bool(row[0])

    def set_automatic(self, on: bool) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO studio_switches VALUES ('send_inquiries', ?) "
                "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                (int(on),),
            )

    def list(self) -> list[Inquiry]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT payload FROM studio_inquiries ORDER BY rowid DESC"
            ).fetchall()
        return [Inquiry.model_validate_json(row[0]) for row in rows]

    def get(self, supplier: str) -> Inquiry | None:
        return next((item for item in self.list() if item.supplier == supplier), None)

    def save(self, inquiry: Inquiry) -> Inquiry:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO studio_inquiries VALUES (?, ?) "
                "ON CONFLICT(supplier) DO UPDATE SET payload = excluded.payload",
                (inquiry.supplier, inquiry.model_dump_json()),
            )
        return inquiry

    def claim(self, supplier: str, daily_limit: int, *, automatic: bool) -> Inquiry | None:
        """Mark a message as going out, unless it already did or today's limit is reached.

        A message left "sending" by a crash may have arrived, so it is never sent again by
        itself. ``automatic`` is re-checked here so turning it off stops queued messages.
        """
        with self._lock:
            if automatic and not self.automatic:
                return None
            items = self.list()
            since = datetime.now(UTC) - timedelta(days=1)
            recent = sum(
                1 for i in items if i.sent_at and datetime.fromisoformat(i.sent_at) > since
            )
            inquiry = next((item for item in items if item.supplier == supplier), None)
            ready = {InquiryState.READY} if automatic else {InquiryState.READY, InquiryState.FAILED}
            if inquiry is None or not inquiry.email or inquiry.state not in ready:
                return None
            if recent >= daily_limit:
                return None
            now = datetime.now(UTC).isoformat(timespec="seconds")
            return self.save(
                inquiry.model_copy(update={"state": InquiryState.SENDING, "sent_at": now})
            )


def prepare(
    wanted: list[tuple[StudioProduct, int]],
    log: InquiryLog,
    name: str,
    country: str,
    *,
    find: Callable[[str], str | None] = find_address,
) -> list[Inquiry]:
    """Write one message per shop. Shops already written to are returned unchanged."""
    shops: dict[str, list[tuple[StudioProduct, int]]] = {}
    for product, quantity in wanted:
        shops.setdefault(supplier_key(product), []).append((product, quantity))
    result = []
    for key, products in shops.items():
        previous = log.get(key)
        if previous and previous.state in {InquiryState.SENT, InquiryState.SENDING}:
            result.append(previous)
            continue
        first = products[0][0]
        subject, body = write_message(products, name, country)
        email = previous.email if previous else None
        if not email and first.supplier_url:
            email = find(first.supplier_url)
        result.append(
            log.save(
                Inquiry(
                    supplier=key,
                    name=first.supplier_name or key,
                    page=first.supplier_url or first.url,
                    email=email,
                    product_ids=[product.id for product, _ in products],
                    subject=subject,
                    body=body,
                    state=InquiryState.READY if email else InquiryState.NO_ADDRESS,
                    created_at=datetime.now(UTC).isoformat(timespec="seconds"),
                )
            )
        )
    return result


def deliver(
    supplier: str,
    log: InquiryLog,
    settings: InquirySettings,
    *,
    automatic: bool,
    send: Callable[[Inquiry, InquirySettings], None] = send_email,
) -> Inquiry | None:
    inquiry = log.claim(supplier, settings.supplier_daily_limit, automatic=automatic)
    if inquiry is None:
        return None
    try:
        send(inquiry, settings)
    except (smtplib.SMTPException, OSError, ValueError):
        return log.save(
            inquiry.model_copy(update={"state": InquiryState.FAILED, "sent_at": None})
        )
    return log.save(inquiry.model_copy(update={"state": InquiryState.SENT}))
