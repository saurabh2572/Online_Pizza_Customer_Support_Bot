"""Specialist subagents with deliberately limited tool access."""

from __future__ import annotations

import sqlite3

from deepagents import SubAgent
from langchain.agents.middleware import HumanInTheLoopMiddleware, PIIMiddleware, ToolRetryMiddleware
from langchain_core.language_models.chat_models import BaseChatModel

from ..tools.cart import get_cart, update_cart
from ..tools.checkout import create_checkout
from ..tools.feedback import rate_order
from ..tools.menu import get_reference_menu, search_reference_menu
from ..tools.orders import get_past_orders, track_order
from ..tools.preferences import get_preferences, remember_preference
from .prompts import (
    FEEDBACK_PROMPT,
    ORDERING_PROMPT,
    PAYMENT_PROMPT,
    feedback_dynamic_prompt,
    ordering_dynamic_prompt,
    payment_dynamic_prompt,
)


def build_subagents(model: str | BaseChatModel) -> list[SubAgent]:
    """Return the three specialists used by the customer-support supervisor."""
    return [
        {
            "name": "ordering-agent",
            "description": (
                "Handle menu discovery, item selection, cart changes, and saved pizza "
                "preferences. Delegate menu and cart requests here."
            ),
            "system_prompt": ORDERING_PROMPT,
            "tools": [
                get_reference_menu,
                search_reference_menu,
                get_cart,
                update_cart,
                get_preferences,
                remember_preference,
            ],
            "model": model,
            "middleware": [
                ordering_dynamic_prompt,
                ToolRetryMiddleware(
                    tools=["update_cart"],
                    max_retries=2,
                    retry_on=(sqlite3.OperationalError,),
                    on_failure=lambda _exc: "Cart is temporarily unavailable. Please try again.",
                ),
            ],
            "interrupt_on": {
                "remember_preference": {"allowed_decisions": ["approve", "reject"]},
            },
        },
        {
            "name": "payment-agent",
            "mode": "fork",
            "description": (
                "Handle checkout for a confirmed cart using the local dummy payment "
                "simulator, and check placed-order status. Delegate payment, checkout, "
                "and order-tracking requests here."
            ),
            "system_prompt": PAYMENT_PROMPT,
            "tools": [get_cart, create_checkout, get_past_orders, track_order],
            "model": model,
            "middleware": [
                payment_dynamic_prompt,
                PIIMiddleware("credit_card", strategy="mask", apply_to_input=True,
                              apply_to_output=True, apply_to_tool_results=True),
                HumanInTheLoopMiddleware(interrupt_on={
                    "create_checkout": {"allowed_decisions": ["approve", "reject"]},
                }),
            ],
        },
        {
            "name": "feedback-agent",
            "description": (
                "Find the customer's past orders and save or revise a rating and "
                "comment. Delegate feedback requests here."
            ),
            "system_prompt": FEEDBACK_PROMPT,
            "tools": [get_past_orders, rate_order],
            "model": model,
            "middleware": [feedback_dynamic_prompt],
        },
    ]
