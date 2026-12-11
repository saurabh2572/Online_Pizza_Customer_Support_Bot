"""Create the empty customer_feedback table in the existing SQLite database.

Run from any directory:
    python create_customer_feedback_table.py
    python create_customer_feedback_table.py --db path/to/live_menu.sqlite3

Feedback can contain a 1-5 rating, free text, or both. An order ID is optional.
Run create_customers_table.py and create_online_orders_table.py first.
"""

from __future__ import annotations

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3


DATABASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DB = DATABASE_DIR / "tables" / "live_menu.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS customer_feedback (
    id            TEXT PRIMARY KEY NOT NULL CHECK (
        length(id) = 36 AND
        substr(id, 9, 1) = '-' AND substr(id, 14, 1) = '-' AND
        substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-'
    ),
    customer_id   TEXT NOT NULL REFERENCES customers(id),
    order_id      TEXT REFERENCES online_orders(id),
    rating        INTEGER CHECK (
        rating IS NULL OR (typeof(rating) = 'integer' AND rating BETWEEN 1 AND 5)
    ),
    feedback_text TEXT CHECK (
        feedback_text IS NULL OR
        (length(trim(feedback_text)) > 0 AND length(feedback_text) <= 2000)
    ),
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (rating IS NOT NULL OR feedback_text IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_customer_feedback_customer
    ON customer_feedback(customer_id, created_at DESC);

CREATE UNIQUE INDEX IF NOT EXISTS idx_customer_feedback_order
    ON customer_feedback(customer_id, order_id)
    WHERE order_id IS NOT NULL;
"""

EXPECTED_COLUMNS = (
    "id", "customer_id", "order_id", "rating", "feedback_text",
    "created_at", "updated_at",
)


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
        connection.execute("PRAGMA foreign_keys = ON")
        existing_tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        missing_tables = {"customers", "online_orders"} - existing_tables
        if missing_tables:
            parser.error(f"Create these tables first: {', '.join(sorted(missing_tables))}")

        existed = "customer_feedback" in existing_tables
        connection.executescript(SCHEMA)
        columns = tuple(
            row[1] for row in connection.execute("PRAGMA table_info(customer_feedback)")
        )
        if columns != EXPECTED_COLUMNS:
            raise RuntimeError(
                "Existing customer_feedback table has different columns; "
                "this script will not replace it."
            )

    print(f"{'Already exists' if existed else 'Created'}: customer_feedback")
    print(f"Database: {db_path}")
    print(f"Columns: {', '.join(columns)}")


if __name__ == "__main__":
    main()
