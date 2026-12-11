"""Local checkout simulator for development; no money is collected."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
from uuid import uuid4

from langchain.tools import ToolRuntime, tool

from ..agent.schemas import CustomerContext
from ..agent.payment_card import valid_card_number
from .menu import DEFAULT_DB


def complete_dummy_payment(order_id: str, amount_paise: int, card_number: str) -> dict:
    """Simulate a successful payment without contacting a payment provider."""
    if not valid_card_number(card_number):
        return {"success": False, "amount_paise": amount_paise}
    return {
        "success": True,
        "payment_method": "dummy",
        "payment_reference": f"dummy-{uuid4()}",
        "amount_paise": amount_paise,
        "order_id": order_id,
    }


def create_checkout_in_db(context: CustomerContext, db_path: Path = DEFAULT_DB) -> dict:
    """Complete the authenticated customer's single pending cart draft atomically."""
    if context.delivery_address is None:
        return {"checkout_created": False, "message": "Delivery address is required."}
    if not context.card_number or not valid_card_number(context.card_number):
        return {"checkout_created": False, "message": "A valid card number is required in this session."}
    if not db_path.is_file():
        return {"checkout_created": False, "message": "Ordering database is unavailable."}

    try:
        with closing(sqlite3.connect(db_path, timeout=10)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN IMMEDIATE")
            drafts = connection.execute(
                """SELECT id, total_paise FROM online_orders
                   WHERE customer_id = ? AND customer_mobile = ?
                     AND order_status = 'pending_payment'
                     AND payment_status = 'pending'
                     AND payment_method = 'unselected'
                     AND payment_reference IS NULL AND idempotency_key IS NULL
                   ORDER BY created_at DESC, rowid DESC""",
                (context.customer_id, context.mobile_e164),
            ).fetchall()
            if len(drafts) != 1:
                return {
                    "checkout_created": False,
                    "message": "No unique pending cart draft was found for this customer.",
                }
            draft = drafts[0]
            if draft["total_paise"] <= 0:
                return {"checkout_created": False, "message": "Cart total must be positive."}

            payment = complete_dummy_payment(draft["id"], draft["total_paise"], context.card_number)
            if not payment["success"] or payment["amount_paise"] != draft["total_paise"]:
                return {"checkout_created": False, "message": "Dummy payment failed."}

            cursor = connection.execute(
                """UPDATE online_orders
                   SET payment_method = ?, payment_status = 'paid',
                       payment_reference = ?, order_status = 'placed',
                       updated_at = CURRENT_TIMESTAMP
                   WHERE id = ? AND customer_id = ? AND customer_mobile = ?
                     AND order_status = 'pending_payment' AND payment_status = 'pending'""",
                (payment["payment_method"], payment["payment_reference"],
                 draft["id"], context.customer_id, context.mobile_e164),
            )
            if cursor.rowcount != 1:
                return {"checkout_created": False, "message": "Cart changed during checkout."}
            connection.commit()
            return {
                "checkout_created": True,
                "payment_completed": True,
                "payment_mode": "simulation",
                "order_id": draft["id"],
                "total_paise": draft["total_paise"],
                "payment_reference": payment["payment_reference"],
                "payment_status": "paid",
                "order_status": "placed",
                "message": "Dummy payment completed; no real payment was collected.",
            }
    except sqlite3.Error as exc:
        return {"checkout_created": False, "message": f"Could not complete checkout: {exc}"}


@tool
def create_checkout(runtime: ToolRuntime[CustomerContext]) -> dict:
    """After customer confirmation, simulate payment and place the current cart draft."""
    result = create_checkout_in_db(runtime.context)
    if result["checkout_created"] and runtime.store is not None:
        runtime.store.put(("customer_cart", runtime.context.customer_id), "current", {
            "order_id": None, "items": [], "subtotal_paise": 0, "total_paise": 0,
        })
    return result
