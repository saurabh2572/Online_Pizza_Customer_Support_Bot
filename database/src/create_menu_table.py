"""Extract menu items and add-on prices from the searchable PDF into SQLite.

Run from database/src:
    python create_menu_table.py --dry-run
    python create_menu_table.py
    python create_menu_table.py --replace  # Drop and rebuild live_menu

The importer reads menu tables on the first five pages. Combo pages are ignored.
"""

from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
from pathlib import Path
import re
import sqlite3
from uuid import NAMESPACE_URL, uuid5

import pdfplumber


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PDF = ROOT / "pdfs" / "dominos_menu_images_transcribed.pdf"
DEFAULT_DB = ROOT / "tables" / "live_menu.sqlite3"
SCHEMA = ROOT / "tables" / "001_live_menu.sql"
EXPECTED_TABLE_COUNTS = [1, 3, 5, 6, 2]
SIZES = ("Regular", "Medium", "Large")
ENTRY_COLUMNS = (
    "id", "row_type", "sku", "name", "category", "description", "diet",
    "size", "price_rupees",
)
UUID_NAMESPACE = uuid5(NAMESPACE_URL, "online-pizza-customer-support-bot/live_menu")


def row_text(row: list[str | None]) -> str:
    return " ".join(cell.strip() for cell in row if cell and cell.strip())


def table_rows(tables: list, *locations: tuple[int, int]) -> list[str]:
    return [row_text(row) for page, table in locations for row in tables[page][table][1:]]


def parse_rows(raw_rows: list[str], price_columns: int) -> list[tuple[str, str, list[str]]]:
    parsed = []
    for raw in raw_rows:
        first, *detail = raw.splitlines()
        parts = first.split()
        prices = parts[-price_columns:]
        name = " ".join(parts[:-price_columns])
        if not name or any(not re.fullmatch(r"\d+(?:\.\d+)?|MRP", value) for value in prices):
            raise ValueError(f"Could not parse menu row: {raw!r}")
        parsed.append((name, " ".join(detail), prices))
    return parsed


def rupees(value: str) -> int | float | None:
    if value == "MRP":
        return None
    amount = Decimal(value)
    if amount < 0 or amount.as_tuple().exponent < -2:
        raise ValueError(f"Invalid price: {value}")
    return int(amount) if amount == amount.to_integral_value() else float(amount)


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")


def menu_id(sku: str) -> str:
    """Give the same menu SKU the same UUID on every rebuild."""
    return str(uuid5(UUID_NAMESPACE, sku))


def diet_for(name: str, category: str) -> str:
    lowered = name.casefold()
    if category == "chicken_side":
        return "nonveg"
    if "non-veg" in lowered or "non veg" in lowered or "chicken" in lowered:
        return "nonveg"
    if category.startswith("pizza_mania") or category in {"side", "paratha_pizza"}:
        return "veg"
    if "veg" in lowered or "paneer" in lowered:
        return "veg"
    return "unknown"


def product(name: str, description: str, category: str, price: str,
            size: str | None = None, diet_override: str | None = None) -> dict:
    if price == "MRP":
        description = f"{description} Price shown as MRP in the PDF; numeric amount unavailable.".strip()
    diet = diet_override or diet_for(name, category)
    if category == "pizza" and diet not in {"veg", "nonveg"}:
        raise ValueError(f"Pizza diet must be specified: {name}")
    sku = slug(f"{category}-{diet}-{name}-{size or 'one-size'}" if category == "pizza"
               else f"{category}-{name}-{size or 'one-size'}")
    return dict(
        row_type="product",
        id=menu_id(sku), sku=sku,
        name=name, category=category, description=description or None,
        diet=diet, size=size,
        price_rupees=rupees(price),
    )


def addon(name: str, category: str, price: str, size: str,
          description: str) -> dict:
    sku = slug(f"addon-{category}-{name}-{size}")
    return dict(
        row_type="addon",
        id=menu_id(sku), sku=sku,
        name=name, category=category, description=description,
        diet="unknown", size=size,
        price_rupees=rupees(price),
    )


