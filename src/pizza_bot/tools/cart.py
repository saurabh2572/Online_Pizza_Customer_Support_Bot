"""Persist a customer's cart as a pending-payment order draft."""

from __future__ import annotations

from contextlib import closing
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4

from langchain.tools import ToolRuntime, tool
from pydantic import Field

from ..agent.schemas import CustomerContext
from .menu import DEFAULT_DB


def get_cart_from_db(customer_id: str, db_path: Path = DEFAULT_DB) -> dict:
    """Read only this customer's editable order draft."""
    if not db_path.is_file():
        return {"found": False, "message": "Ordering database is unavailable."}
    try:
        with closing(sqlite3.connect(db_path)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """SELECT id, order_items_json, subtotal_paise, total_paise
                   FROM online_orders WHERE customer_id = ?
                     AND order_status = 'pending_payment' AND payment_status = 'pending'
                     AND payment_reference IS NULL AND idempotency_key IS NULL
                     AND payment_method = 'unselected'
                   ORDER BY created_at DESC, rowid DESC""",
                (customer_id,),
            ).fetchall()
            if len(rows) > 1:
                return {"found": False, "message": "Multiple cart drafts exist."}
            if not rows:
                return {"found": True, "order_id": None, "items": [],
                        "subtotal_paise": 0, "total_paise": 0}
            row = rows[0]
            return {"found": True, "order_id": row["id"],
                    "items": json.loads(row["order_items_json"]),
                    "subtotal_paise": row["subtotal_paise"],
                    "total_paise": row["total_paise"]}
    except (sqlite3.Error, ValueError) as exc:
        return {"found": False, "message": f"Could not read cart: {exc}"}


@tool
def get_cart(runtime: ToolRuntime[CustomerContext]) -> dict:
    """Read the authenticated customer's current cart draft and saved total."""
    return get_cart_from_db(runtime.context.customer_id)


