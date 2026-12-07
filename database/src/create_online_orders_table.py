"""Create the empty online_orders table in the existing menu database.

Run from any directory:
    python create_online_orders_table.py
    python create_online_orders_table.py --db path/to/live_menu.sqlite3

The script is safe to rerun. It does not insert orders or change live_menu.
"""

from __future__ import annotations

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3


DATABASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DB = DATABASE_DIR / "tables" / "live_menu.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS online_orders (
    id                    TEXT PRIMARY KEY NOT NULL,
    customer_id           TEXT NOT NULL CHECK (length(trim(customer_id)) > 0),
    customer_mobile       TEXT NOT NULL CHECK (length(trim(customer_mobile)) > 0),
    customer_name         TEXT NOT NULL CHECK (length(trim(customer_name)) > 0),

    address_line1         TEXT NOT NULL CHECK (length(trim(address_line1)) > 0),
    address_line2         TEXT,
    landmark              TEXT,
    city                  TEXT NOT NULL CHECK (length(trim(city)) > 0),
    state                 TEXT NOT NULL CHECK (length(trim(state)) > 0),
    postal_code           TEXT NOT NULL CHECK (length(trim(postal_code)) > 0),
    delivery_instructions TEXT,

    order_items_json      TEXT NOT NULL CHECK (
        CASE WHEN json_valid(order_items_json)
             THEN json_type(order_items_json) = 'array'
                  AND json_array_length(order_items_json) > 0
             ELSE 0 END
    ),

    subtotal_paise        INTEGER NOT NULL CHECK (subtotal_paise >= 0),
    delivery_fee_paise    INTEGER NOT NULL DEFAULT 0 CHECK (delivery_fee_paise >= 0),
    tax_paise             INTEGER NOT NULL DEFAULT 0 CHECK (tax_paise >= 0),
    discount_paise        INTEGER NOT NULL DEFAULT 0 CHECK (discount_paise >= 0),
    total_paise           INTEGER NOT NULL CHECK (total_paise >= 0),

    payment_method        TEXT NOT NULL CHECK (length(trim(payment_method)) > 0),
    payment_status        TEXT NOT NULL DEFAULT 'pending' CHECK (
        payment_status IN ('pending', 'paid', 'failed', 'refunded')
    ),
    payment_reference     TEXT,
    order_status          TEXT NOT NULL DEFAULT 'placed' CHECK (
        order_status IN (
            'pending_payment', 'placed', 'confirmed', 'preparing',
            'out_for_delivery', 'delivered', 'cancelled'
        )
    ),
    cancellation_reason   TEXT,
    idempotency_key       TEXT UNIQUE,

    created_at            TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at            TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    estimated_delivery_at TEXT,
    delivered_at          TEXT,
    cancelled_at          TEXT,

    CHECK (
        total_paise = subtotal_paise + delivery_fee_paise
                      + tax_paise - discount_paise
    )
);

CREATE INDEX IF NOT EXISTS idx_online_orders_customer
    ON online_orders(customer_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_online_orders_status
    ON online_orders(order_status, created_at);
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db", type=Path, default=DEFAULT_DB,
        help=f"Existing SQLite database (default: {DEFAULT_DB})",
    )
    args = parser.parse_args()
    db_path = args.db.expanduser().resolve()
    if not db_path.is_file():
        parser.error(f"Database does not exist: {db_path}")

    with closing(sqlite3.connect(db_path)) as connection:
        existing = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'online_orders'"
        ).fetchone()
        connection.executescript(SCHEMA)
        columns = [row[1] for row in connection.execute("PRAGMA table_info(online_orders)")]

    print(f"{'Already exists' if existing else 'Created'}: online_orders")
    print(f"Database: {db_path}")
    print(f"Columns: {', '.join(columns)}")


if __name__ == "__main__":
    main()
