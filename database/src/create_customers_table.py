"""Create the empty customers table in the existing menu database.

Run from any directory:
    python create_customers_table.py
    python create_customers_table.py --db path/to/live_menu.sqlite3

This script does not insert customers or change existing menu and order rows.
Past orders are retrieved from online_orders by customer_id.
"""

from __future__ import annotations

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3


DATABASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DB = DATABASE_DIR / "tables" / "live_menu.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id                 TEXT PRIMARY KEY NOT NULL CHECK (
        length(id) = 36 AND
        substr(id, 9, 1) = '-' AND substr(id, 14, 1) = '-' AND
        substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-'
    ),
    mobile_e164        TEXT NOT NULL UNIQUE CHECK (
        substr(mobile_e164, 1, 1) = '+' AND
        length(mobile_e164) BETWEEN 8 AND 16 AND
        substr(mobile_e164, 2, 1) BETWEEN '1' AND '9' AND
        substr(mobile_e164, 2) NOT GLOB '*[^0-9]*'
    ),
    customer_name      TEXT,
    age_group          TEXT,
    gender             TEXT,
    city               TEXT,
    state              TEXT,
    postal_code        TEXT,
    diet_type          TEXT NOT NULL DEFAULT 'no_preference' CHECK (
        diet_type IN ('veg', 'nonveg', 'no_preference')
    ),
    preferences_json   TEXT NOT NULL DEFAULT '{}' CHECK (
        CASE WHEN json_valid(preferences_json)
             THEN json_type(preferences_json) = 'object'
             ELSE 0 END
    ),
    account_status     TEXT NOT NULL DEFAULT 'pending' CHECK (
        account_status IN ('pending', 'active', 'blocked')
    ),
    last_login_at      TEXT,
    created_at         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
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
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'customers'"
        ).fetchone()
        connection.executescript(SCHEMA)
        columns = [row[1] for row in connection.execute("PRAGMA table_info(customers)")]

    print(f"{'Already exists' if existing else 'Created'}: customers")
    print(f"Database: {db_path}")
    print(f"Columns: {', '.join(columns)}")


if __name__ == "__main__":
    main()
