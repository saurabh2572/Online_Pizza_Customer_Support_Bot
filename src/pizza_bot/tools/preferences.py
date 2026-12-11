"""Read and save customer preferences in the customers table."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from typing import Literal

from langchain.tools import ToolRuntime, tool

from ..agent.schemas import CustomerContext
from .menu import DEFAULT_DB


PreferenceKey = Literal["diet", "spice_level", "favorite_pizza", "crust", "allergy_note"]
PREFERENCE_KEYS = {"diet", "spice_level", "favorite_pizza", "crust", "allergy_note"}
DIET_VALUES = {
    "veg": "veg",
    "vegetarian": "veg",
    "nonveg": "nonveg",
    "non-veg": "nonveg",
    "non vegetarian": "nonveg",
    "non-vegetarian": "nonveg",
    "no_preference": "no_preference",
    "no preference": "no_preference",
}


def get_preferences_from_db(
    context: CustomerContext, db_path: Path = DEFAULT_DB
) -> dict:
    """Read the authenticated customer's saved preference profile."""
    if not db_path.is_file():
        return {"error": "Customer database is unavailable."}
    try:
        with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                """SELECT preferences_json, diet_type FROM customers
                   WHERE id = ? AND mobile_e164 = ?""",
                (context.customer_id, context.mobile_e164),
            ).fetchone()
            if row is None:
                return {"error": "Authenticated customer record was not found."}
            profile = json.loads(row["preferences_json"])
            if "diet" in profile or row["diet_type"] != "no_preference":
                profile["diet"] = row["diet_type"]
            return profile
    except (sqlite3.Error, ValueError, TypeError) as exc:
        return {"error": f"Could not read preferences: {exc}"}


def remember_preference_in_db(
    context: CustomerContext,
    key: PreferenceKey,
    value: str,
    db_path: Path = DEFAULT_DB,
) -> dict:
    """Save one preference and synchronize the dedicated diet_type column."""
    if key not in PREFERENCE_KEYS:
        return {"saved": False, "message": "Unsupported preference key."}
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        return {"saved": False, "message": "Preference must be 1 to 200 characters."}
    value = value.strip()
    if key == "diet":
        diet = DIET_VALUES.get(value.casefold())
        if diet is None:
            return {"saved": False, "message": "Diet must be veg, nonveg, or no_preference."}
        value = diet
    if not db_path.is_file():
        return {"saved": False, "message": "Customer database is unavailable."}

    try:
        with closing(sqlite3.connect(db_path, timeout=10)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT preferences_json FROM customers
                   WHERE id = ? AND mobile_e164 = ?""",
                (context.customer_id, context.mobile_e164),
            ).fetchone()
            if row is None:
                return {"saved": False, "message": "Authenticated customer record was not found."}
            profile = json.loads(row["preferences_json"])
            profile[key] = value
            if key == "diet":
                connection.execute(
                    """UPDATE customers SET preferences_json = ?, diet_type = ?,
                       updated_at = CURRENT_TIMESTAMP WHERE id = ? AND mobile_e164 = ?""",
                    (json.dumps(profile), value, context.customer_id, context.mobile_e164),
                )
            else:
                connection.execute(
                    """UPDATE customers SET preferences_json = ?,
                       updated_at = CURRENT_TIMESTAMP WHERE id = ? AND mobile_e164 = ?""",
                    (json.dumps(profile), context.customer_id, context.mobile_e164),
                )
            connection.commit()
            return {"saved": True, "preferences": profile}
    except (sqlite3.Error, ValueError, TypeError) as exc:
        return {"saved": False, "message": f"Could not save preference: {exc}"}


@tool
def get_preferences(runtime: ToolRuntime[CustomerContext]) -> dict:
    """Read preferences saved in the authenticated customer's database record."""
    return get_preferences_from_db(runtime.context)


@tool
def remember_preference(
    key: PreferenceKey,
    value: str,
    runtime: ToolRuntime[CustomerContext],
) -> dict:
    """Save an explicitly requested pizza preference across conversations."""
    return remember_preference_in_db(runtime.context, key, value)