def load_pdf(pdf_path: Path) -> list[dict]:
    with pdfplumber.open(pdf_path) as pdf:
        if len(pdf.pages) < 5:
            raise ValueError(f"Expected at least five searchable menu pages, found {len(pdf.pages)}")
        tables = [page.extract_tables() for page in pdf.pages[:5]]
    actual = [len(page) for page in tables]
    if actual != EXPECTED_TABLE_COUNTS:
        raise ValueError(f"PDF table layout changed: expected {EXPECTED_TABLE_COUNTS}, found {actual}")

    veg = parse_rows(table_rows(tables, (0, 0), (1, 0)), 3)
    nonveg = parse_rows(table_rows(tables, (1, 1)), 3)
    paratha = parse_rows(table_rows(tables, (1, 2), (2, 0)), 1)
    mania = parse_rows(table_rows(tables, (2, 1)), 1)
    crusts = parse_rows(table_rows(tables, (2, 2)), 2)
    toppings = parse_rows(table_rows(tables, (2, 3)), 3)
    desserts = parse_rows(table_rows(tables, (2, 4), (3, 0)), 1)
    sides = parse_rows(table_rows(tables, (3, 1)), 1)
    parcels = parse_rows(table_rows(tables, (3, 2)), 1)
    tacos = parse_rows(table_rows(tables, (3, 3)), 1)
    burgers = parse_rows(table_rows(tables, (3, 4)), 1)
    chicken = parse_rows(table_rows(tables, (3, 5)), 1)
    pastas = parse_rows(table_rows(tables, (4, 0)), 1)
    beverages = parse_rows(table_rows(tables, (4, 1)), 1)

    counts = tuple(map(len, (veg, nonveg, paratha, mania, crusts, toppings,
                             desserts, sides, parcels, tacos, burgers, chicken,
                             pastas, beverages)))
    expected = (19, 15, 3, 10, 3, 3, 4, 6, 2, 3, 3, 3, 6, 5)
    if counts != expected:
        raise ValueError(f"Menu row counts changed: expected {expected}, found {counts}")

    entries: list[dict] = []
    for diet, rows in (("veg", veg), ("nonveg", nonveg)):
        for name, description, prices in rows:
            for size, price in zip(SIZES, prices):
                entries.append(product(name, description, "pizza", price, size,
                                       diet_override=diet))
    for name, description, prices in paratha:
        entries.append(product(name, description, "paratha_pizza", prices[0], "Regular"))
    for name, description, prices in mania:
        category = "pizza_mania_loaded" if name in {"Veg Loaded", "Non-Veg Loaded"} else "pizza_mania"
        entries.append(product(name, description, category, prices[0], "Regular"))
    for name, _, prices in crusts:
        for size, price in zip(SIZES[:2], prices):
            entries.append(addon(name, "crust_upgrade", price, size,
                                 "Add-on price for a pizza crust upgrade."))
    for name, _, prices in toppings:
        for size, price in zip(SIZES, prices):
            entries.append(addon(name, "topping", price, size,
                                 "Add-on price for an extra pizza topping."))
    entries.append(addon("Fresh Pan upgrade for Loaded Pizza Mania", "crust_upgrade",
                         "30", "Regular", "Applies to Veg Loaded and Non-Veg Loaded Pizza Mania in the supplied PDF."))

    for category, rows, prefix in (
        ("dessert", desserts, ""), ("side", sides, ""),
        ("parcel", parcels, "Zingy Parcel - "),
        ("taco", tacos, "Taco Mexicana - "),
        ("burger_pizza", burgers, "Burger Pizza - "),
        ("chicken_side", chicken, ""), ("pasta", pastas, ""),
        ("beverage", beverages, ""),
    ):
        for name, description, prices in rows:
            entries.append(product(prefix + name, description, category, prices[0]))

    skus = [entry["sku"] for entry in entries]
    duplicates = [sku for sku, count in Counter(skus).items() if count > 1]
    if duplicates:
        raise ValueError(f"Duplicate generated SKUs: {duplicates}")
    return entries


def write_database(db_path: Path, entries: list[dict], replace: bool) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    try:
        exists = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_menu'"
        ).fetchone() is not None
        if exists and not replace:
            raise RuntimeError("live_menu already exists; use --replace to drop and rebuild it")
        con.executescript(
            "BEGIN IMMEDIATE;\n"
            + ("DROP TABLE IF EXISTS live_menu;\n" if replace else "")
            + SCHEMA.read_text(encoding="utf-8")
        )
        placeholders = ", ".join("?" for _ in ENTRY_COLUMNS)
        sql = f"INSERT INTO live_menu ({', '.join(ENTRY_COLUMNS)}) VALUES ({placeholders})"
        con.executemany(sql, [tuple(entry[column] for column in ENTRY_COLUMNS)
                              for entry in entries])
        if con.execute("SELECT COUNT(*) FROM live_menu").fetchone()[0] != len(entries):
            raise RuntimeError("Imported row count does not match parsed row count")
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF,
                        help=f"Searchable PDF (default: {DEFAULT_PDF})")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB,
                        help=f"SQLite database (default: {DEFAULT_DB})")
    parser.add_argument("--dry-run", action="store_true", help="Parse without changing the database")
    parser.add_argument("--replace", action="store_true", help="Drop and rebuild the live_menu table")
    args = parser.parse_args()
    if not args.pdf.is_file():
        parser.error(f"PDF not found: {args.pdf}")
    entries = load_pdf(args.pdf)
    counts = Counter(entry["row_type"] for entry in entries)
    print(f"Parsed {counts['product']} products and {counts['addon']} add-ons; combos excluded")
    if args.dry_run:
        return
    write_database(args.db, entries, args.replace)
    print(f"Created {len(entries)} rows in live_menu at {args.db}")


if __name__ == "__main__":
    main()
