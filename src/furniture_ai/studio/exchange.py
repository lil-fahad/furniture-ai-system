"""Dollar value of prices in currencies without a fixed dollar rate."""

from __future__ import annotations

import csv
import io
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

# Daily Federal Reserve rates (H.10), published without a key. True: dollars per unit.
_SERIES = {
    "EUR": ("DEXUSEU", True), "GBP": ("DEXUSUK", True), "AUD": ("DEXUSAL", True),
    "CAD": ("DEXCAUS", False), "INR": ("DEXINUS", False), "CHF": ("DEXSZUS", False),
}
_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
_KEPT_SECONDS = 12 * 3600
_RETRY_SECONDS = 600
_OLDEST_DAYS = 30


def _download() -> str:
    start = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 21 * 86400))
    # The start date applies series by series; one date alone returns the rest since 1971.
    query = urlencode({
        "id": ",".join(name for name, _ in _SERIES.values()),
        "cosd": ",".join([start] * len(_SERIES)),
    })
    with urlopen(f"{_URL}?{query}", timeout=8) as response:  # noqa: S310 - fixed https host
        return bytes(response.read(200_000)).decode("utf-8")


def read_rates(text: str, *, today: date | None = None) -> dict[str, float]:
    """The latest published dollars per unit of each currency, never an old one."""
    rates = {}
    oldest = ((today or datetime.now(UTC).date()) - timedelta(days=_OLDEST_DAYS)).isoformat()
    rows = [
        row for row in csv.DictReader(io.StringIO(text))
        if str(row.get("observation_date") or "") >= oldest
    ]
    for currency, (name, in_dollars) in _SERIES.items():
        for row in reversed(rows):
            try:
                value = float(row.get(name) or "")
            except ValueError:
                continue  # Holidays are published empty.
            if value > 0:
                rates[currency] = value if in_dollars else 1 / value
                break
    return rates


class ExchangeRates:
    def __init__(self, download: Callable[[], str] = _download) -> None:
        self._download = download
        self._lock = threading.Lock()
        self._rates: dict[str, float] = {}
        self._next = -1.0

    def dollars(self, amount: float, currency: str) -> float | None:
        if currency not in _SERIES:
            return None
        with self._lock:
            if time.monotonic() >= self._next:
                try:
                    fresh = read_rates(self._download())
                    kept = _KEPT_SECONDS if len(fresh) == len(_SERIES) else _RETRY_SECONDS
                    self._rates = fresh
                    self._next = time.monotonic() + kept
                except (URLError, TimeoutError, OSError, ValueError, csv.Error):
                    self._next = time.monotonic() + _RETRY_SECONDS
            rate = self._rates.get(currency)
        return round(amount * rate, 2) if rate else None


rates = ExchangeRates()
