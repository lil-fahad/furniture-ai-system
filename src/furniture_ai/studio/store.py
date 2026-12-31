from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from furniture_ai.studio.contracts import StudioProduct


class ProductStore:
    """Saved real listings, in the same SQLite file as bookings."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS studio_products "
                "(id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    def save(self, product: StudioProduct) -> StudioProduct:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO studio_products (id, payload) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload = excluded.payload",
                (product.id, product.model_dump_json()),
            )
        return product

    def get(self, product_id: str) -> StudioProduct | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT payload FROM studio_products WHERE id = ?", (product_id,)
            ).fetchone()
        return StudioProduct.model_validate_json(row[0]) if row else None

    def list(self) -> list[StudioProduct]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT payload FROM studio_products ORDER BY rowid"
            ).fetchall()
        return [StudioProduct.model_validate_json(row[0]) for row in rows]

    def delete(self, product_id: str) -> bool:
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                "DELETE FROM studio_products WHERE id = ?", (product_id,)
            )
            return cursor.rowcount > 0
