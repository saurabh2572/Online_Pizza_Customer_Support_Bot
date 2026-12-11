"""Save ratings for an authenticated customer's orders."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
from uuid import uuid4

from langchain.tools import ToolRuntime, tool
from pydantic import Field

from ..agent.schemas import CustomerContext
from .menu import DEFAULT_DB


def rate_order_in_db(
    context: CustomerContext,
    order_id: str,
    rating: int,
    comment: str = "",
    db_path: Path = DEFAULT_DB,
) -> dict:
    """Insert or revise the authenticated customer's feedback for one placed order."""
    if not order_id or not order_id.strip():
        return {"saved": False, "message": "Order ID is required."}
    if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
        return {"saved": False, "message": "Rating must be an integer from 1 to 5."}
    if not isinstance(comment, str) or len(comment) > 2000:
        return {"saved": False, "message": "Comment must be at most 2000 characters."}
    feedback_text = comment.strip() or None
    if not db_path.is_file():
        return {"saved": False, "message": "Ordering database is unavailable."}

    try:
        with closing(sqlite3.connect(db_path, timeout=10)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            order = connection.execute(
                """SELECT order_status FROM online_orders
                   WHERE id = ? AND customer_id = ? AND customer_mobile = ?""",
                (order_id, context.customer_id, context.mobile_e164),
            ).fetchone()
            if order is None:
                return {"saved": False, "message": "Order not found for this customer."}
            if order["order_status"] == "pending_payment":
                return {"saved": False, "message": "Place the order before rating it."}

            existing = connection.execute(
                """SELECT id FROM customer_feedback
                   WHERE customer_id = ? AND order_id = ?""",
                (context.customer_id, order_id),
            ).fetchone()
            if existing:
                feedback_id = existing["id"]
                connection.execute(
                    """UPDATE customer_feedback
                       SET rating = ?, feedback_text = ?, updated_at = CURRENT_TIMESTAMP
                       WHERE id = ? AND customer_id = ?""",
                    (rating, feedback_text, feedback_id, context.customer_id),
                )
            else:
                feedback_id = str(uuid4())
                connection.execute(
                    """INSERT INTO customer_feedback
                       (id, customer_id, order_id, rating, feedback_text)
                       VALUES (?, ?, ?, ?, ?)""",
                    (feedback_id, context.customer_id, order_id, rating, feedback_text),
                )
            connection.commit()
            return {
                "saved": True,
                "updated": existing is not None,
                "feedback_id": feedback_id,
                "order_id": order_id,
                "rating": rating,
                "comment": feedback_text or "",
            }
    except sqlite3.Error as exc:
        return {"saved": False, "message": f"Could not save feedback: {exc}"}


@tool
def rate_order(
    order_id: str,
    rating: int = Field(ge=1, le=5),
    comment: str = "",
    runtime: ToolRuntime[CustomerContext] = None,
) -> dict:
    """Submit or revise a one-to-five-star rating for the customer's own order."""
    return rate_order_in_db(runtime.context, order_id, rating, comment)