def update_cart_in_db(
    context: CustomerContext, item_id: str, quantity: int, db_path: Path = DEFAULT_DB,
    customer_name: str = "",
) -> dict:
    """Set an item's quantity in the customer's single pending-payment draft.

    A draft is never a placed order. All prices and item names come from live_menu.
    The transaction serializes edits so simultaneous updates cannot lose items.
    """
    if not isinstance(quantity, int) or isinstance(quantity, bool) or not 0 <= quantity <= 20:
        return {"updated": False, "message": "Quantity must be an integer from 0 to 20."}
    if not item_id or not item_id.strip():
        return {"updated": False, "message": "A live-menu item ID is required."}
    if not db_path.is_file():
        return {"updated": False, "message": "Ordering database is unavailable."}

    try:
        with closing(sqlite3.connect(db_path, timeout=10)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN IMMEDIATE")
            customer = connection.execute(
                "SELECT customer_name, mobile_e164 FROM customers WHERE id = ?",
                (context.customer_id,),
            ).fetchone()
            if customer is not None and customer["mobile_e164"] != context.mobile_e164:
                return {"updated": False, "message": "Customer ID and mobile number do not match."}
            supplied_name = (context.customer_name or customer_name or "").strip()
            name = ((customer["customer_name"] or "").strip() or supplied_name) if customer else supplied_name
            address = context.delivery_address
            if not name or address is None or not all(
                (getattr(address, key, None) or "").strip()
                for key in ("line1", "city", "state", "postal_code")
            ):
                return {
                    "updated": False,
                    "message": "Customer name and complete delivery address are required. "
                               "Provide your name and configure the delivery address before adding to cart.",
                }
            if len(name) > 200:
                return {"updated": False, "message": "Customer name must be at most 200 characters."}
            if customer is None:
                try:
                    if str(UUID(context.customer_id)) != context.customer_id:
                        raise ValueError
                except (ValueError, TypeError, AttributeError):
                    return {"updated": False, "message": "Customer ID must be a UUID."}
                other_customer = connection.execute(
                    "SELECT 1 FROM customers WHERE mobile_e164 = ?", (context.mobile_e164,)
                ).fetchone()
                if other_customer:
                    return {"updated": False, "message": "Mobile number belongs to another customer ID."}

            menu_item = connection.execute(
                "SELECT id, name, size, price_rupees FROM live_menu WHERE id = ?",
                (item_id,),
            ).fetchone()
            if menu_item is None or menu_item["price_rupees"] is None:
                return {"updated": False, "message": "Item is not available on the live menu."}

            drafts = connection.execute(
                """SELECT id, order_items_json FROM online_orders
                   WHERE customer_id = ? AND order_status = 'pending_payment'
                     AND payment_status = 'pending' AND payment_reference IS NULL
                     AND idempotency_key IS NULL AND payment_method = 'unselected'
                   ORDER BY created_at DESC, rowid DESC""",
                (context.customer_id,),
            ).fetchall()
            if len(drafts) > 1:
                return {"updated": False, "message": "Multiple cart drafts exist; resolve them before editing."}
            draft = drafts[0] if drafts else None
            items_by_id = {
                item["item_id"]: item["quantity"]
                for item in json.loads(draft["order_items_json"])
            } if draft else {}
            if quantity:
                items_by_id[item_id] = quantity
            else:
                items_by_id.pop(item_id, None)

            if not items_by_id:
                if draft:
                    connection.execute("DELETE FROM online_orders WHERE id = ?", (draft["id"],))
                connection.commit()
                return {"updated": True, "order_id": None, "items": [], "subtotal_paise": 0,
                        "total_paise": 0, "order_status": None}

            placeholders = ",".join("?" for _ in items_by_id)
            menu_rows = connection.execute(
                f"SELECT id, name, size, price_rupees FROM live_menu WHERE id IN ({placeholders})",
                tuple(items_by_id),
            ).fetchall()
            if len(menu_rows) != len(items_by_id) or any(row["price_rupees"] is None for row in menu_rows):
                return {"updated": False, "message": "A cart item is no longer available."}

            items = []
            subtotal = 0
            for row in menu_rows:
                try:
                    price = (Decimal(str(row["price_rupees"])) * 100).quantize(
                        Decimal("1"), rounding=ROUND_HALF_UP
                    )
                except InvalidOperation:
                    return {"updated": False, "message": "A menu price is invalid."}
                if not price.is_finite() or price < 0:
                    return {"updated": False, "message": "A menu price is invalid."}
                unit_paise = int(price)
                count = items_by_id[row["id"]]
                if not isinstance(count, int) or not 1 <= count <= 20:
                    return {"updated": False, "message": "A saved cart quantity is invalid."}
                items.append({"item_id": row["id"], "name": row["name"], "size": row["size"],
                              "quantity": count, "unit_price_paise": unit_paise,
                              "line_total_paise": unit_paise * count})
                subtotal += unit_paise * count
            items.sort(key=lambda item: item["item_id"])
            if customer is None:
                connection.execute(
                    """INSERT INTO customers
                       (id, mobile_e164, customer_name, city, state, postal_code)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (context.customer_id, context.mobile_e164, name,
                     address.city, address.state, address.postal_code),
                )
            elif not (customer["customer_name"] or "").strip():
                connection.execute(
                    """UPDATE customers SET customer_name = ?, updated_at = CURRENT_TIMESTAMP
                       WHERE id = ? AND mobile_e164 = ?""",
                    (name, context.customer_id, context.mobile_e164),
                )
            order_id = draft["id"] if draft else str(uuid4())
            values = (
                context.mobile_e164, name, address.line1, address.line2, address.landmark,
                address.city, address.state, address.postal_code,
                json.dumps(items, separators=(",", ":")), subtotal, subtotal,
            )
            if draft:
                connection.execute(
                    """UPDATE online_orders SET customer_mobile=?, customer_name=?, address_line1=?,
                       address_line2=?, landmark=?, city=?, state=?, postal_code=?,
                       order_items_json=?, subtotal_paise=?, total_paise=?, updated_at=CURRENT_TIMESTAMP
                       WHERE id=? AND customer_id=?""",
                    (*values, order_id, context.customer_id),
                )
            else:
                connection.execute(
                    """INSERT INTO online_orders (
                       id, customer_id, customer_mobile, customer_name, address_line1,
                       address_line2, landmark, city, state, postal_code, order_items_json,
                       subtotal_paise, total_paise, payment_method, order_status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unselected', 'pending_payment')""",
                    (order_id, context.customer_id, *values),
                )
            connection.commit()
            return {"updated": True, "order_id": order_id, "items": items,
                    "subtotal_paise": subtotal, "total_paise": subtotal,
                    "order_status": "pending_payment"}
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            raise
        return {"updated": False, "message": f"Could not update cart: {exc}"}
    except (sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        return {"updated": False, "message": f"Could not update cart: {exc}"}


@tool
def update_cart(
    item_id: str,
    quantity: int = Field(ge=0, le=20),
    customer_name: str = "",
    runtime: ToolRuntime[CustomerContext] = None,
) -> dict:
    """Set a live-menu item's quantity; supply the customer's name on a first order."""
    result = update_cart_in_db(runtime.context, item_id, quantity, customer_name=customer_name)
    if result["updated"] and runtime.store is not None:
        runtime.store.put(("customer_cart", runtime.context.customer_id), "current", result)
    return result
