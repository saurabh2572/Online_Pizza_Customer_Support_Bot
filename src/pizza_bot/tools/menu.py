"""LangChain tools for reading the SQLite reference menu."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3

from langchain.tools import tool


DEFAULT_DB = Path(__file__).resolve().parents[3] / "database" / "tables" / "live_menu.sqlite3"

CATEGORY_LABELS = {
    "pizza": "Pizzas",
    "paratha_pizza": "Paratha Pizza",
    "pizza_mania": "Pizza Mania",
    "side": "Sides",
    "beverage": "Beverages",
    "burger_pizza": "Burger Pizza",
    "pasta": "Pasta",
}


def list_reference_categories(db_path: Path = DEFAULT_DB) -> list[dict[str, str]]:
    """Read actual category values; do not infer them from PDF headings."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Menu database not found: {db_path}")

    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            """SELECT DISTINCT category
               FROM live_menu
               WHERE category IS NOT NULL AND trim(category) <> ''
               ORDER BY category COLLATE NOCASE"""
        ).fetchall()

    return [
        {
            "category": category,
            "name": CATEGORY_LABELS.get(category, category.replace("_", " ").title()),
        }
        for (category,) in rows
    ]


@tool
def get_reference_menu() -> dict:
    """List distinct menu categories from the live_menu SQLite table.

    Use this when a customer asks which kinds of menu items are available.
    The result includes database category keys and readable category names.
    """
    categories = list_reference_categories()
    return {"categories": categories, "count": len(categories)}


def _category_key(query: str, categories: list[dict[str, str]]) -> str | None:
    """Resolve a category key or its customer-facing label."""
    normalized_query = " ".join(query.replace("_", " ").casefold().split())
    for category in categories:
        names = (category["category"], category["name"])
        if any(
            normalized_query == " ".join(name.replace("_", " ").casefold().split())
            for name in names
        ):
            return category["category"]
    return None


def search_menu_items(query: str, db_path: Path = DEFAULT_DB) -> dict:
    """Find every row in a selected category or search item names/descriptions."""
    query = query.strip()
    if not query:
        return {"query": query, "category": None, "items": [], "count": 0,
                "error": "Enter a menu category or item name."}

    categories = list_reference_categories(db_path)
    category_key = _category_key(query, categories)
    select = """SELECT id, name, category, row_type, size, price_rupees
                FROM live_menu"""
    if category_key is not None:
        sql = select + " WHERE category = ?"
        parameters = (category_key,)
    else:
        sql = select + """ WHERE instr(lower(name), lower(?)) > 0
                          OR instr(lower(coalesce(description, '')), lower(?)) > 0"""
        parameters = (query, query)
    sql += """ ORDER BY name COLLATE NOCASE,
                       CASE size WHEN 'Regular' THEN 1
                                 WHEN 'Medium' THEN 2
                                 WHEN 'Large' THEN 3 ELSE 4 END,
                       category COLLATE NOCASE"""

    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(sql, parameters).fetchall()

    items = []
    for row in rows:
        item = {
            "id": row["id"],
            "name": row["name"],
            "category": row["category"],
            "price_rupees": row["price_rupees"],
        }
        if row["row_type"] == "addon":
            item["row_type"] = "addon"
            if row["size"] is not None:
                item["applies_to_pizza_size"] = row["size"]
        elif row["size"] is not None and (
            "pizza" in row["category"] or row["category"] == "pizza_mania"
        ):
            item["size"] = row["size"]
        items.append(item)

    return {"query": query, "category": category_key, "items": items,
            "count": len(items)}


@tool
def search_reference_menu(query: str) -> dict:
    """Show items and rupee prices in a menu category, or search by item/ingredient.

    Use a category key or name returned by get_reference_menu, such as
    'pizza' or 'Pizzas', to list all items in that category. Pizza items
    include their sizes; add-ons include the pizza size they apply to.
    """
    return search_menu_items(query)
