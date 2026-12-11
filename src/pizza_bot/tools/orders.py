"""Read order history for the authenticated customer."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from langchain.tools import ToolRuntime, tool

from ..agent.schemas import CustomerContext
from .menu import DEFAULT_DB


def get_past_orders_from_db(
    customer_id: str, db_path: Path = DEFAULT_DB
) -> dict:
    """Return placed orders and their saved item snapshots, newest first."""
    if not customer_id or not customer_id.strip():
        return {"orders": [], "count": 0, "error": "Customer identity is required."}
    if not db_path.is_file():
        return {"orders": [], "count": 0, "error": "Ordering database is unavailable."}

    try:
        with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """SELECT id, order_items_json, subtotal_paise, delivery_fee_paise,
                          tax_paise, discount_paise, total_paise,
                          payment_status, order_status, created_at, updated_at,
                          estimated_delivery_at, delivered_at, cancelled_at
                   FROM online_orders
                   WHERE customer_id = ? AND order_status <> 'pending_payment'
                   ORDER BY created_at DESC, rowid DESC""",
                (customer_id,),
            ).fetchall()
            orders = []
            for row in rows:
                orders.append({
                    "order_id": row["id"],
                    "items": json.loads(row["order_items_json"]),
                    "subtotal_paise": row["subtotal_paise"],
                    "delivery_fee_paise": row["delivery_fee_paise"],
                    "tax_paise": row["tax_paise"],
                    "discount_paise": row["discount_paise"],
                    "total_paise": row["total_paise"],
                    "payment_status": row["payment_status"],
                    "order_status": row["order_status"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "estimated_delivery_at": row["estimated_delivery_at"],
                    "delivered_at": row["delivered_at"],
                    "cancelled_at": row["cancelled_at"],
                })
            return {"orders": orders, "count": len(orders)}
    except (sqlite3.Error, ValueError, TypeError) as exc:
        return {"orders": [], "count": 0, "error": f"Could not read past orders: {exc}"}


def track_order_from_db(
    context: CustomerContext, order_id: str, db_path: Path = DEFAULT_DB
) -> dict:
    """Read the latest saved status of the authenticated customer's order."""
    if not order_id or not order_id.strip():
        return {"found": False, "message": "Order ID is required."}
    if not db_path.is_file():
        return {"found": False, "message": "Ordering database is unavailable."}
    try:
        with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                """SELECT id, order_status, payment_status, estimated_delivery_at,
                          delivered_at, cancelled_at, updated_at
                   FROM online_orders WHERE id = ? AND customer_id = ?
                     AND order_status <> 'pending_payment'""",
                (order_id, context.customer_id),
            ).fetchone()
            if row is None:
                return {"found": False, "message": "Order not found for this customer."}
            return {"found": True, "order_id": row["id"],
                    "order_status": row["order_status"],
                    "payment_status": row["payment_status"],
                    "estimated_delivery_at": row["estimated_delivery_at"],
                    "delivered_at": row["delivered_at"],
                    "cancelled_at": row["cancelled_at"],
                    "updated_at": row["updated_at"]}
    except sqlite3.Error as exc:
        return {"found": False, "message": f"Could not track order: {exc}"}


@tool
def track_order(order_id: str, runtime: ToolRuntime[CustomerContext]) -> dict:
    """Get the authenticated customer's saved order status and delivery ETA."""
    return track_order_from_db(runtime.context, order_id)


@tool
def get_past_orders(runtime: ToolRuntime[CustomerContext]) -> dict:
    """Get the authenticated customer's placed orders and saved items."""
    return get_past_orders_from_db(runtime.context.customer_id)
